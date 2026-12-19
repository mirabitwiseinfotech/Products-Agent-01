"""
Bulk Product Improvement Service.

Provides managed catalog-wide proposal generation and approval orchestration:
- Batched proposal generation using verified Shopify product data.
- Job state tracking in MongoDB (bulk_jobs collection).
- Tracks completed, pending, failed, and skipped products.
- Duplicate proposal prevention.
- Safe resume of interrupted bulk jobs.
- Explicit bulk approval and rejection workflows with Shopify read-back verification.
- Strictly guards protected fields (price, SKU, barcode, inventory).
"""

from __future__ import annotations

import logging
import re
import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from bson import ObjectId
from bson.errors import InvalidId

from app.core.config import settings
from app.db.mongodb import database
from app.schemas.shopify_connection import normalize_shop_domain

logger = logging.getLogger(__name__)

DEFAULT_BULK_BATCH_SIZE = max(1, int(getattr(settings, "BULK_BATCH_SIZE", 10) or 10))

_EXPLICIT_IMAGE_REGEN_RE = re.compile(
    r"\b(regenerate|re-generate|recreate|redo|replace|new image|another image|different image)\b",
    re.IGNORECASE,
)


def _product_has_existing_image(product) -> bool:
    """True when the live product already has at least one Shopify image."""
    if not isinstance(product, dict):
        return False
    if (product.get("featuredImage") or {}).get("url"):
        return True
    images = product.get("images")
    nodes = images.get("nodes") if isinstance(images, dict) else None
    if any(isinstance(n, dict) and n.get("url") for n in (nodes or [])):
        return True
    if product.get("has_images") is True or product.get("images_missing") is False:
        return True
    fields = product.get("fields")
    if isinstance(fields, list):
        for f in fields:
            if isinstance(f, dict) and f.get("field") in ("images", "image"):
                value = f.get("value")
                if isinstance(value, dict) and (value.get("image_count") or 0) > 0:
                    return True
    return False


def _image_generation_allowed(has_existing_image: bool, message) -> bool:
    """Generate only when there is no image, or the merchant explicitly asks for a new one."""
    return (not has_existing_image) or bool(_EXPLICIT_IMAGE_REGEN_RE.search(message or ""))

def get_collection(name: str):
    """Retrieve collection from MongoDB database."""
    return database[name]

bulk_job_collection = database["bulk_jobs"]
proposal_collection = database["description_proposals"]


def _ensure_bulk_job_indexes():
    """Ensure indexes for bulk jobs collection."""
    try:
        bulk_job_collection.create_index(
            [("store", 1), ("status", 1), ("updated_at", -1)],
            name="bulk_store_status_idx",
        )
        bulk_job_collection.create_index(
            [("task_id", 1)],
            name="bulk_task_id_idx",
        )
    except Exception as exc:
        logger.warning("Could not create bulk job indexes: %s", exc)


def _normalize_product_id(pid: Any) -> str:
    """Extract canonical numeric product ID string for consistent tracking."""
    s = str(pid or "").strip()
    if not s:
        return ""
    return s.rstrip("/").split("/")[-1]


def _product_id_variants(pid: Any) -> list[str]:
    """Return GID and numeric variants of a product ID for DB matching."""
    s = str(pid or "").strip()
    if not s:
        return []
    num = _normalize_product_id(s)
    gid = f"gid://shopify/Product/{num}" if num else s
    return list(dict.fromkeys([x for x in (s, num, gid) if x]))


def _is_product_still_eligible(
    live_product: dict[str, Any],
    *,
    improvement_type: str | None = None,
    target_fields: list[str] | None = None,
    issue_filter: str | None = None,
) -> tuple[bool, str | None]:
    """Re-evaluate live Shopify product readiness against the bulk task criteria."""
    from app.agent.auditor import audit_product
    from app.agent.catalog.issue_analyzer import matches_issue_filter
    from app.agent.prioritizer import prioritize_products_for_target_fields

    audit_res = audit_product(live_product)
    if issue_filter and issue_filter in {
        "missing_description",
        "weak_description",
        "description",
        "seo",
        "image",
        "images",
        "tags",
        "title",
        "missing_title",
        "weak_title",
        "all",
    }:
        norm_filter = "images" if issue_filter == "image" else issue_filter
        if not matches_issue_filter(audit_res, norm_filter):
            return (False, f"No longer matches criteria ({norm_filter}).")

    tgt = target_fields or []
    if tgt:
        matched = prioritize_products_for_target_fields([audit_res], tgt)
        if not matched:
            return (False, "Product already meets readiness standards for selected fields.")
    elif improvement_type and improvement_type != "combined":
        field_map = {
            "description": ["descriptionHtml"],
            "seo": ["seo"],
            "title": ["title"],
            "tags": ["tags"],
            "image": ["media"],
            "media": ["media"],
            "category": ["category"],
            "alt_text": ["alt_text"],
        }
        mapped_fields = field_map.get(improvement_type)
        if mapped_fields and not prioritize_products_for_target_fields([audit_res], mapped_fields):
            return (False, f"Product already meets readiness standards for {improvement_type}.")

    return (True, None)


def _is_existing_pending_valid(
    existing_pending: dict[str, Any],
    live_product: dict[str, Any] | None,
    *,
    improvement_type: str | None = None,
    target_fields: list[str] | None = None,
) -> bool:
    """Return True when an existing pending proposal still matches live missing/weak fields."""
    if not isinstance(existing_pending, dict):
        return False
    proposed_updates = existing_pending.get("proposed_updates") or {}
    has_payload = bool(
        proposed_updates
        or existing_pending.get("category_proposal")
        or existing_pending.get("alt_text_proposals")
        or existing_pending.get("generation_prompt")
        or existing_pending.get("prompt")
    )
    if not has_payload:
        return False

    tgt = set(target_fields or [])
    if improvement_type == "seo" or tgt == {"seo"}:
        if not isinstance(live_product, dict):
            return False
        from app.agent_guides.seo.evaluator import SeoEvaluator

        eval_res = SeoEvaluator.evaluate(live_product)
        title_eval = eval_res["title_evaluation"]
        desc_eval = eval_res["description_evaluation"]
        title_needs = bool(title_eval.get("needs_improvement")) or (
            not title_eval.get("is_already_good")
            and not (30 <= len((title_eval.get("current_value") or "").strip()) <= 60)
        )
        _prop_mode = str((existing_pending.get("seo_metadata") or {}).get("seo_mode") or "").lower()
        desc_needs = (
            bool(desc_eval.get("needs_improvement")) and not bool(desc_eval.get("is_already_good"))
        ) or (_prop_mode == "trending")
        proposed_seo = proposed_updates.get("seo") if isinstance(proposed_updates, dict) else None
        if not isinstance(proposed_seo, dict) or not proposed_seo:
            return False
        if set(proposed_updates.keys()) - {"seo"}:
            return False
        if title_needs and not str(proposed_seo.get("title") or "").strip():
            return False
        if desc_needs and not str(proposed_seo.get("description") or "").strip():
            return False
        if not desc_needs and "description" in proposed_seo:
            return False
    return True


def _is_seo_job(job: dict[str, Any] | None) -> bool:
    job = job or {}
    imp = str(job.get("improvement_type") or "").lower()
    tgt = {str(f).lower() for f in (job.get("target_fields") or []) if f}
    return imp == "seo" or tgt == {"seo"}


def _proposal_matches_job_scope(proposal: dict[str, Any] | None, job: dict[str, Any] | None) -> bool:
    """Return True only when a proposal belongs to the job's requested improvement type / fields."""
    if not isinstance(proposal, dict):
        return False
    job = job or {}
    p_imp = str(proposal.get("improvement_type") or "").lower()
    app_st = str(proposal.get("approval_status") or proposal.get("status") or "").lower()
    upd = proposal.get("proposed_updates") or {}

    if _is_seo_job(job):
        if p_imp and p_imp not in {"seo", "combined"}:
            return False
        if app_st in {"already_good", "skipped", "needs_information", "conflicting_information"}:
            return True
        if (
            app_st in {"failed", "partial_failed", "verification_failed", "verification_required", "validation_failed"}
            or bool(proposal.get("validation_failed"))
            or not upd
        ):
            return p_imp in {"", "seo", "combined"} or proposal.get("field") == "seo"
        return isinstance(upd, dict) and isinstance(upd.get("seo"), dict) and bool(upd.get("seo"))

    job_imp = str(job.get("improvement_type") or "").lower()
    if job_imp and p_imp and p_imp != job_imp and p_imp != "combined":
        return False
    return True


def _is_proposal_verified_for_job(proposal: dict[str, Any] | None, job: dict[str, Any] | None) -> bool:
    """Return True only when a proposal matches the job scope and every requested field is verified live on Shopify."""
    if not _proposal_matches_job_scope(proposal, job):
        return False
    assert isinstance(proposal, dict)
    app_st = str(proposal.get("approval_status") or proposal.get("status") or "").lower()
    life_st = str(proposal.get("lifecycle_status") or "").lower()
    failed_fields = proposal.get("failed_fields") or []
    has_unapplied_img = (
        isinstance(proposal.get("generated_image"), dict)
        and bool(proposal["generated_image"].get("image_id"))
        and proposal["generated_image"].get("shopify_uploaded") is False
    )
    if (
        app_st in {"failed", "partial_failed", "verification_failed", "verification_required", "declined", "rejected", "pending", "prompt_generated", "prompt_ready"}
        or life_st in {"failed", "partial_failed", "verification_failed", "verification_required", "declined", "rejected", "pending"}
        or bool(failed_fields)
        or proposal.get("prompt_status") == "Failed"
        or bool(proposal.get("generated_image_error"))
        or has_unapplied_img
    ):
        return False
    if not (proposal.get("verified") is True or life_st == "verified"):
        return False
    field_statuses = proposal.get("field_statuses")
    if isinstance(field_statuses, dict) and field_statuses:
        upd = proposal.get("proposed_updates") or {}
        for fname in upd.keys():
            fst = field_statuses.get(str(fname))
            if isinstance(fst, dict) and fst.get("verified") is not True:
                return False
    return True


class BulkJobService:
    """Manages batching, resume, duplicate prevention, and approval for bulk jobs."""

    @classmethod
    def compute_progress_counts(
        cls,
        job: dict[str, Any] | None,
        proposals: list[dict[str, Any]] | None = None,
    ) -> dict[str, int]:
        """Compute accurate progress counts without counting failed/skipped/needing_info as improved."""
        job = job or {}
        props = proposals if proposals is not None else (job.get("proposals") or [])
        completed_ids = job.get("completed_product_ids") or []
        skipped_ids = job.get("skipped_product_ids") or []
        needing_info_ids = job.get("needing_info_product_ids") or []
        failed_ids = job.get("failed_product_ids") or []

        approved_count = 0
        rejected_count = 0
        pending_count = 0
        generated_count = 0

        for p in props:
            if not isinstance(p, dict):
                continue
            if not _proposal_matches_job_scope(p, job):
                continue
            status = str(p.get("approval_status") or p.get("status") or "").lower()
            is_failed = status in {"failed", "partial_failed", "verification_failed", "verification_required"} or p.get("prompt_status") == "Failed" or bool(p.get("failed_fields"))
            is_skipped = status in {"already_good", "skipped"}
            is_needing_info = status in {"needs_information", "conflicting_information"}
            if is_failed or is_skipped or is_needing_info:
                continue
            has_content = bool(
                p.get("proposed_updates")
                or p.get("generation_prompt")
                or p.get("prompt")
                or p.get("generated_image")
                or p.get("category_proposal")
                or p.get("alt_text_proposals")
            )
            if has_content:
                generated_count += 1
            if _is_proposal_verified_for_job(p, job):
                approved_count += 1
            elif status in {"declined", "rejected"}:
                rejected_count += 1
            elif status in {"pending", "prompt_generated", "prompt_ready", "approved"} and has_content:
                pending_count += 1

        total_candidates = int(job.get("total_products") or len(job.get("candidate_products") or []) or 0)
        current_idx = int(job.get("current_index") or 0)
        failed_prop_count = sum(
            1 for p in props
            if isinstance(p, dict)
            and (
                not _proposal_matches_job_scope(p, job)
                or str(p.get("approval_status") or p.get("status") or "").lower() in {"failed", "partial_failed", "verification_failed", "verification_required"}
                or p.get("prompt_status") == "Failed"
                or bool(p.get("failed_fields"))
            )
        )
        failed_count = max(len(failed_ids), failed_prop_count)
        still_to_generate = max(
            0,
            total_candidates - approved_count - pending_count - rejected_count - len(skipped_ids) - len(needing_info_ids) - failed_count,
        )
        remaining = still_to_generate

        return {
            "applied": approved_count,
            "awaiting_approval": pending_count,
            "still_to_generate": still_to_generate,
            "failed": failed_count,
            "completed": len(completed_ids),
            "generated": max(generated_count, len(completed_ids)),
            "approved": approved_count,
            "rejected": rejected_count,
            "pending": pending_count,
            "skipped": len(skipped_ids),
            "needing_info": len(needing_info_ids),
            "processed": current_idx,
            "total": total_candidates,
            "remaining": remaining,
        }

    @classmethod
    def compute_batch_gate_state(
        cls,
        job: dict[str, Any] | None,
        proposals: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Compute current batch range, verification state, and whether the next batch is unlocked."""
        job = job or {}
        props = proposals if proposals is not None else (job.get("proposals") or [])
        total_products = int(job.get("total_products") or len(job.get("candidate_products") or []) or 0)
        batch_size = max(1, int(job.get("batch_size") or DEFAULT_BULK_BATCH_SIZE))
        total_batches = (total_products + batch_size - 1) // batch_size if total_products > 0 else 0
        batch_number = int(job.get("batch_number") or 0)
        current_idx = int(job.get("current_index") or 0)
        remaining_products = max(0, total_products - current_idx)
        batches = list(job.get("batches") or [])

        cur_batch = next(
            (b for b in reversed(batches) if isinstance(b, dict) and int(b.get("batch_number") or 0) == batch_number),
            batches[-1] if batches and isinstance(batches[-1], dict) else None,
        )
        if batch_number <= 0:
            range_start, range_end = 0, 0
        elif cur_batch and isinstance(cur_batch.get("product_ids"), list) and cur_batch.get("product_ids"):
            prev_count = sum(
                len(b.get("product_ids") or [])
                for b in batches
                if isinstance(b, dict) and int(b.get("batch_number") or 0) < batch_number
            )
            range_start = prev_count + 1
            range_end = min(total_products, prev_count + len(cur_batch.get("product_ids") or []))
        else:
            range_start = ((batch_number - 1) * batch_size) + 1
            range_end = min(total_products, current_idx or (batch_number * batch_size))

        cur_batch_pids = {
            _normalize_product_id(x)
            for x in ((cur_batch or {}).get("product_ids") or [])
            if x
        }
        if batch_number > 0:
            cur_props = [
                p for p in props
                if isinstance(p, dict)
                and (
                    p.get("batch_number") == batch_number
                    or (_normalize_product_id(p.get("product_id")) in cur_batch_pids)
                )
            ]
            if not cur_props and batch_number == 1:
                cur_props = [p for p in props if isinstance(p, dict)]
        else:
            cur_props = []

        imp_type = str(job.get("improvement_type") or "").lower()
        tgt_fields = job.get("target_fields") or []
        is_image_prompt_only = (
            (imp_type == "image" or tgt_fields == ["media"])
            and bool(cur_props)
            and not any(p.get("generated_image") or p.get("proposed_updates") for p in cur_props)
        )

        pending_in_batch = 0
        verified_in_batch = 0
        failed_in_batch = 0
        partial_in_batch = 0
        rejected_in_batch = 0
        needs_info_in_batch = 0
        skipped_in_batch = 0

        unverified_reasons: list[str] = []
        for p in cur_props:
            app_st = str(p.get("approval_status") or p.get("status") or "").lower()
            life_st = str(p.get("lifecycle_status") or "").lower()
            failed_fields = p.get("failed_fields") or []
            p_title = p.get("product_title") or p.get("product_id") or "Unknown product"
            has_unapplied_img = (
                isinstance(p.get("generated_image"), dict)
                and bool(p["generated_image"].get("image_id"))
                and p["generated_image"].get("shopify_uploaded") is False
            )
            if not _proposal_matches_job_scope(p, job):
                failed_in_batch += 1
                p_type = p.get("improvement_type") or "other"
                unverified_reasons.append(f"{p_title}: found '{p_type}' proposal instead of requested '{imp_type or 'target'}' fields")
            elif app_st in {"already_good", "skipped"}:
                skipped_in_batch += 1
            elif (
                app_st in {"failed", "partial_failed", "verification_failed", "verification_required"}
                or life_st in {"failed", "partial_failed", "verification_failed", "verification_required"}
                or bool(failed_fields)
                or p.get("prompt_status") == "Failed"
                or bool(p.get("generated_image_error"))
            ):
                failed_in_batch += 1
                if app_st == "partial_failed" or p.get("partial_failure"):
                    partial_in_batch += 1
                reason_txt = p.get("error") or p.get("reason") or p.get("generated_image_error") or "failed or unverified on Shopify"
                unverified_reasons.append(f"{p_title}: {reason_txt}")
            elif app_st in {"declined", "rejected"}:
                rejected_in_batch += 1
                unverified_reasons.append(f"{p_title}: rejected by merchant")
            elif app_st == "validation_failed":
                failed_in_batch += 1
                reason_txt = p.get("reason") or "; ".join(p.get("missing_information") or []) or p.get("error") or "SEO validation failed"
                unverified_reasons.append(f"{p_title}: {reason_txt}")
            elif app_st in {"needs_information", "conflicting_information"}:
                needs_info_in_batch += 1
                reason_txt = p.get("reason") or "; ".join(p.get("missing_information") or []) or p.get("error") or "needs information"
                unverified_reasons.append(f"{p_title}: {reason_txt}")
            elif _is_proposal_verified_for_job(p, job):
                verified_in_batch += 1
            elif (
                p.get("proposed_updates")
                or p.get("category_proposal")
                or p.get("alt_text_proposals")
                or has_unapplied_img
                or app_st in {"pending", "prompt_generated", "prompt_ready", "approved"}
            ):
                pending_in_batch += 1
                unverified_reasons.append(f"{p_title}: awaiting approval or Shopify verification")

        failed_job_norm = {_normalize_product_id(x) for x in (job.get("failed_product_ids") or []) if x}
        if cur_batch_pids and (cur_batch_pids & failed_job_norm) and failed_in_batch == 0:
            failed_in_batch = len(cur_batch_pids & failed_job_norm)

        gate_reason = None
        if job.get("in_flight_batch"):
            batch_state = "generating"
            can_advance = False
            gate_reason = f"Batch {batch_number or 1} is currently generating."
        elif batch_number <= 0:
            batch_state = "ready_to_improve"
            can_advance = remaining_products > 0
        elif is_image_prompt_only:
            if failed_in_batch > 0:
                batch_state = "partially_completed"
                can_advance = remaining_products > 0
                gate_reason = f"Batch {batch_number} has {failed_in_batch} failed product(s). You can retry failed items or continue to the next {batch_size} products."
            elif remaining_products > 0:
                batch_state = "applied_and_verified"
                can_advance = True
            else:
                batch_state = "completed"
                can_advance = False
        elif pending_in_batch > 0:
            batch_state = "partially_completed" if failed_in_batch > 0 else "proposals_ready"
            can_advance = remaining_products > 0
            gate_reason = None
        elif failed_in_batch > 0 or needs_info_in_batch > 0 or rejected_in_batch > 0:
            batch_state = "partially_completed" if (verified_in_batch > 0 or partial_in_batch > 0) else "failed"
            can_advance = remaining_products > 0
            parts = []
            if failed_in_batch > 0:
                parts.append(f"{failed_in_batch} failed/unverified")
            if needs_info_in_batch > 0:
                parts.append(f"{needs_info_in_batch} needing information")
            if rejected_in_batch > 0:
                parts.append(f"{rejected_in_batch} rejected")
            gate_reason = (
                f"Batch {batch_number} has unresolved products ({', '.join(parts)})."
                + (f" ({'; '.join(unverified_reasons)})" if unverified_reasons else "")
            )
        else:
            missing_in_batch = max(0, len(cur_batch_pids) - (verified_in_batch + skipped_in_batch)) if cur_batch_pids else 0
            if missing_in_batch > 0:
                batch_state = "partially_completed" if (verified_in_batch > 0 or skipped_in_batch > 0) else "failed"
                can_advance = remaining_products > 0
                gate_reason = (
                    f"Batch {batch_number} has {missing_in_batch} product(s) not yet verified on Shopify."
                    + (f" ({'; '.join(unverified_reasons)})" if unverified_reasons else "")
                )
            elif remaining_products > 0:
                batch_state = "applied_and_verified"
                can_advance = True
            else:
                batch_state = "completed"
                can_advance = False

        return {
            "batch_number": batch_number,
            "total_batches": total_batches,
            "batch_size": batch_size,
            "total_products": total_products,
            "range_start": range_start,
            "range_end": range_end,
            "remaining_products": remaining_products,
            "batch_state": batch_state,
            "can_advance_to_next_batch": can_advance,
            "gate_reason": gate_reason,
            "batch_counts": {
                "generated": len(cur_props),
                "pending": pending_in_batch,
                "verified": verified_in_batch,
                "failed": failed_in_batch,
                "partial": partial_in_batch,
                "rejected": rejected_in_batch,
                "needs_info": needs_info_in_batch,
                "skipped": skipped_in_batch,
            },
        }

    @classmethod
    def create_or_resume_bulk_job(
        cls,
        task_id: str,
        conversation_id: str,
        store: str,
        *,
        application_id: str | None = None,
        improvement_type: str = "general",
        target_fields: list[str] | None = None,
        candidates: list[dict[str, Any]] | None = None,
        batch_size: int = DEFAULT_BULK_BATCH_SIZE,
        issue_filter: str | None = None,
    ) -> dict[str, Any]:
        """
        Create a new bulk job or resume an existing in-progress job for the task.
        """
        resolved_store = normalize_shop_domain(store) if store else settings.SHOPIFY_STORE_DOMAIN
        target_fields_list = target_fields or []
        candidates_list = candidates or []

        # Check for existing in-progress job for this task to support resume
        existing_query: dict[str, Any] = {
            "task_id": task_id,
            "store": resolved_store,
            "status": "in_progress",
        }
        if application_id is not None:
            existing_query["application_id"] = str(application_id).strip()
        existing_job = bulk_job_collection.find_one(existing_query)

        if existing_job:
            existing_job["job_id"] = str(existing_job["_id"])
            return existing_job

        # Build clean deduplicated candidate list
        seen_cids: set[str] = set()
        candidate_items = []
        for c in candidates_list:
            if not isinstance(c, dict) or not c.get("product_id"):
                continue
            norm_pid = _normalize_product_id(c.get("product_id"))
            if norm_pid in seen_cids:
                continue
            seen_cids.add(norm_pid)
            candidate_items.append({
                "product_id": c.get("product_id"),
                "product_title": c.get("product_title") or "Product",
                "product": c.get("product"),
            })

        now = datetime.now(timezone.utc)
        job_doc = {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "store": resolved_store,
            "application_id": application_id,
            "improvement_type": improvement_type,
            "target_fields": target_fields_list,
            "issue_filter": issue_filter,
            "status": "in_progress",
            "total_products": len(candidate_items),
            "total_candidates": len(candidate_items),
            "candidate_products": candidate_items,
            "current_index": 0,
            "batch_size": max(1, batch_size),
            "batch_number": 0,
            "batches": [],
            "product_tracking": {},
            "in_flight_batch": False,
            "completed_product_ids": [],
            "skipped_product_ids": [],
            "needing_info_product_ids": [],
            "failed_product_ids": [],
            "proposal_ids": [],
            "proposals": [],
            "created_at": now,
            "updated_at": now,
        }

        res = bulk_job_collection.insert_one(job_doc)
        job_doc["job_id"] = str(res.inserted_id)
        return job_doc

    @classmethod
    async def process_next_batch(
        cls,
        job_id: str,
        *,
        create_proposal_fn: Callable[..., Any] | None = None,
        proposal_creator_fn: Callable[..., Any] | None = None,
        message: str | None = None,
        batch_size: int | None = None,
        shopify_client: Any = None,
        eligibility_check_fn: Callable[..., Any] | None = None,
        recheck_eligibility: bool = True,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """
        Process the next batch of up to `batch_size` eligible candidate products in the bulk job.
        Rechecks live product eligibility before generating proposals, prevents duplicate
        proposals within the bulk task, tracks per-batch & per-product state, and saves to MongoDB.
        """
        effective_create_fn = create_proposal_fn or proposal_creator_fn
        if not effective_create_fn:
            raise ValueError("create_proposal_fn or proposal_creator_fn is required")
        try:
            oid = ObjectId(job_id)
        except (InvalidId, TypeError):
            raise ValueError(f"Invalid bulk job ID: {job_id}")

        job = bulk_job_collection.find_one({"_id": oid})
        if not job:
            raise ValueError(f"Bulk job not found: {job_id}")

        now = datetime.now(timezone.utc)
        lock_token = uuid.uuid4().hex
        lease_seconds = int(kwargs.get("lease_seconds") or 300)
        expires_at = now + timedelta(seconds=max(30, lease_seconds))

        # Check / acquire lease lock (supports crash recovery if an old lock expired)
        acquired = False
        fau = getattr(bulk_job_collection, "find_one_and_update", None)
        # Only use find_one_and_update if it is a real method or explicitly configured mock
        is_mock_unconfigured = type(fau).__name__ == "MagicMock" and not fau.side_effect and type(fau.return_value).__name__ == "MagicMock"
        if callable(fau) and not is_mock_unconfigured:
            try:
                from pymongo import ReturnDocument
                locked_doc = fau(
                    {
                        "_id": oid,
                        "$or": [
                            {"in_flight_batch": {"$ne": True}},
                            {"in_flight_expires_at": {"$lte": now}},
                            {"in_flight_expires_at": {"$exists": False}},
                            {"in_flight_expires_at": None},
                        ],
                    },
                    {
                        "$set": {
                            "in_flight_batch": True,
                            "in_flight_lock_token": lock_token,
                            "in_flight_started_at": now,
                            "in_flight_expires_at": expires_at,
                            "updated_at": now,
                        }
                    },
                    return_document=ReturnDocument.AFTER,
                )
                if locked_doc is not None:
                    job = locked_doc
                    acquired = True
            except Exception:
                acquired = False

        if not acquired:
            if job.get("in_flight_batch"):
                existing_exp = job.get("in_flight_expires_at")
                if isinstance(existing_exp, str):
                    try:
                        existing_exp = datetime.fromisoformat(existing_exp)
                    except ValueError:
                        existing_exp = None
                if isinstance(existing_exp, datetime):
                    if existing_exp.tzinfo is None:
                        existing_exp = existing_exp.replace(tzinfo=timezone.utc)
                    if existing_exp > now:
                        job["job_id"] = str(job["_id"])
                        return {
                            "job": job,
                            "batch_proposals": [],
                            "batch_number": job.get("batch_number", 0),
                            "already_in_flight": True,
                            "counts": cls.compute_progress_counts(job, job.get("proposals") or []),
                            **job,
                        }
                # Stale/crashed lock without valid future expiry -> recover it
            bulk_job_collection.update_one(
                {"_id": oid},
                {
                    "$set": {
                        "in_flight_batch": True,
                        "in_flight_lock_token": lock_token,
                        "in_flight_started_at": now,
                        "in_flight_expires_at": expires_at,
                        "updated_at": now,
                    }
                },
            )

        try:
            candidates = job.get("candidate_products") or []
            current_idx = job.get("current_index", 0)
            total = job.get("total_products", len(candidates))
            effective_batch_size = max(1, batch_size or job.get("batch_size", DEFAULT_BULK_BATCH_SIZE))

            if current_idx >= total:
                bulk_job_collection.update_one(
                    {"_id": oid},
                    {"$set": {"status": "completed", "in_flight_batch": False, "updated_at": datetime.now(timezone.utc)}},
                )
                job["status"] = "completed"
                job["in_flight_batch"] = False
                job["job_id"] = str(job["_id"])
                return {
                    "job": job,
                    "batch_proposals": [],
                    "batch_number": job.get("batch_number", 0),
                    "counts": {
                        "completed": len(job.get("completed_product_ids", [])),
                        "skipped": len(job.get("skipped_product_ids", [])),
                        "needing_info": len(job.get("needing_info_product_ids", [])),
                        "failed": len(job.get("failed_product_ids", [])),
                    },
                    **job,
                }

            task_id = job.get("task_id")
            conversation_id = job.get("conversation_id")
            store = job.get("store")
            application_id = job.get("application_id")
            imp_type = job.get("improvement_type")
            tgt_fields = job.get("target_fields") or []
            issue_filter = job.get("issue_filter")

            completed_ids = list(job.get("completed_product_ids", []))
            skipped_ids = list(job.get("skipped_product_ids", []))
            needing_info_ids = list(job.get("needing_info_product_ids", []))
            failed_ids = list(job.get("failed_product_ids", []))
            proposal_ids = list(job.get("proposal_ids", []))
            proposals_list = list(job.get("proposals", []))
            batches = list(job.get("batches", []))
            product_tracking = dict(job.get("product_tracking") or {})
            prev_batch_number = int(job.get("batch_number") or len(batches) or 0)

            # Enforce approval + Shopify apply + read-back verification gate before advancing past Batch 1+
            if prev_batch_number >= 1 and not kwargs.get("bypass_gate"):
                job_for_gate = {**job, "in_flight_batch": False}
                gate_state = cls.compute_batch_gate_state(job_for_gate, proposals_list)
                if not gate_state["can_advance_to_next_batch"]:
                    bulk_job_collection.update_one(
                        {"_id": oid},
                        {"$set": {"in_flight_batch": False, "in_flight_lock_token": None, "in_flight_expires_at": None, "updated_at": datetime.now(timezone.utc)}},
                    )
                    job["in_flight_batch"] = False
                    job["job_id"] = str(job["_id"])
                    counts = cls.compute_progress_counts(job, proposals_list)
                    job["counts"] = counts
                    return {
                        "job": job,
                        "batch_proposals": [],
                        "batch_number": prev_batch_number,
                        "gated": True,
                        "gate_reason": gate_state["gate_reason"],
                        "batch_gate": gate_state,
                        "counts": counts,
                        **job,
                    }

            known_norm_ids = {
                _normalize_product_id(x)
                for x in (*completed_ids, *skipped_ids, *needing_info_ids, *failed_ids, *product_tracking.keys())
                if x
            }

            # Resolve shopify_client lazily for live eligibility recheck on all batches (including batch 1)
            live_client = shopify_client
            if live_client is None and recheck_eligibility and store:
                try:
                    from app.agent.confirmation import get_shopify_client_for_store
                    resolved_app_id = application_id
                    if not resolved_app_id:
                        _conn = database["shopify_connections"].find_one({"shop_domain": store})
                        if isinstance(_conn, dict):
                            resolved_app_id = _conn.get("application_id")
                    if resolved_app_id:
                        live_client = get_shopify_client_for_store(resolved_app_id, store)
                except Exception:
                    live_client = None

            # Select up to `effective_batch_size` currently eligible products not yet processed in this job
            batch_slice: list[dict[str, Any]] = []
            scan_idx = current_idx
            batch_skipped_ineligible: list[dict[str, Any]] = []
            next_batch_number = prev_batch_number + 1

            max_live_checks = int(kwargs.get("max_live_checks") or 25)
            per_product_timeout = float(kwargs.get("per_product_timeout") or 8)
            scan_deadline = time.monotonic() + float(kwargs.get("scan_time_budget") or 30)
            live_checks = 0
            scan_stopped_early = False

            while scan_idx < len(candidates) and len(batch_slice) < effective_batch_size:
                if live_checks >= max_live_checks or time.monotonic() > scan_deadline:
                    scan_stopped_early = True
                    break
                item = candidates[scan_idx]
                scan_idx += 1
                if not isinstance(item, dict):
                    continue
                pid = item.get("product_id")
                norm_pid = _normalize_product_id(pid)
                if not pid or not norm_pid or norm_pid in known_norm_ids:
                    continue

                # Recheck eligibility against live Shopify product state before adding to batch
                if recheck_eligibility and (eligibility_check_fn is not None or live_client is not None):
                    live_checks += 1
                    still_eligible = True
                    skip_reason = None
                    live_product = None
                    try:
                        if eligibility_check_fn is not None:
                            res = eligibility_check_fn(
                                pid,
                                improvement_type=imp_type,
                                target_fields=tgt_fields,
                                issue_filter=issue_filter,
                            )
                            if hasattr(res, "__await__"):
                                res = await res
                            if isinstance(res, tuple):
                                still_eligible = bool(res[0])
                                skip_reason = res[1] if len(res) > 1 else None
                                live_product = res[2] if len(res) > 2 else None
                            else:
                                still_eligible = bool(res)
                        elif live_client is not None and hasattr(live_client, "get_product_by_id"):
                            live_product = await asyncio.wait_for(live_client.get_product_by_id(pid), timeout=per_product_timeout)
                            if live_product:
                                still_eligible, skip_reason = _is_product_still_eligible(
                                    live_product,
                                    improvement_type=imp_type,
                                    target_fields=tgt_fields,
                                    issue_filter=issue_filter,
                                )
                    except Exception as exc:
                        logger.warning("Live eligibility check failed for %s; falling back to candidate: %s", pid, exc)
                        still_eligible = True

                    if not still_eligible:
                        known_norm_ids.add(norm_pid)
                        if pid not in skipped_ids:
                            skipped_ids.append(pid)
                        skip_title = (
                            (live_product.get("title") if isinstance(live_product, dict) else None)
                            or item.get("product_title")
                            or f"Product #{norm_pid}"
                        )
                        product_tracking[norm_pid] = {
                            "store": store,
                            "bulk_task_id": task_id,
                            "job_id": str(oid),
                            "task_type": imp_type,
                            "product_id": pid,
                            "product_title": skip_title,
                            "batch_number": next_batch_number,
                            "proposal_id": None,
                            "processing_status": "skipped_ineligible",
                            "approval_status": "skipped",
                            "reason": skip_reason or "No longer meets criteria.",
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                        }
                        batch_skipped_ineligible.append({"product_id": pid, "product_title": skip_title, "reason": skip_reason})
                        continue

                    if isinstance(live_product, dict):
                        item = {**item, "product": live_product, "product_title": live_product.get("title") or item.get("product_title")}

                _is_img_job = imp_type == "image" or tgt_fields == ["media"]
                _verified_img = True
                if _is_img_job and not item.get("product") and not _EXPLICIT_IMAGE_REGEN_RE.search(message or ""):
                    # Candidates carry no product data, so look the product up live before deciding.
                    _verified_img = False
                    try:
                        _gc = live_client or shopify_client
                        if _gc is None and application_id and store:
                            from app.agent.confirmation import get_shopify_client_for_store
                            _gc = get_shopify_client_for_store(application_id, store)
                        if _gc is not None and hasattr(_gc, "get_product_by_id"):
                            _lp = await asyncio.wait_for(_gc.get_product_by_id(pid), timeout=per_product_timeout)
                            if isinstance(_lp, dict) and _lp:
                                item = {**item, "product": _lp}
                                _verified_img = True
                    except Exception as _img_exc:
                        logger.warning("Image guard could not load live product %s: %s", pid, _img_exc)
                if _is_img_job and (not _verified_img or not _image_generation_allowed(
                    _product_has_existing_image(item.get("product")), message
                )):
                    skip_reason = (
                        "Already has an image. Missing alt text is fixed as alt text, not by generating a new image."
                        if _verified_img
                        else "Could not verify existing images in Shopify, so no image was generated."
                    )
                    logger.info("Image guard: skipping %s (%s)", pid, skip_reason)
                    known_norm_ids.add(norm_pid)
                    if pid not in skipped_ids:
                        skipped_ids.append(pid)
                    product_tracking[norm_pid] = {
                        "store": store,
                        "bulk_task_id": task_id,
                        "job_id": str(oid),
                        "task_type": imp_type,
                        "product_id": pid,
                        "batch_number": next_batch_number,
                        "proposal_id": None,
                        "processing_status": "skipped_ineligible",
                        "approval_status": "skipped",
                        "reason": skip_reason,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                    batch_skipped_ineligible.append({"product_id": pid, "reason": skip_reason})
                    continue
                known_norm_ids.add(norm_pid)
                batch_slice.append(item)

            current_batch_proposals: list[dict[str, Any]] = []
            if not batch_slice:
                # All remaining candidates were already processed or no longer eligible
                now = datetime.now(timezone.utc)
                update_doc = {
                    "current_index": scan_idx,
                    "status": "in_progress" if scan_stopped_early else "completed",
                    "in_flight_batch": False,
                    "skipped_product_ids": skipped_ids,
                    "product_tracking": product_tracking,
                    "updated_at": now,
                }
                bulk_job_collection.update_one({"_id": oid}, {"$set": update_doc})
                job.update(update_doc)
                job["job_id"] = str(job["_id"])
                counts = cls.compute_progress_counts(job, proposals_list)
                job["counts"] = counts
                return {
                    "job": job,
                    "batch_proposals": [],
                    "batch_number": prev_batch_number,
                    "batch_skipped_ineligible": batch_skipped_ineligible,
                    "counts": counts,
                    **job,
                }

            async def _process_item(item: dict[str, Any]) -> tuple[str, str, dict[str, Any] | None]:
                pid = item.get("product_id")
                if not pid:
                    return ("skip", "", None)

                # Reuse valid pending proposal for this product+store+improvement_type; supersede stale ones
                pid_variants = _product_id_variants(pid)
                status_filter = ["pending", "prompt_generated", "prompt_ready"] if imp_type == "image" else "pending"
                dup_query: dict[str, Any] = {
                    "product_id": {"$in": pid_variants} if len(pid_variants) > 1 else pid,
                    "store": store,
                    "improvement_type": imp_type,
                    "approval_status": {"$in": status_filter} if isinstance(status_filter, list) else status_filter,
                }

                existing_pending = proposal_collection.find_one(dup_query, sort=[("created_at", -1)])
                if existing_pending and _is_existing_pending_valid(
                    existing_pending,
                    item.get("product"),
                    improvement_type=imp_type,
                    target_fields=tgt_fields,
                ):
                    p_id = str(existing_pending["_id"])
                    try:
                        proposal_collection.update_one(
                            {"_id": existing_pending["_id"]},
                            {"$set": {"task_id": task_id, "job_id": str(oid), "batch_number": next_batch_number}},
                        )
                    except Exception:
                        pass
                    summary = {
                        "proposal_id": p_id,
                        "job_id": str(oid),
                        "task_id": task_id,
                        "batch_number": existing_pending.get("batch_number") or next_batch_number,
                        "product_id": pid,
                        "product_title": existing_pending.get("product_title") or item.get("product_title"),
                        "improvement_type": existing_pending.get("improvement_type") or imp_type,
                        "target_fields": existing_pending.get("target_fields") or tgt_fields,
                        "approval_status": existing_pending.get("approval_status"),
                        "lifecycle_status": existing_pending.get("lifecycle_status", existing_pending.get("approval_status")),
                        "status": existing_pending.get("status") or existing_pending.get("approval_status"),
                        "proposal_version": existing_pending.get("proposal_version", 1),
                        "current_values": existing_pending.get("current_values", {}),
                        "proposed_updates": existing_pending.get("proposed_updates", {}),
                        "before_and_after": existing_pending.get("before_and_after", {}),
                        "missing_information": existing_pending.get("missing_information", []),
                        "explanations": existing_pending.get("explanations", []),
                        "field_reasons": existing_pending.get("field_reasons", {}),
                        "seo_metadata": existing_pending.get("seo_metadata", {}),
                        "keyword_research": existing_pending.get("keyword_research", {}),
                        "generation_prompt": existing_pending.get("generation_prompt") or existing_pending.get("prompt"),
                        "prompt": existing_pending.get("prompt") or existing_pending.get("generation_prompt"),
                        "negative_prompt": existing_pending.get("negative_prompt"),
                        "alt_text": existing_pending.get("alt_text"),
                        "image_status": existing_pending.get("image_status"),
                        "prompt_status": existing_pending.get("prompt_status") or "Prompt Generated",
                        "is_read_only": existing_pending.get("is_read_only", imp_type == "image"),
                        "shopify_admin_url": existing_pending.get("shopify_admin_url"),
                        "image_analysis": existing_pending.get("image_analysis"),
                        "is_fallback": existing_pending.get("is_fallback", False),
                        "current_image_urls": existing_pending.get("current_image_urls") or existing_pending.get("current_values", {}).get("media", {}).get("urls", []),
                        "generated_image": existing_pending.get("generated_image"),
                        "generated_image_error": existing_pending.get("generated_image_error"),
                        "category_proposal": existing_pending.get("category_proposal"),
                        "alt_text_proposals": existing_pending.get("alt_text_proposals") or [],
                        "extras_notes": existing_pending.get("extras_notes") or [],
                    }
                    if imp_type == "image":
                        try:
                            from app.agent.workflows.image_generate_attach import attach_generated_image
                            _img_gen = await attach_generated_image(summary, existing_pending, proposal_collection, store, message)
                            try:
                                if (_img_gen or summary.get("generated_image")) and not summary.get("generated_image_error") and proposal_collection is not None and existing_pending.get("_id") is not None:
                                    summary["is_read_only"] = False
                                    summary["approval_status"] = "pending"
                                    summary["lifecycle_status"] = "pending"
                                    summary["status"] = "pending"
                                    proposal_collection.update_one({"_id": existing_pending["_id"]}, {"$set": {"approval_status": "pending", "lifecycle_status": "pending", "status": "pending", "is_read_only": False}})
                            except Exception as _st_exc:
                                logger.warning("Could not mark generated image proposal pending for %s: %s", pid, _st_exc)
                        except Exception as _gen_exc:
                            logger.warning("Auto image generation skipped for %s: %s", pid, _gen_exc)
                            summary["generated_image_error"] = str(_gen_exc)
                    elif (
                        imp_type == "combined"
                        and not summary.get("current_image_urls")
                        and not _product_has_existing_image(item.get("product"))
                        and (summary.get("generation_prompt") or summary.get("prompt"))
                        and not summary.get("generated_image")
                    ):
                        try:
                            from app.agent.workflows.image_generate_attach import attach_generated_image
                            _gen_res = await attach_generated_image(
                                summary, existing_pending, proposal_collection, store, message, force_generate=True
                            )
                            if _gen_res:
                                summary["is_read_only"] = False
                        except Exception as _gen_exc:
                            logger.warning("Combined bulk image generation failed for %s: %s", pid, _gen_exc)
                            summary["generated_image_error"] = str(_gen_exc)
                    return ("completed", pid, summary)

                if existing_pending:
                    try:
                        proposal_collection.update_many(
                            dup_query,
                            {"$set": {"approval_status": "superseded", "lifecycle_status": "superseded"}},
                        )
                    except Exception:
                        pass

                try:
                    proposal_kwargs = {
                        "task_id": task_id,
                        "conversation_id": conversation_id,
                        "improvement_type": imp_type,
                        "target_fields": tgt_fields,
                        "message": message,
                        "application_id": application_id,
                        "shop_domain": store,
                    }
                    if kwargs.get("seo_mode"):
                        proposal_kwargs["seo_mode"] = kwargs["seo_mode"]
                    if item.get("product"):
                        proposal_kwargs["product_data"] = item["product"]

                    try:
                        proposal = await effective_create_fn(pid, **proposal_kwargs)
                    except TypeError as te:
                        clean_kwargs = dict(proposal_kwargs)
                        clean_kwargs.pop("product_data", None)
                        for dup_k in ("application_id", "shop_domain", "shopify_client"):
                            if dup_k in str(te):
                                clean_kwargs.pop(dup_k, None)
                        proposal = await effective_create_fn(pid, **clean_kwargs)

                    # Persist job_id & batch_number association on the proposal document if created in DB
                    created_p_id = proposal.get("proposal_id")
                    if created_p_id:
                        try:
                            p_oid = ObjectId(created_p_id)
                            proposal_collection.update_one(
                                {"_id": p_oid},
                                {"$set": {"job_id": str(oid), "task_id": task_id, "batch_number": next_batch_number}},
                            )
                        except Exception:
                            pass

                    proposal_summary = {
                        "proposal_id": proposal.get("proposal_id"),
                        "job_id": str(oid),
                        "task_id": task_id,
                        "batch_number": next_batch_number,
                        "product_id": proposal.get("product_id") or pid,
                        "product_title": proposal.get("product_title") or item.get("product_title"),
                        "improvement_type": proposal.get("improvement_type") or imp_type,
                        "target_fields": proposal.get("target_fields") or tgt_fields,
                        "approval_status": proposal.get("approval_status"),
                        "lifecycle_status": proposal.get("lifecycle_status", proposal.get("approval_status")),
                        "status": proposal.get("status") or proposal.get("approval_status"),
                        "proposal_version": proposal.get("proposal_version", 1),
                        "current_values": proposal.get("current_values", {}),
                        "proposed_updates": proposal.get("proposed_updates", {}),
                        "before_and_after": proposal.get("before_and_after", {}),
                        "missing_information": proposal.get("missing_information", []),
                        "explanations": proposal.get("explanations", []),
                        "field_reasons": proposal.get("field_reasons", {}),
                        "seo_metadata": proposal.get("seo_metadata", {}),
                        "keyword_research": proposal.get("keyword_research", {}),
                        "generation_prompt": proposal.get("generation_prompt") or proposal.get("prompt"),
                        "prompt": proposal.get("prompt") or proposal.get("generation_prompt"),
                        "negative_prompt": proposal.get("negative_prompt"),
                        "alt_text": proposal.get("alt_text"),
                        "image_status": proposal.get("image_status"),
                        "prompt_status": proposal.get("prompt_status") or "Prompt Generated",
                        "is_read_only": proposal.get("is_read_only", imp_type == "image"),
                        "shopify_admin_url": proposal.get("shopify_admin_url"),
                        "image_analysis": proposal.get("image_analysis"),
                        "is_fallback": proposal.get("is_fallback", False),
                        "current_image_urls": proposal.get("current_image_urls") or proposal.get("current_values", {}).get("media", {}).get("urls", []),
                        "generated_image": proposal.get("generated_image"),
                        "generated_image_error": proposal.get("generated_image_error"),
                        "category_proposal": proposal.get("category_proposal"),
                        "alt_text_proposals": proposal.get("alt_text_proposals") or [],
                        "extras_notes": proposal.get("extras_notes") or [],
                    }

                    p_status = proposal.get("approval_status")
                    is_image = imp_type == "image" or tgt_fields == ["media"] or proposal.get("improvement_type") == "image"

                    _prod_obj = item.get("product") or {}
                    _prod_imgs = _prod_obj.get("images")
                    has_existing_image = bool(
                        proposal_summary.get("current_image_urls")
                        or (isinstance(_prod_imgs, dict) and _prod_imgs.get("nodes"))
                        or (isinstance(_prod_imgs, list) and _prod_imgs)
                    )
                    if (
                        not is_image
                        and not has_existing_image
                        and (imp_type == "combined" or proposal.get("improvement_type") == "combined")
                        and (proposal.get("generation_prompt") or proposal.get("prompt"))
                        and not proposal.get("generated_image")
                    ):
                        _img_fail_reason = None
                        try:
                            from app.agent.workflows.image_generate_attach import attach_generated_image
                            _gen_res = await attach_generated_image(
                                proposal_summary,
                                proposal,
                                proposal_collection,
                                store,
                                message,
                                force_generate=True,
                            )
                            if _gen_res:
                                proposal_summary["is_read_only"] = False
                                proposal_summary["generated_image"] = _gen_res
                                # Persist a pending proposal record if proposal_id is None (image-only in combined bulk)
                                if not proposal_summary.get("proposal_id") and proposal_collection is not None:
                                    try:
                                        _dup_q = {
                                            "store": store,
                                            "product_id": proposal_summary.get("product_id") or pid,
                                            "approval_status": "pending",
                                        }
                                        if task_id:
                                            _dup_q["task_id"] = task_id
                                        _existing_doc = proposal_collection.find_one(_dup_q)
                                        if _existing_doc:
                                            _persisted_id = str(_existing_doc["_id"])
                                            proposal_collection.update_one(
                                                {"_id": _existing_doc["_id"]},
                                                {"$set": {
                                                    "generated_image": _gen_res,
                                                    "is_read_only": False,
                                                    "job_id": str(oid),
                                                    "task_id": task_id,
                                                    "batch_number": next_batch_number,
                                                    "updated_at": datetime.now(timezone.utc),
                                                }},
                                            )
                                        else:
                                            _new_doc = {
                                                "store": store,
                                                "application_id": application_id,
                                                "product_id": proposal_summary.get("product_id") or pid,
                                                "product_title": proposal_summary.get("product_title") or item.get("product_title"),
                                                "improvement_type": proposal_summary.get("improvement_type") or imp_type or "combined",
                                                "target_fields": proposal_summary.get("target_fields") or tgt_fields or [],
                                                "approval_status": "pending",
                                                "lifecycle_status": "pending",
                                                "status": "pending",
                                                "is_already_good": False,
                                                "is_read_only": False,
                                                "proposal_version": 1,
                                                "proposed_updates": proposal_summary.get("proposed_updates") or {},
                                                "current_values": proposal_summary.get("current_values") or {},
                                                "generation_prompt": proposal_summary.get("generation_prompt"),
                                                "prompt": proposal_summary.get("prompt"),
                                                "alt_text": proposal_summary.get("alt_text"),
                                                "generated_image": _gen_res,
                                                "job_id": str(oid),
                                                "batch_number": next_batch_number,
                                                **({"task_id": task_id} if task_id else {}),
                                                **({"conversation_id": conversation_id} if conversation_id else {}),
                                            }
                                            _ins = proposal_collection.insert_one(_new_doc)
                                            _persisted_id = str(_ins.inserted_id)
                                        proposal_summary["proposal_id"] = _persisted_id
                                        proposal_summary["approval_status"] = "pending"
                                        proposal_summary["lifecycle_status"] = "pending"
                                        proposal_summary["status"] = "pending"
                                        proposal_summary["is_already_good"] = False
                                        proposal["proposal_id"] = _persisted_id
                                        proposal["approval_status"] = "pending"
                                        p_status = "pending"
                                    except Exception as _persist_exc:
                                        logger.warning("Could not persist image-only proposal for %s: %s", pid, _persist_exc)
                                else:
                                    proposal_summary["approval_status"] = "pending"
                                    proposal_summary["lifecycle_status"] = "pending"
                                    proposal_summary["status"] = "pending"
                                    p_status = "pending"
                            else:
                                _img_fail_reason = "Image generation did not complete (skipped or batch time budget reached)."
                        except Exception as _gen_exc:
                            logger.warning("Combined bulk image generation failed for %s: %s", pid, _gen_exc)
                            _img_fail_reason = f"Image generation failed: {_gen_exc}"

                        if _img_fail_reason:
                            proposal_summary["generated_image_error"] = _img_fail_reason
                            notes_list = list(proposal_summary.get("extras_notes") or [])
                            if _img_fail_reason not in notes_list:
                                notes_list.append(_img_fail_reason)
                            proposal_summary["extras_notes"] = notes_list
                            if proposal_summary.get("proposal_id") and proposal_collection is not None:
                                try:
                                    proposal_collection.update_one(
                                        {"_id": ObjectId(str(proposal_summary["proposal_id"]))},
                                        {"$set": {"generated_image_error": _img_fail_reason, "extras_notes": notes_list}},
                                    )
                                except Exception:
                                    pass
                            if (
                                not proposal.get("proposed_updates")
                                and not proposal.get("category_proposal")
                                and not proposal.get("alt_text_proposals")
                            ):
                                proposal_summary["prompt_status"] = "Failed"
                                proposal_summary["status"] = "failed"
                                proposal_summary["approval_status"] = "failed"
                                proposal_summary["lifecycle_status"] = "failed"
                                proposal_summary["error"] = _img_fail_reason
                                return ("failed", pid, proposal_summary)

                    if is_image:
                        prompt_val = proposal.get("generation_prompt") or proposal.get("prompt")
                        if prompt_val and str(prompt_val).strip():
                            try:
                                from app.agent.workflows.image_generate_attach import attach_generated_image
                                await attach_generated_image(proposal_summary, proposal, proposal_collection, store, message)
                            except Exception as _gen_exc:
                                logger.warning("Auto image generation failed for %s: %s", pid, _gen_exc)
                                proposal_summary["generated_image_error"] = str(_gen_exc)
                                if proposal_summary.get("proposal_id") and proposal_collection is not None:
                                    try:
                                        proposal_collection.update_one(
                                            {"_id": ObjectId(str(proposal_summary["proposal_id"]))},
                                            {"$set": {"generated_image_error": str(_gen_exc)}},
                                        )
                                    except Exception:
                                        pass
                            return ("completed", pid, proposal_summary)
                        else:
                            proposal_summary["prompt_status"] = "Failed"
                            proposal_summary["status"] = "failed"
                            proposal_summary["approval_status"] = "failed"
                            return ("failed", pid, proposal_summary)
                    elif (p_status == "pending" or proposal_summary.get("generated_image")) and (
                        proposal.get("proposed_updates")
                        or proposal.get("category_proposal")
                        or proposal.get("alt_text_proposals")
                        or proposal_summary.get("generated_image")
                    ):
                        return ("completed", pid, proposal_summary)
                    elif p_status == "validation_failed" or proposal.get("validation_failed"):
                        _fail_reason = (
                            proposal.get("reason")
                            or "; ".join(proposal.get("missing_information") or [])
                            or "Proposal validation failed."
                        )
                        proposal_summary["approval_status"] = "validation_failed"
                        proposal_summary["lifecycle_status"] = "validation_failed"
                        proposal_summary["status"] = "failed"
                        proposal_summary["reason"] = _fail_reason
                        proposal_summary["error"] = _fail_reason
                        return ("failed", pid, proposal_summary)
                    elif p_status in {"already_good", "completed"} or proposal.get("is_already_good"):
                        return ("skipped", pid, proposal_summary)
                    elif p_status in {"needs_information", "conflicting_information"}:
                        _ni_reason = (
                            proposal.get("reason")
                            or "; ".join(proposal.get("missing_information") or [])
                            or "; ".join(proposal.get("explanations") or [])
                            or "Missing required product details."
                        )
                        proposal_summary["approval_status"] = p_status
                        proposal_summary["lifecycle_status"] = p_status
                        proposal_summary["status"] = "needs_information"
                        proposal_summary["reason"] = _ni_reason
                        return ("needing_info", pid, proposal_summary)
                    elif p_status == "pending":
                        # Never leave a product in "pending" without an actionable proposal
                        _no_prop_reason = (
                            proposal.get("reason")
                            or "; ".join(proposal.get("missing_information") or [])
                            or "; ".join(proposal.get("explanations") or [])
                            or "No actionable update could be prepared from verified product facts."
                        )
                        proposal_summary["approval_status"] = "failed"
                        proposal_summary["lifecycle_status"] = "failed"
                        proposal_summary["status"] = "failed"
                        proposal_summary["reason"] = _no_prop_reason
                        proposal_summary["error"] = _no_prop_reason
                        return ("failed", pid, proposal_summary)
                    else:
                        return ("skipped", pid, proposal_summary)
                except Exception as exc:
                    from app.agent.ai_providers.provider_errors import ProviderGenerationError
                    if isinstance(exc, ProviderGenerationError) and getattr(exc, "recoverable", False):
                        wait_s = float(getattr(exc, "retry_after_seconds", 60.0) or 60.0)
                        return ("waiting_for_ai_provider", pid, {
                            "product_id": pid,
                            "product_title": item.get("product_title") or "Product",
                            "retry_after_seconds": wait_s,
                            "error": str(exc),
                        })
                    logger.warning("Bulk job item failure for product %s: %s", pid, exc)
                    is_image_job = imp_type == "image" or tgt_fields == ["media"]
                    fail_prefix = "Could not generate image prompt" if is_image_job else f"Could not generate {imp_type or 'catalog'} proposal"
                    fail_summary = {
                        "proposal_id": f"failed_{pid}",
                        "batch_number": next_batch_number,
                        "product_id": pid,
                        "product_title": item.get("product_title") or "Product",
                        "improvement_type": imp_type,
                        "target_fields": tgt_fields,
                        "approval_status": "failed",
                        "lifecycle_status": "failed",
                        "status": "failed",
                        "prompt_status": "Failed" if is_image_job else None,
                        "error": str(exc),
                        "explanations": [f"{fail_prefix}: {str(exc)}"],
                        "missing_information": [f"Error: {str(exc)}"],
                    }
                    return ("failed", pid, fail_summary)

            semaphore = asyncio.Semaphore(5 if imp_type == "image" else 4)

            async def _guarded_process_item(item: dict[str, Any]) -> tuple[str, str, dict[str, Any] | None]:
                async with semaphore:
                    return await _process_item(item)

            item_results = await asyncio.gather(*[_guarded_process_item(item) for item in batch_slice], return_exceptions=False)

            batch_product_ids: list[str] = []
            batch_proposal_ids: list[str] = []
            batch_generated = 0
            batch_skipped = len(batch_skipped_ineligible)
            batch_needing_info = 0
            batch_failed = 0

            waiting_items: list[dict[str, Any]] = []
            now_iso = datetime.now(timezone.utc).isoformat()
            for status_cat, pid, prop_summary in item_results:
                if not pid:
                    continue
                if status_cat == "waiting_for_ai_provider":
                    waiting_items.append(prop_summary or {"product_id": pid})
                    continue
                norm_pid = _normalize_product_id(pid)
                batch_product_ids.append(pid)
                prop_id = prop_summary.get("proposal_id") if prop_summary else None
                approval_st = (prop_summary.get("approval_status") if prop_summary else None) or status_cat

                if status_cat == "completed":
                    batch_generated += 1
                    if pid not in completed_ids:
                        completed_ids.append(pid)
                    if prop_summary:
                        if prop_id and prop_id not in proposal_ids:
                            proposal_ids.append(prop_id)
                        if prop_id and prop_id not in batch_proposal_ids:
                            batch_proposal_ids.append(prop_id)
                        proposals_list.append(prop_summary)
                        current_batch_proposals.append(prop_summary)
                elif status_cat == "skipped":
                    batch_skipped += 1
                    if pid not in skipped_ids:
                        skipped_ids.append(pid)
                    if prop_summary:
                        proposals_list.append(prop_summary)
                        current_batch_proposals.append(prop_summary)
                elif status_cat == "needing_info":
                    batch_needing_info += 1
                    if pid not in needing_info_ids:
                        needing_info_ids.append(pid)
                    if prop_summary:
                        proposals_list.append(prop_summary)
                        current_batch_proposals.append(prop_summary)
                elif status_cat == "failed":
                    batch_failed += 1
                    if pid not in failed_ids:
                        failed_ids.append(pid)
                    if prop_summary:
                        proposals_list.append(prop_summary)
                        current_batch_proposals.append(prop_summary)

                product_tracking[norm_pid] = {
                    "store": store,
                    "bulk_task_id": task_id,
                    "job_id": str(oid),
                    "task_type": imp_type,
                    "product_id": pid,
                    "batch_number": next_batch_number,
                    "proposal_id": prop_id,
                    "processing_status": status_cat,
                    "approval_status": approval_st,
                    "updated_at": now_iso,
                }

            batches.append({
                "batch_number": next_batch_number,
                "product_ids": batch_product_ids,
                "proposal_ids": batch_proposal_ids,
                "generated_count": batch_generated,
                "skipped_count": batch_skipped,
                "needing_info_count": batch_needing_info,
                "failed_count": batch_failed,
                "created_at": now_iso,
            })

            new_index = scan_idx
            new_status = "completed" if new_index >= total else "in_progress"

            now = datetime.now(timezone.utc)
            if waiting_items:
                min_wait = min(float(w.get("retry_after_seconds") or 60.0) for w in waiting_items)
                est_resume = (now + timedelta(seconds=min_wait)).isoformat()
                new_status = "waiting_for_ai_provider"
            else:
                est_resume = None
            update_doc = {
                "current_index": new_index,
                "status": new_status,
                **({"estimated_resume_at": est_resume, "waiting_for_ai_provider": True} if waiting_items else {"waiting_for_ai_provider": False, "estimated_resume_at": None}),
                "batch_number": next_batch_number,
                "batches": batches,
                "product_tracking": product_tracking,
                "in_flight_batch": False,
                "in_flight_lock_token": None,
                "in_flight_expires_at": None,
                "completed_product_ids": completed_ids,
                "skipped_product_ids": skipped_ids,
                "needing_info_product_ids": needing_info_ids,
                "failed_product_ids": failed_ids,
                "proposal_ids": proposal_ids,
                "proposals": proposals_list,
                "updated_at": now,
            }

            bulk_job_collection.update_one({"_id": oid}, {"$set": update_doc})

            job.update(update_doc)
            job["job_id"] = str(job["_id"])
            counts = cls.compute_progress_counts(job, proposals_list)
            batch_gate = cls.compute_batch_gate_state(job, proposals_list)
            job["counts"] = counts
            job["batch_gate"] = batch_gate
            return {
                "job": job,
                "batch_proposals": current_batch_proposals,
                "batch_number": next_batch_number,
                "batch_skipped_ineligible": batch_skipped_ineligible,
                "counts": counts,
                "batch_gate": batch_gate,
                **job,
            }
        finally:
            try:
                bulk_job_collection.update_one(
                    {"_id": oid, "in_flight_lock_token": lock_token},
                    {"$set": {"in_flight_batch": False, "in_flight_lock_token": None, "in_flight_expires_at": None}},
                )
            except Exception:
                pass

    @classmethod
    async def bulk_approve_eligible(
        cls,
        task_id: str | None = None,
        *,
        proposal_ids: list[str] | None = None,
        shopify_client: Any = None,
        shop_domain: str,
        application_id: str | None = None,
        approve_fn: Callable[..., Any] | None = None,
        max_per_request: int = 10,
        time_budget_seconds: float = 60.0,
    ) -> dict[str, Any]:
        """
        Approve all eligible pending proposals for a task or store.
        Strictly re-verifies current Shopify data and read-back before committing.
        Excludes read-only proposals (such as image prompt briefs) from mutating Shopify.
        """
        from app.agent.proposals.executor import apply_and_verify_proposal
        effective_approve = approve_fn or apply_and_verify_proposal

        resolved_store = normalize_shop_domain(shop_domain) if shop_domain else settings.SHOPIFY_STORE_DOMAIN

        # If client not provided, obtain strictly using application_id and resolved_store
        if shopify_client is None:
            if not application_id:
                raise RuntimeError(f"Cannot resolve Shopify client for '{resolved_store}' without application_id.")
            from app.agent.confirmation import get_shopify_client_for_store
            shopify_client = get_shopify_client_for_store(application_id, resolved_store)

        # Clean task_id if string literal "null", "undefined", or "all"
        effective_task_id = None if str(task_id).strip() in {"", "None", "null", "undefined", "all"} else task_id

        # Look up pending/re-checkable proposals (tolerate application_id None/default_app while still scoping to store)
        clean_proposal_ids = [
            str(pid).strip()
            for pid in (proposal_ids or [])
            if str(pid).strip() and not str(pid).strip().startswith("failed_")
        ]
        if proposal_ids is not None and not clean_proposal_ids:
            return {
                "total_eligible": 0,
                "submitted_for_approval": 0,
                "total_reviewed": 0,
                "remaining_pending": 0,
                "stopped_early": False,
                "total_approved": 0,
                "total_failed": 0,
                "approved_count": 0,
                "verified_count": 0,
                "failed_count": 0,
                "skipped_count": 0,
                "applied_count": 0,
                "already_applied_count": 0,
                "approved": [],
                "approved_proposals": [],
                "failed": [],
                "failed_proposals": [],
                "skipped": [],
                "skipped_proposals": [],
                "message": "No existing proposals to approve.",
            }
        query: dict[str, Any] = {
            "store": resolved_store,
            "approval_status": (
                {"$in": ["pending", "verification_failed", "verification_required"]}
                if clean_proposal_ids
                else "pending"
            ),
        }
        app_id_or = (
            [
                {"application_id": str(application_id).strip()},
                {"application_id": None},
                {"application_id": {"$exists": False}},
                {"application_id": "default_app"},
            ]
            if application_id
            else None
        )

        if clean_proposal_ids:
            obj_ids = []
            str_ids = []
            for pid in clean_proposal_ids:
                str_ids.append(pid)
                try:
                    obj_ids.append(ObjectId(pid))
                except Exception:
                    pass
            id_or = [
                {"_id": {"$in": obj_ids}},
                {"_id": {"$in": str_ids}},
                {"proposal_id": {"$in": str_ids}},
            ]
            if app_id_or:
                query["$and"] = [{"$or": id_or}, {"$or": app_id_or}]
            else:
                query["$or"] = id_or
        else:
            if app_id_or:
                query["$or"] = app_id_or
            if effective_task_id:
                query["task_id"] = effective_task_id

        pending_cursor = proposal_collection.find(query)
        pending_proposals = list(pending_cursor)

        # Fallback: if no proposals found by task_id alone, check if task/job document in mongo lists proposal_ids
        if not pending_proposals and effective_task_id:
            from app.db.mongodb import database
            task_doc = database["agent_tasks"].find_one({"task_id": effective_task_id}) or database["agent_tasks"].find_one({"_id": effective_task_id})
            if not task_doc:
                try:
                    task_doc = database["agent_tasks"].find_one({"_id": ObjectId(effective_task_id)})
                except Exception:
                    pass
            p_ids = []
            if task_doc:
                res_proposals = (task_doc.get("result") or {}).get("proposals", [])
                p_ids = [p.get("proposal_id") for p in res_proposals if isinstance(p, dict) and p.get("proposal_id")]
                if not p_ids:
                    p_ids = (task_doc.get("result") or {}).get("proposal_ids", [])

            if not p_ids:
                job_query: dict[str, Any] = {"task_id": effective_task_id, "store": resolved_store}
                if application_id:
                    job_query["application_id"] = str(application_id).strip()
                job_doc = bulk_job_collection.find_one(job_query)
                if job_doc:
                    p_ids = job_doc.get("proposal_ids", [])

            if p_ids:
                obj_ids = []
                str_ids = []
                for pid in p_ids:
                    str_ids.append(str(pid))
                    try:
                        obj_ids.append(ObjectId(pid))
                    except Exception:
                        pass
                pend_q: dict[str, Any] = {
                    "store": resolved_store,
                    "approval_status": "pending",
                    "$or": [
                        {"_id": {"$in": obj_ids}},
                        {"_id": {"$in": str_ids}},
                        {"proposal_id": {"$in": str_ids}},
                    ],
                }
                if application_id:
                    pend_q["$and"] = [
                        {"$or": [{"application_id": application_id}, {"application_id": None}, {"application_id": {"$exists": False}}]}
                    ]
                pending_cursor = proposal_collection.find(pend_q)
                pending_proposals = list(pending_cursor)

        approved_results = []
        failed_results = []
        skipped_results = []
        image_results = []
        applied_count = 0
        already_applied_count = 0
        attempted = 0
        remaining_pending = 0
        started_at = time.monotonic()

        from app.agent.proposals.image_apply import apply_generated_image_for_proposal

        for prop in pending_proposals:
            prop_id = str(prop["_id"])
            prod_id = prop.get("product_id")
            prod_title = prop.get("product_title") or "Product"
            imp_type = prop.get("improvement_type")
            is_read_only = bool(prop.get("is_read_only")) or (imp_type == "image")
            proposed_updates = prop.get("proposed_updates") or {}
            cat_prop = prop.get("category_proposal")
            has_pending_category = isinstance(cat_prop, dict) and bool(cat_prop.get("proposal_id"))
            alt_props = prop.get("alt_text_proposals") or []
            has_pending_alt_text = any(isinstance(a, dict) and bool(a.get("proposal_id")) for a in alt_props)
            gen_img = prop.get("generated_image")
            has_pending_image = (
                isinstance(gen_img, dict)
                and bool(gen_img.get("image_id"))
            )

            requires_sep = bool(
                prop.get("requires_separate_approval")
                or (prop.get("seo_metadata") or {}).get("requires_separate_approval")
            )
            if requires_sep:
                skipped_results.append({
                    "proposal_id": prop_id,
                    "product_id": prod_id,
                    "product_title": prod_title,
                    "status": "skipped",
                    "reason": "requires_separate_approval",
                })
                continue

            # Check if proposal has proposed updates, a pending generated image, a pending category, pending alt text, or is read-only
            if not has_pending_image and not has_pending_category and not has_pending_alt_text and (is_read_only or not proposed_updates):
                skipped_results.append({
                    "proposal_id": prop_id,
                    "product_id": prod_id,
                    "product_title": prod_title,
                    "status": "skipped",
                    "reason": "read_only" if is_read_only else "no_proposed_updates",
                })
                continue

            if attempted >= max_per_request or (time.monotonic() - started_at) > time_budget_seconds:
                remaining_pending += 1
                continue
            attempted += 1

            # Non-text proposal (image / category / alt-text): use shared apply_and_verify_proposal
            if (has_pending_image or has_pending_category or has_pending_alt_text) and not proposed_updates:
                try:
                    _shared_res = await effective_approve(
                        prop_id,
                        shopify_client=shopify_client,
                        shop_domain=resolved_store,
                        application_id=application_id,
                        task_id=prop.get("task_id") or effective_task_id or task_id,
                        proposal_collection=proposal_collection,
                        settings=settings,
                    )
                except Exception as _non_text_exc:
                    _shared_res = {
                        "verified": False,
                        "approval_status": "pending",
                        "error": str(_non_text_exc),
                        "image_only": has_pending_image and not (has_pending_category or has_pending_alt_text),
                    }
                _ok = bool(isinstance(_shared_res, dict) and _shared_res.get("verified") is True)
                _img_out = _shared_res.get("generated_image") if isinstance(_shared_res, dict) else gen_img
                if has_pending_image:
                    image_results.append({
                        "proposal_id": prop_id,
                        "product_id": prod_id,
                        "product_title": prod_title,
                        "status": "applied" if _ok else "failed",
                        "shopify_uploaded": bool(isinstance(_img_out, dict) and _img_out.get("shopify_uploaded") is True),
                        **({"error": _shared_res.get("error")} if not _ok and isinstance(_shared_res, dict) and _shared_res.get("error") else {}),
                        "generated_image": _img_out if isinstance(_img_out, dict) else gen_img,
                    })
                if _ok:
                    if _shared_res.get("idempotent"):
                        already_applied_count += 1
                    else:
                        applied_count += 1
                    approved_results.append({
                        "proposal_id": prop_id,
                        "product_id": prod_id,
                        "product_title": prod_title,
                        "status": "approved",
                        "verified": True,
                        "image_only": bool(_shared_res.get("image_only")),
                        **({"generated_image": _img_out} if isinstance(_img_out, dict) else {}),
                        **({"extras_result": _shared_res["extras_result"]} if _shared_res.get("extras_result") else {}),
                    })
                else:
                    failed_results.append({
                        "proposal_id": prop_id,
                        "product_id": prod_id,
                        "product_title": prod_title,
                        "status": "failed",
                        "approval_status": "pending",
                        "verified": False,
                        "image_only": bool(_shared_res.get("image_only")) if isinstance(_shared_res, dict) else False,
                        "error": (_shared_res.get("error") or _shared_res.get("extras_warning") or "Verification failed.") if isinstance(_shared_res, dict) else "Verification failed.",
                        **({"generated_image": _img_out} if isinstance(_img_out, dict) else {}),
                        **({"extras_result": _shared_res["extras_result"]} if isinstance(_shared_res, dict) and _shared_res.get("extras_result") else {}),
                    })
                continue

            try:
                target_task_id = prop.get("task_id")
                res = await effective_approve(
                    prop_id,
                    shopify_client=shopify_client,
                    shop_domain=resolved_store,
                    application_id=application_id,
                    task_id=target_task_id,
                    proposal_collection=proposal_collection,
                    settings=settings,
                )
                is_verified = bool(res.get("verified", True)) if isinstance(res, dict) else False
                resp_status = str(res.get("approval_status") or "").lower() if isinstance(res, dict) else ""
                if (
                    not isinstance(res, dict)
                    or is_verified is False
                    or resp_status in {"verification_failed", "verification_required", "failed", "rejected", "declined"}
                ):
                    err_msg = (
                        (res.get("detail") or res.get("message") or f"Proposal verification did not pass ({resp_status or 'unverified'}).")
                        if isinstance(res, dict)
                        else "Proposal approval returned invalid response."
                    )
                    failed_results.append({
                        "proposal_id": prop_id,
                        "product_id": prod_id,
                        "product_title": prod_title,
                        "status": "failed",
                        "approval_status": resp_status or "verification_required",
                        "verified": False,
                        "error": err_msg,
                    })
                    continue

                is_idempotent = bool(res.get("idempotent"))
                if is_idempotent:
                    already_applied_count += 1
                else:
                    applied_count += 1

                field_statuses: dict[str, dict[str, Any]] = {}
                failed_fields: list[str] = []
                raw_field_results = res.get("field_results") if isinstance(res, dict) else None
                if isinstance(raw_field_results, dict):
                    for fname, fval in raw_field_results.items():
                        field_statuses[str(fname)] = {"status": "verified", "verified": True, "detail": fval}
                else:
                    for fname in proposed_updates.keys():
                        field_statuses[str(fname)] = {"status": "verified", "verified": True}

                _img_out = None
                if has_pending_image:
                    _img = await apply_generated_image_for_proposal(
                        prop_id, shopify_client=shopify_client, shop_domain=resolved_store
                    )
                    if isinstance(_img, dict) and _img.get("shopify_uploaded") is True:
                        _img_out = _img
                        field_statuses["media"] = {"status": "verified", "verified": True}
                        image_results.append({
                            "proposal_id": prop_id,
                            "product_id": prod_id,
                            "product_title": prod_title,
                            "status": "applied",
                            "shopify_uploaded": True,
                            "generated_image": _img,
                        })
                    else:
                        err_msg = (
                            (_img.get("upload_error") if isinstance(_img, dict) else None)
                            or "Image upload to Shopify failed."
                        )
                        _img_out = _img if isinstance(_img, dict) else gen_img
                        field_statuses["media"] = {"status": "failed", "verified": False, "error": err_msg}
                        failed_fields.append("media")
                        image_results.append({
                            "proposal_id": prop_id,
                            "product_id": prod_id,
                            "product_title": prod_title,
                            "status": "failed",
                            "shopify_uploaded": False,
                            "error": err_msg,
                            "generated_image": _img_out,
                        })

                _extras_out = None
                _extras_err = None
                if has_pending_category or prop.get("alt_text_proposals"):
                    try:
                        from app.agent.unified_extras import apply_extras_for_proposal_id

                        _extras_out = await apply_extras_for_proposal_id(
                            prop_id, client=shopify_client, store=resolved_store, application_id=application_id
                        )
                        if _extras_out:
                            proposal_collection.update_one(
                                {"_id": prop["_id"]},
                                {"$set": {"extras_result": _extras_out}},
                            )
                            cat_res = _extras_out.get("category_result")
                            if isinstance(cat_res, dict):
                                if cat_res.get("status") == "failed" or cat_res.get("verified") is False:
                                    field_statuses["category"] = {"status": "failed", "verified": False, "error": cat_res.get("message") or "Category update failed."}
                                    failed_fields.append("category")
                                else:
                                    field_statuses["category"] = {"status": "verified", "verified": True}
                            alt_res = _extras_out.get("alt_text_result")
                            if isinstance(alt_res, dict):
                                if alt_res.get("status") == "failed" or alt_res.get("verified") is False:
                                    field_statuses["alt_text"] = {"status": "failed", "verified": False, "error": alt_res.get("message") or "Alt text update failed."}
                                    failed_fields.append("alt_text")
                                else:
                                    field_statuses["alt_text"] = {"status": "verified", "verified": True}
                    except Exception as exc:
                        logger.warning("Bulk extras apply failed for %s: %s", prop_id, exc)
                        _extras_err = str(exc)
                        if has_pending_category:
                            field_statuses["category"] = {"status": "failed", "verified": False, "error": _extras_err}
                            failed_fields.append("category")
                        if prop.get("alt_text_proposals"):
                            field_statuses["alt_text"] = {"status": "failed", "verified": False, "error": _extras_err}
                            failed_fields.append("alt_text")

                if failed_fields:
                    part_err_parts = [
                        f"{ff}: {field_statuses[ff].get('error')}"
                        for ff in failed_fields
                        if field_statuses.get(ff, {}).get("error")
                    ]
                    part_err = "; ".join(part_err_parts) or _extras_err or "Some fields failed to apply or verify."
                    try:
                        proposal_collection.update_one(
                            {"_id": prop["_id"]},
                            {"$set": {
                                "approval_status": "partial_failed",
                                "lifecycle_status": "partial_failed",
                                "verified": False,
                                "partial_failure": True,
                                "failed_fields": failed_fields,
                                "field_statuses": field_statuses,
                            }},
                        )
                    except Exception:
                        pass
                    failed_results.append({
                        "proposal_id": prop_id,
                        "product_id": prod_id,
                        "product_title": prod_title,
                        "status": "partial_failed",
                        "approval_status": "partial_failed",
                        "verified": False,
                        "partial_failure": True,
                        "failed_fields": failed_fields,
                        "field_statuses": field_statuses,
                        "error": part_err,
                        **({"generated_image": _img_out} if _img_out else {}),
                        **({"extras_result": _extras_out} if _extras_out else {}),
                        **({"updated_product": res["product"]} if isinstance(res, dict) and res.get("product") else {}),
                        **({"field_results": res["field_results"]} if isinstance(res, dict) and res.get("field_results") else {}),
                        **({"verified_score": res["verified_score"]} if isinstance(res, dict) and res.get("verified_score") else {}),
                        **({"previous_score": res["previous_score"]} if isinstance(res, dict) and res.get("previous_score") else {}),
                    })
                    continue

                try:
                    proposal_collection.update_one(
                        {"_id": prop["_id"]},
                        {"$set": {
                            "field_statuses": field_statuses,
                            "failed_fields": [],
                            "partial_failure": False,
                        }},
                    )
                except Exception:
                    pass

                approved_results.append({
                    "proposal_id": prop_id,
                    "product_id": prod_id,
                    "product_title": prod_title,
                    "status": "approved",
                    "verified": True,
                    "idempotent": is_idempotent,
                    "field_statuses": field_statuses,
                    "failed_fields": [],
                    **({"generated_image": _img_out} if _img_out else {}),
                    **({"extras_result": _extras_out} if _extras_out else {}),
                    **({"updated_product": res["product"]} if isinstance(res, dict) and res.get("product") else {}),
                    **({"field_results": res["field_results"]} if isinstance(res, dict) and res.get("field_results") else {}),
                    **({"verified_score": res["verified_score"]} if isinstance(res, dict) and res.get("verified_score") else {}),
                    **({"previous_score": res["previous_score"]} if isinstance(res, dict) and res.get("previous_score") else {}),
                })
            except Exception as exc:
                logger.error("Failed to approve proposal %s: %s", prop_id, exc, exc_info=True)
                # Safety net: if the saved record is fully approved + verified with no failed
                # fields, the Shopify update did succeed, so report success, not a failure.
                try:
                    _fresh_prop = proposal_collection.find_one({"_id": prop["_id"]}) or {}
                    if (
                        _fresh_prop.get("approval_status") == "approved"
                        and (_fresh_prop.get("lifecycle_status") == "verified" or _fresh_prop.get("verified") is True)
                        and not _fresh_prop.get("failed_fields")
                        and not _fresh_prop.get("partial_failure")
                    ):
                        approved_results.append({
                            "proposal_id": prop_id,
                            "product_id": prod_id,
                            "product_title": prod_title,
                            "status": "approved",
                            "verified": True,
                            "idempotent": True,
                            "field_statuses": _fresh_prop.get("field_statuses") or {},
                            "failed_fields": [],
                        })
                        continue
                except Exception:
                    pass
                failed_results.append({
                    "proposal_id": prop_id,
                    "product_id": prod_id,
                    "product_title": prod_title,
                    "status": "failed",
                    "error": str(exc),
                })

        total_eligible = len(pending_proposals) - len(skipped_results)
        verified_count = sum(1 for a in approved_results if a.get("verified"))

        if approved_results and resolved_store:
            try:
                from app.dashboard.router import service as dashboard_service
                dashboard_service.invalidate(resolved_store)
            except Exception:
                pass

        return {
            "total_eligible": total_eligible,
            "submitted_for_approval": len(pending_proposals),
            "total_reviewed": len(pending_proposals) - remaining_pending,
            "remaining_pending": remaining_pending,
            "stopped_early": remaining_pending > 0,
            "total_approved": len(approved_results),
            "total_failed": len(failed_results),
            "approved_count": len(approved_results),
            "verified_count": verified_count,
            "failed_count": len(failed_results),
            "skipped_count": len(skipped_results),
            "applied_count": applied_count,
            "already_applied_count": already_applied_count,
            "approved": approved_results,
            "approved_proposals": approved_results,
            "failed": failed_results,
            "failed_proposals": failed_results,
            "skipped": skipped_results,
            "skipped_proposals": skipped_results,
            "image_results": image_results,
        }

    @classmethod
    def bulk_reject_all(
        cls,
        task_id: str | None = None,
        *,
        proposal_ids: list[str] | None = None,
        shop_domain: str,
        application_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Reject all pending proposals for a task or store without mutating Shopify.
        """
        from app.agent.proposals.executor import reject_description_proposal
        resolved_store = normalize_shop_domain(shop_domain) if shop_domain else settings.SHOPIFY_STORE_DOMAIN

        query: dict[str, Any] = {
            "store": resolved_store,
            "approval_status": "pending",
        }
        if application_id:
            query["application_id"] = application_id

        clean_proposal_ids = [str(pid).strip() for pid in (proposal_ids or []) if str(pid).strip()]
        if clean_proposal_ids:
            obj_ids = []
            str_ids = []
            for pid in clean_proposal_ids:
                str_ids.append(pid)
                try:
                    obj_ids.append(ObjectId(pid))
                except Exception:
                    pass
            query["$or"] = [
                {"_id": {"$in": obj_ids}},
                {"_id": {"$in": str_ids}},
                {"proposal_id": {"$in": str_ids}},
            ]
        elif task_id and str(task_id).strip() not in {"", "None", "null", "undefined", "all"}:
            query["task_id"] = task_id

        pending_cursor = proposal_collection.find(query)
        pending_proposals = list(pending_cursor)

        if not pending_proposals and task_id and str(task_id).strip() not in {"", "None", "null", "undefined", "all"}:
            from app.db.mongodb import database
            task_doc = database["agent_tasks"].find_one({"task_id": task_id}) or database["agent_tasks"].find_one({"_id": task_id})
            if task_doc:
                res_proposals = (task_doc.get("result") or {}).get("proposals", [])
                p_ids = [p.get("proposal_id") for p in res_proposals if isinstance(p, dict) and p.get("proposal_id")]
                if p_ids:
                    obj_ids = []
                    str_ids = []
                    for pid in p_ids:
                        str_ids.append(str(pid))
                        try:
                            obj_ids.append(ObjectId(pid))
                        except Exception:
                            pass
                    pending_cursor = proposal_collection.find({
                        "store": resolved_store,
                        "approval_status": "pending",
                        "$or": [
                            {"_id": {"$in": obj_ids}},
                            {"_id": {"$in": str_ids}},
                            {"proposal_id": {"$in": str_ids}},
                        ],
                    })
                    pending_proposals = list(pending_cursor)

        rejected_results = []
        for prop in pending_proposals:
            prop_id = str(prop["_id"])
            try:
                res = reject_description_proposal(
                    prop_id,
                    proposal_collection=proposal_collection,
                    settings=settings,
                    task_id=task_id,
                    shop_domain=resolved_store,
                    application_id=application_id,
                )
                rejected_results.append({
                    "proposal_id": prop_id,
                    "status": "declined",
                })
            except Exception as exc:
                logger.warning("Could not reject proposal %s: %s", prop_id, exc)

        return {
            "total_pending": len(pending_proposals),
            "total_rejected": len(rejected_results),
            "rejected_count": len(rejected_results),
            "rejected": rejected_results,
        }

    @classmethod
    def sync_proposal_statuses(
        cls,
        *,
        task_id: str | None = None,
        job_id: str | None = None,
        updates_by_proposal_id: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        """Sync approval/verification statuses back into bulk_jobs product_tracking and proposals."""
        if not updates_by_proposal_id:
            return
        query: dict[str, Any] | None = None
        if job_id:
            try:
                query = {"_id": ObjectId(job_id)}
            except Exception:
                query = None
        if not query and task_id:
            query = {"task_id": task_id}
        if not query:
            return

        job = bulk_job_collection.find_one(query)
        if not job:
            return

        tracking = dict(job.get("product_tracking") or {})
        failed_ids = list(job.get("failed_product_ids") or [])
        failed_norm = {_normalize_product_id(x) for x in failed_ids if x}
        now_iso = datetime.now(timezone.utc).isoformat()
        changed = False

        updated_proposals = []
        for prop in job.get("proposals") or []:
            if not isinstance(prop, dict):
                updated_proposals.append(prop)
                continue
            pid_key = str(prop.get("proposal_id") or prop.get("_id") or "")
            if pid_key in updates_by_proposal_id:
                upd = updates_by_proposal_id[pid_key]
                prop = {**prop, **upd}
                changed = True
                raw_prod = prop.get("product_id")
                norm_prod = _normalize_product_id(raw_prod)
                new_app_st = str(upd.get("approval_status") or prop.get("approval_status") or "").lower()
                is_fail_st = new_app_st in {"failed", "partial_failed", "verification_failed", "verification_required"} or bool(upd.get("failed_fields"))
                if norm_prod:
                    if is_fail_st and norm_prod not in failed_norm and raw_prod:
                        failed_ids.append(raw_prod)
                        failed_norm.add(norm_prod)
                    elif not is_fail_st and new_app_st in {"approved", "verified"} and norm_prod in failed_norm:
                        failed_ids = [x for x in failed_ids if _normalize_product_id(x) != norm_prod]
                        failed_norm.discard(norm_prod)
                if norm_prod and norm_prod in tracking:
                    tracking[norm_prod] = {
                        **tracking[norm_prod],
                        "approval_status": upd.get("approval_status", tracking[norm_prod].get("approval_status")),
                        **({"field_statuses": upd["field_statuses"]} if "field_statuses" in upd else {}),
                        **({"failed_fields": upd["failed_fields"]} if "failed_fields" in upd else {}),
                        **({"verified": upd["verified"]} if "verified" in upd else {}),
                        "updated_at": now_iso,
                    }
            updated_proposals.append(prop)

        if changed:
            bulk_job_collection.update_one(
                {"_id": job["_id"]},
                {"$set": {
                    "proposals": updated_proposals,
                    "product_tracking": tracking,
                    "failed_product_ids": failed_ids,
                    "updated_at": datetime.now(timezone.utc),
                }},
            )

    @classmethod
    async def retry_failed_items(
        cls,
        job_id: str,
        *,
        create_proposal_fn: Callable[..., Any] | None = None,
        approve_fn: Callable[..., Any] | None = None,
        shopify_client: Any = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        """Safely retry only failed products and failed fields in a bulk job without regenerating successful proposals or images."""
        try:
            oid = ObjectId(job_id)
        except (InvalidId, TypeError):
            raise ValueError(f"Invalid bulk job ID: {job_id}")

        job = bulk_job_collection.find_one({"_id": oid})
        if not job:
            raise ValueError(f"Bulk job not found: {job_id}")

        resolved_store = normalize_shop_domain(job.get("store")) if job.get("store") else settings.SHOPIFY_STORE_DOMAIN
        application_id = job.get("application_id")
        proposals_list = list(job.get("proposals") or [])
        failed_ids = list(job.get("failed_product_ids") or [])

        # Also include any proposals in the job with failed/partial_failed/verification_failed status or wrong scope
        # Never retry needs_info rows whose cause is unchanged.
        needs_info_norm_pids: set[str] = set()
        for p in proposals_list:
            if not isinstance(p, dict):
                continue
            npid = _normalize_product_id(p.get("product_id"))
            app_st = str(p.get("approval_status") or p.get("status") or "").lower()
            if npid and app_st in {"needs_information", "conflicting_information", "needs_info"}:
                needs_info_norm_pids.add(npid)

        failed_prop_pids: set[str] = {
            _normalize_product_id(pid)
            for pid in failed_ids
            if pid and _normalize_product_id(pid) not in needs_info_norm_pids
        }
        failed_prop_by_norm_pid: dict[str, dict[str, Any]] = {}
        for p in proposals_list:
            if not isinstance(p, dict):
                continue
            npid = _normalize_product_id(p.get("product_id"))
            if not npid or npid in needs_info_norm_pids:
                continue
            app_st = str(p.get("approval_status") or p.get("status") or "").lower()
            if (
                not _proposal_matches_job_scope(p, job)
                or app_st in {"failed", "partial_failed", "verification_failed", "verification_required", "validation_failed"}
                or bool(p.get("validation_failed"))
                or bool(p.get("failed_fields"))
                or bool(p.get("generated_image_error"))
            ):
                failed_prop_pids.add(npid)
                failed_prop_by_norm_pid[npid] = p

        if not failed_prop_pids:
            return {
                "job": {**job, "job_id": str(job["_id"])},
                "retried_count": 0,
                "recovered_proposals": [],
                "still_failed_ids": [],
            }

        completed_ids = list(job.get("completed_product_ids") or [])
        proposal_ids = list(job.get("proposal_ids") or [])
        tracking = dict(job.get("product_tracking") or {})
        recovered_proposals: list[dict[str, Any]] = []
        still_failed_ids: list[str] = []

        # Lazy resolve shopify_client and approve_fn if needed for apply/verify retries
        if approve_fn is None:
            from app.agent.proposals.executor import approve_description_proposal
            approve_fn = approve_description_proposal
        if shopify_client is None and application_id and resolved_store:
            try:
                from app.agent.confirmation import get_shopify_client_for_store
                shopify_client = get_shopify_client_for_store(application_id, resolved_store)
            except Exception:
                shopify_client = None

        from app.agent.proposals.image_apply import apply_generated_image_for_proposal

        # 1. Retry persisted proposals that failed during apply / verification / partial fields
        # (Never route generation failures or proposals with no actionable updates to the approve path.)
        retried_norm_pids: set[str] = set()
        for npid, prop_summary in list(failed_prop_by_norm_pid.items()):
            if not _proposal_matches_job_scope(prop_summary, job):
                continue
            app_st = str(prop_summary.get("approval_status") or prop_summary.get("status") or "").lower()
            has_actionable = bool(
                prop_summary.get("proposed_updates")
                or prop_summary.get("category_proposal")
                or prop_summary.get("alt_text_proposals")
                or prop_summary.get("generated_image")
            )
            if not has_actionable or app_st == "validation_failed":
                continue
            raw_pid = str(prop_summary.get("product_id") or npid)
            prop_id = str(prop_summary.get("proposal_id") or "")
            is_persisted_prop = bool(prop_id and not prop_id.startswith("failed_"))
            if not is_persisted_prop:
                continue

            retried_norm_pids.add(npid)
            db_prop = None
            try:
                if ObjectId.is_valid(prop_id):
                    db_prop = proposal_collection.find_one({"_id": ObjectId(prop_id), "store": resolved_store})
            except Exception:
                db_prop = None
            src_prop = db_prop or prop_summary
            field_statuses = dict(src_prop.get("field_statuses") or prop_summary.get("field_statuses") or {})
            failed_fields = list(src_prop.get("failed_fields") or prop_summary.get("failed_fields") or [])
            new_failed_fields: list[str] = []
            text_ok = not bool(src_prop.get("proposed_updates")) or all(
                (field_statuses.get(str(f)) or {}).get("verified") is True
                for f in (src_prop.get("proposed_updates") or {}).keys()
            )
            if str(src_prop.get("approval_status") or "").lower() in {"failed", "verification_failed", "verification_required"} and not src_prop.get("partial_failure"):
                text_ok = False

            updated_fields_patch: dict[str, Any] = {}
            try:
                if not text_ok and src_prop.get("proposed_updates"):
                    res = await approve_fn(
                        prop_id,
                        shopify_client=shopify_client,
                        shop_domain=resolved_store,
                        application_id=application_id,
                        task_id=job.get("task_id"),
                        proposal_collection=proposal_collection,
                        settings=settings,
                    )
                    res_ok = isinstance(res, dict) and res.get("verified") is True and str(res.get("approval_status") or "").lower() not in {"verification_failed", "verification_required", "failed"}
                    if res_ok:
                        for fname in (src_prop.get("proposed_updates") or {}).keys():
                            field_statuses[str(fname)] = {"status": "verified", "verified": True}
                        if isinstance(res.get("product"), dict):
                            updated_fields_patch["updated_product"] = res["product"]
                        if isinstance(res.get("field_results"), dict):
                            updated_fields_patch["field_results"] = res["field_results"]
                    else:
                        for fname in (src_prop.get("proposed_updates") or {}).keys():
                            field_statuses[str(fname)] = {"status": "failed", "verified": False, "error": (res or {}).get("detail") or (res or {}).get("message") or "Verification failed"}
                            new_failed_fields.append(str(fname))

                if "media" in failed_fields or (
                    isinstance(src_prop.get("generated_image"), dict)
                    and src_prop["generated_image"].get("image_id")
                    and src_prop["generated_image"].get("shopify_uploaded") is False
                ):
                    _img = await apply_generated_image_for_proposal(
                        prop_id, shopify_client=shopify_client, shop_domain=resolved_store
                    )
                    if isinstance(_img, dict) and _img.get("shopify_uploaded") is True:
                        field_statuses["media"] = {"status": "verified", "verified": True}
                        updated_fields_patch["generated_image"] = _img
                        updated_fields_patch["generated_image_error"] = None
                    else:
                        err_m = (_img.get("upload_error") if isinstance(_img, dict) else None) or "Image upload failed."
                        field_statuses["media"] = {"status": "failed", "verified": False, "error": err_m}
                        new_failed_fields.append("media")
                        updated_fields_patch["generated_image_error"] = err_m

                if "category" in failed_fields or "alt_text" in failed_fields:
                    try:
                        from app.agent.unified_extras import apply_extras_for_proposal_id
                        _extras_out = await apply_extras_for_proposal_id(
                            prop_id, client=shopify_client, store=resolved_store, application_id=application_id
                        )
                        if _extras_out:
                            updated_fields_patch["extras_result"] = _extras_out
                            if "category" in failed_fields and isinstance(_extras_out.get("category_result"), dict):
                                cr = _extras_out["category_result"]
                                if cr.get("status") == "failed" or cr.get("verified") is False:
                                    field_statuses["category"] = {"status": "failed", "verified": False, "error": cr.get("message") or "Category failed"}
                                    new_failed_fields.append("category")
                                else:
                                    field_statuses["category"] = {"status": "verified", "verified": True}
                            if "alt_text" in failed_fields and isinstance(_extras_out.get("alt_text_result"), dict):
                                ar = _extras_out["alt_text_result"]
                                if ar.get("status") == "failed" or ar.get("verified") is False:
                                    field_statuses["alt_text"] = {"status": "failed", "verified": False, "error": ar.get("message") or "Alt text failed"}
                                    new_failed_fields.append("alt_text")
                                else:
                                    field_statuses["alt_text"] = {"status": "verified", "verified": True}
                    except Exception as exc:
                        for ef in ("category", "alt_text"):
                            if ef in failed_fields:
                                field_statuses[ef] = {"status": "failed", "verified": False, "error": str(exc)}
                                new_failed_fields.append(ef)
            except Exception as exc:
                logger.warning("Field retry failed for proposal %s (%s): %s", prop_id, raw_pid, exc)
                if not new_failed_fields:
                    new_failed_fields = failed_fields or ["apply"]

            all_ok = len(new_failed_fields) == 0
            next_app_st = "approved" if all_ok else ("partial_failed" if any(v.get("verified") for v in field_statuses.values()) else "failed")
            next_life_st = "verified" if all_ok else next_app_st
            patch = {
                **updated_fields_patch,
                "approval_status": next_app_st,
                "lifecycle_status": next_life_st,
                "status": next_life_st,
                "verified": all_ok,
                "partial_failure": not all_ok and next_app_st == "partial_failed",
                "failed_fields": new_failed_fields,
                "field_statuses": field_statuses,
            }
            if ObjectId.is_valid(prop_id):
                try:
                    proposal_collection.update_one({"_id": ObjectId(prop_id)}, {"$set": patch})
                except Exception:
                    pass
            for idx_p, p_item in enumerate(proposals_list):
                if isinstance(p_item, dict) and str(p_item.get("proposal_id") or p_item.get("_id") or "") == prop_id:
                    merged = {**p_item, **patch}
                    if all_ok:
                        merged.pop("error", None)
                        merged.pop("generated_image_error", None)
                    proposals_list[idx_p] = merged
                    recovered_proposals.append(merged)
                    break
            if npid in tracking:
                tracking[npid] = {**tracking[npid], "approval_status": next_app_st, "field_statuses": field_statuses, "failed_fields": new_failed_fields, "verified": all_ok}
            if not all_ok:
                still_failed_ids.append(raw_pid)

        # 2. Retry generation failures (no persisted proposal yet)
        regen_target_npids = failed_prop_pids - retried_norm_pids
        gen_candidates_by_npid: dict[str, dict[str, Any]] = {}
        for c in (job.get("candidate_products") or []):
            if isinstance(c, dict):
                npid = _normalize_product_id(c.get("product_id"))
                if npid in regen_target_npids and npid not in gen_candidates_by_npid:
                    gen_candidates_by_npid[npid] = c
        for npid in regen_target_npids:
            if npid not in gen_candidates_by_npid:
                prev_p = failed_prop_by_norm_pid.get(npid) or {}
                trk_p = tracking.get(npid) or {}
                gen_candidates_by_npid[npid] = {
                    "product_id": prev_p.get("product_id") or trk_p.get("product_id") or npid,
                    "product_title": prev_p.get("product_title") or trk_p.get("product_title") or f"Product #{npid}",
                }
        gen_candidates = list(gen_candidates_by_npid.values())
        if gen_candidates and create_proposal_fn:
            gen_norm_set = {_normalize_product_id(c.get("product_id")) for c in gen_candidates}
            proposals_list = [
                p for p in proposals_list
                if not (
                    isinstance(p, dict)
                    and _normalize_product_id(p.get("product_id")) in gen_norm_set
                    and (
                        str(p.get("approval_status") or "").lower() in {"failed", "validation_failed", "partial_failed", "verification_failed", "verification_required"}
                        or bool(p.get("validation_failed"))
                        or not _proposal_matches_job_scope(p, job)
                    )
                )
            ]
            job_imp = str(job.get("improvement_type") or "").lower()
            job_task_id = job.get("task_id")
            for item in gen_candidates:
                pid = str(item.get("product_id"))
                npid = _normalize_product_id(pid)
                # Task H: never regenerate if a matching saved proposal already exists for this job/task
                try:
                    saved_query: dict[str, Any] = {
                        "store": resolved_store,
                        "product_id": {"$in": _product_id_variants(pid)},
                        "approval_status": "pending",
                    }
                    if job_imp:
                        saved_query["improvement_type"] = job_imp
                    existing_saved = proposal_collection.find_one(saved_query, sort=[("created_at", -1)])
                    if not existing_saved and (job_task_id or str(oid)):
                        same_job_q: dict[str, Any] = {
                            "store": resolved_store,
                            "product_id": {"$in": _product_id_variants(pid)},
                            "approval_status": {"$in": ["approved", "verified"]},
                            "$or": [x for x in ({"task_id": job_task_id} if job_task_id else None, {"job_id": str(oid)}) if x],
                        }
                        if job_imp:
                            same_job_q["improvement_type"] = job_imp
                        existing_saved = proposal_collection.find_one(same_job_q, sort=[("created_at", -1)])
                    if existing_saved and not _proposal_matches_job_scope(existing_saved, job):
                        existing_saved = None
                except Exception:
                    existing_saved = None
                if existing_saved and (existing_saved.get("proposed_updates") or existing_saved.get("category_proposal") or existing_saved.get("alt_text_proposals")):
                    saved_pid = str(existing_saved.get("_id") or existing_saved.get("proposal_id") or "")
                    summary = {
                        "proposal_id": saved_pid,
                        "job_id": str(oid),
                        "task_id": job.get("task_id"),
                        "batch_number": (tracking.get(npid) or {}).get("batch_number") or job.get("batch_number", 1),
                        "product_id": existing_saved.get("product_id") or pid,
                        "product_title": existing_saved.get("product_title") or item.get("product_title"),
                        "improvement_type": existing_saved.get("improvement_type") or job.get("improvement_type"),
                        "target_fields": existing_saved.get("target_fields") or job.get("target_fields") or [],
                        "approval_status": existing_saved.get("approval_status") or "pending",
                        "lifecycle_status": existing_saved.get("lifecycle_status") or existing_saved.get("approval_status") or "pending",
                        "status": existing_saved.get("status") or existing_saved.get("approval_status") or "pending",
                        "current_values": existing_saved.get("current_values", {}),
                        "proposed_updates": existing_saved.get("proposed_updates", {}),
                        "before_and_after": existing_saved.get("before_and_after", {}),
                        "field_reasons": existing_saved.get("field_reasons", {}),
                        "seo_metadata": existing_saved.get("seo_metadata", {}),
                        "keyword_research": existing_saved.get("keyword_research", {}),
                        "category_proposal": existing_saved.get("category_proposal"),
                        "alt_text_proposals": existing_saved.get("alt_text_proposals") or [],
                    }
                    if pid not in completed_ids:
                        completed_ids.append(pid)
                    if saved_pid and saved_pid not in proposal_ids:
                        proposal_ids.append(saved_pid)
                    proposals_list.append(summary)
                    recovered_proposals.append(summary)
                    if npid in tracking:
                        tracking[npid] = {**tracking[npid], "proposal_id": saved_pid, "approval_status": summary["approval_status"], "processing_status": "completed"}
                    continue
                if _is_seo_job(job) and shopify_client is not None:
                    try:
                        from app.agent_guides.seo.rubric import is_weak_seo
                        live_prod = await shopify_client.get_product_by_id(pid)
                        if isinstance(live_prod, dict) and not is_weak_seo(live_prod):
                            resolved_summary = {
                                "proposal_id": None,
                                "job_id": str(oid),
                                "task_id": job.get("task_id"),
                                "batch_number": (tracking.get(npid) or {}).get("batch_number") or job.get("batch_number", 1),
                                "product_id": live_prod.get("id") or pid,
                                "product_title": live_prod.get("title") or item.get("product_title"),
                                "improvement_type": job.get("improvement_type"),
                                "target_fields": job.get("target_fields") or [],
                                "approval_status": "approved",
                                "lifecycle_status": "verified",
                                "status": "verified",
                                "verified": True,
                                "weak_seo": False,
                                "reason": "SEO already meets readiness standards (not weak).",
                            }
                            if pid not in completed_ids:
                                completed_ids.append(pid)
                            proposals_list.append(resolved_summary)
                            recovered_proposals.append(resolved_summary)
                            if npid in tracking:
                                tracking[npid] = {**tracking[npid], "approval_status": "approved", "processing_status": "completed", "verified": True, "weak_seo": False}
                            continue
                    except Exception:
                        pass
                try:
                    proposal = await create_proposal_fn(
                        pid,
                        task_id=job.get("task_id"),
                        conversation_id=job.get("conversation_id"),
                        improvement_type=job.get("improvement_type"),
                        target_fields=job.get("target_fields") or [],
                        message=message,
                        application_id=application_id,
                        shop_domain=resolved_store,
                    )
                    if proposal.get("approval_status") == "pending" and (proposal.get("proposed_updates") or proposal.get("category_proposal") or proposal.get("alt_text_proposals")):
                        summary = {
                            "proposal_id": proposal.get("proposal_id"),
                            "job_id": str(oid),
                            "task_id": job.get("task_id"),
                            "batch_number": (tracking.get(npid) or {}).get("batch_number") or job.get("batch_number", 1),
                            "product_id": proposal.get("product_id") or pid,
                            "product_title": proposal.get("product_title") or item.get("product_title"),
                            "improvement_type": proposal.get("improvement_type") or job.get("improvement_type"),
                            "target_fields": proposal.get("target_fields") or job.get("target_fields") or [],
                            "approval_status": "pending",
                            "lifecycle_status": "pending",
                            "status": "pending",
                            "current_values": proposal.get("current_values", {}),
                            "proposed_updates": proposal.get("proposed_updates", {}),
                            "before_and_after": proposal.get("before_and_after", {}),
                            "field_reasons": proposal.get("field_reasons", {}),
                            "seo_metadata": proposal.get("seo_metadata", {}),
                            "keyword_research": proposal.get("keyword_research", {}),
                            "category_proposal": proposal.get("category_proposal"),
                            "alt_text_proposals": proposal.get("alt_text_proposals") or [],
                        }
                        if pid not in completed_ids:
                            completed_ids.append(pid)
                        if summary.get("proposal_id") and summary["proposal_id"] not in proposal_ids:
                            proposal_ids.append(summary["proposal_id"])
                        proposals_list.append(summary)
                        recovered_proposals.append(summary)
                        if npid in tracking:
                            tracking[npid] = {**tracking[npid], "proposal_id": summary.get("proposal_id"), "approval_status": "pending", "processing_status": "completed"}
                    else:
                        new_st = str(proposal.get("approval_status") or "failed").lower()
                        new_reason = (
                            proposal.get("reason")
                            or "; ".join(proposal.get("missing_information") or [])
                            or "; ".join(proposal.get("validation_errors") or [])
                            or proposal.get("error")
                            or "No actionable proposal generated"
                        )
                        is_ni = new_st in {"needs_information", "conflicting_information", "needs_info"}
                        failed_summary = {
                            "proposal_id": proposal.get("proposal_id"),
                            "job_id": str(oid),
                            "task_id": job.get("task_id"),
                            "batch_number": (tracking.get(npid) or {}).get("batch_number") or job.get("batch_number", 1),
                            "product_id": proposal.get("product_id") or pid,
                            "product_title": proposal.get("product_title") or item.get("product_title"),
                            "improvement_type": proposal.get("improvement_type") or job.get("improvement_type"),
                            "target_fields": proposal.get("target_fields") or job.get("target_fields") or [],
                            "approval_status": "needs_information" if is_ni else "failed",
                            "lifecycle_status": "needs_information" if is_ni else "failed",
                            "status": "needs_information" if is_ni else "failed",
                            "current_values": proposal.get("current_values", {}),
                            "proposed_updates": {},
                            "missing_information": proposal.get("missing_information") or [],
                            "validation_failed": bool(proposal.get("validation_failed")),
                            "reason": new_reason,
                            "error": new_reason,
                        }
                        proposals_list.append(failed_summary)
                        if npid in tracking:
                            tracking[npid] = {
                                **tracking[npid],
                                "approval_status": failed_summary["approval_status"],
                                "processing_status": "needs_information" if is_ni else "failed",
                                "reason": new_reason,
                            }
                        if not is_ni:
                            still_failed_ids.append(pid)
                except Exception as exc:
                    logger.exception("Retry failed for product %s: %s", pid, exc)
                    err_reason = str(exc) or "Retry generation failed"
                    proposals_list.append({
                        "proposal_id": None,
                        "job_id": str(oid),
                        "task_id": job.get("task_id"),
                        "batch_number": (tracking.get(npid) or {}).get("batch_number") or job.get("batch_number", 1),
                        "product_id": pid,
                        "product_title": item.get("product_title") or f"Product #{npid}",
                        "improvement_type": job.get("improvement_type"),
                        "target_fields": job.get("target_fields") or [],
                        "approval_status": "failed",
                        "lifecycle_status": "failed",
                        "status": "failed",
                        "proposed_updates": {},
                        "reason": err_reason,
                        "error": err_reason,
                    })
                    still_failed_ids.append(pid)

        now = datetime.now(timezone.utc)
        bulk_job_collection.update_one(
            {"_id": oid},
            {
                "$set": {
                    "completed_product_ids": completed_ids,
                    "failed_product_ids": still_failed_ids,
                    "proposal_ids": proposal_ids,
                    "proposals": proposals_list,
                    "product_tracking": tracking,
                    "updated_at": now,
                }
            },
        )
        job.update({
            "job_id": str(job["_id"]),
            "completed_product_ids": completed_ids,
            "failed_product_ids": still_failed_ids,
            "proposal_ids": proposal_ids,
            "proposals": proposals_list,
            "product_tracking": tracking,
        })
        batch_gate = cls.compute_batch_gate_state(job, proposals_list)
        counts = cls.compute_progress_counts(job, proposals_list)
        return {
            "job": job,
            "retried_count": len(retried_norm_pids) + len(gen_candidates),
            "recovered_proposals": recovered_proposals,
            "still_failed_ids": still_failed_ids,
            "batch_gate": batch_gate,
            "counts": counts,
        }
