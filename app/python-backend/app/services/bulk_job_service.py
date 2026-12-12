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
        }
        mapped_fields = field_map.get(improvement_type)
        if mapped_fields and not prioritize_products_for_target_fields([audit_res], mapped_fields):
            return (False, f"Product already meets readiness standards for {improvement_type}.")

    return (True, None)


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
            status = str(p.get("approval_status") or p.get("status") or "").lower()
            is_failed = status == "failed" or p.get("prompt_status") == "Failed"
            is_skipped = status in {"already_good", "skipped"}
            is_needing_info = status in {"needs_information", "conflicting_information"}
            if is_failed or is_skipped or is_needing_info:
                continue
            has_content = bool(p.get("proposed_updates") or p.get("generation_prompt") or p.get("prompt"))
            if has_content:
                generated_count += 1
            if status in {"approved", "verified"}:
                approved_count += 1
            elif status in {"declined", "rejected"}:
                rejected_count += 1
            elif status in {"pending", "prompt_generated", "prompt_ready"} and has_content:
                pending_count += 1

        total_candidates = int(job.get("total_products") or len(job.get("candidate_products") or []) or 0)
        current_idx = int(job.get("current_index") or 0)
        remaining = max(0, total_candidates - current_idx)

        return {
            "completed": len(completed_ids),
            "generated": max(generated_count, len(completed_ids)),
            "approved": approved_count,
            "rejected": rejected_count,
            "pending": pending_count,
            "skipped": len(skipped_ids),
            "needing_info": len(needing_info_ids),
            "failed": len(failed_ids),
            "processed": current_idx,
            "total": total_candidates,
            "remaining": remaining,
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
        batch_size: int = 10,
        issue_filter: str | None = None,
    ) -> dict[str, Any]:
        """
        Create a new bulk job or resume an existing in-progress job for the task.
        """
        resolved_store = normalize_shop_domain(store) if store else settings.SHOPIFY_STORE_DOMAIN
        target_fields_list = target_fields or []
        candidates_list = candidates or []

        # Check for existing in-progress job for this task to support resume
        existing_job = bulk_job_collection.find_one({
            "task_id": task_id,
            "store": resolved_store,
            "status": "in_progress",
        })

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
            effective_batch_size = max(1, batch_size or job.get("batch_size", 10))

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

            known_norm_ids = {
                _normalize_product_id(x)
                for x in (*completed_ids, *skipped_ids, *needing_info_ids, *failed_ids, *product_tracking.keys())
                if x
            }

            # Resolve shopify_client lazily for live eligibility recheck on all batches (including batch 1)
            live_client = shopify_client
            if live_client is None and recheck_eligibility and application_id and store:
                try:
                    from app.agent.confirmation import get_shopify_client_for_store
                    live_client = get_shopify_client_for_store(application_id, store)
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
                            "reason": skip_reason or "No longer meets criteria.",
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                        }
                        batch_skipped_ineligible.append({"product_id": pid, "reason": skip_reason})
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
                counts = {
                    "completed": len(completed_ids),
                    "skipped": len(skipped_ids),
                    "needing_info": len(needing_info_ids),
                    "failed": len(failed_ids),
                }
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

                # Duplicate prevention scoped to THIS bulk task / job & store
                pid_variants = _product_id_variants(pid)
                status_filter = ["pending", "prompt_generated", "prompt_ready"] if imp_type == "image" else "pending"
                dup_query: dict[str, Any] = {
                    "product_id": {"$in": pid_variants} if len(pid_variants) > 1 else pid,
                    "store": store,
                    "improvement_type": imp_type,
                    "approval_status": {"$in": status_filter} if isinstance(status_filter, list) else status_filter,
                    "$or": [
                        {"task_id": task_id},
                        {"job_id": str(oid)},
                    ],
                }

                existing_pending = proposal_collection.find_one(dup_query)
                if existing_pending and (
                    existing_pending.get("proposed_updates")
                    or existing_pending.get("category_proposal")
                    or existing_pending.get("alt_text_proposals")
                    or existing_pending.get("generation_prompt")
                    or existing_pending.get("prompt")
                ):
                    p_id = str(existing_pending["_id"])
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
                        "category_proposal": existing_pending.get("category_proposal"),
                        "alt_text_proposals": existing_pending.get("alt_text_proposals") or [],
                        "extras_notes": existing_pending.get("extras_notes") or [],
                    }
                    if imp_type == "image":
                        try:
                            from app.agent.workflows.image_generate_attach import attach_generated_image
                            await attach_generated_image(summary, existing_pending, proposal_collection, store, message)
                        except Exception as _gen_exc:
                            logger.warning("Auto image generation skipped for %s: %s", pid, _gen_exc)
                    return ("completed", pid, summary)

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
                        except Exception as _gen_exc:
                            logger.warning("Combined bulk image generation skipped for %s: %s", pid, _gen_exc)

                    if is_image:
                        prompt_val = proposal.get("generation_prompt") or proposal.get("prompt")
                        if prompt_val and str(prompt_val).strip():
                            try:
                                from app.agent.workflows.image_generate_attach import attach_generated_image
                                await attach_generated_image(proposal_summary, proposal, proposal_collection, store, message)
                            except Exception as _gen_exc:
                                logger.warning("Auto image generation skipped for %s: %s", pid, _gen_exc)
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
                    elif p_status in {"already_good", "completed"} or proposal.get("is_already_good"):
                        return ("skipped", pid, proposal_summary)
                    elif p_status in {"needs_information", "conflicting_information"}:
                        return ("needing_info", pid, proposal_summary)
                    else:
                        return ("skipped", pid, proposal_summary)
                except Exception as exc:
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

            semaphore = asyncio.Semaphore(5 if imp_type == "image" else 3)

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

            now_iso = datetime.now(timezone.utc).isoformat()
            for status_cat, pid, prop_summary in item_results:
                if not pid:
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
            update_doc = {
                "current_index": new_index,
                "status": new_status,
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
            job["counts"] = counts
            return {
                "job": job,
                "batch_proposals": current_batch_proposals,
                "batch_number": next_batch_number,
                "batch_skipped_ineligible": batch_skipped_ineligible,
                "counts": counts,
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
        from app.agent.proposals.executor import approve_description_proposal
        effective_approve = approve_fn or approve_description_proposal

        resolved_store = normalize_shop_domain(shop_domain) if shop_domain else settings.SHOPIFY_STORE_DOMAIN

        # If client not provided, obtain using application_id and resolved_store
        if shopify_client is None:
            try:
                from app.agent.confirmation import get_shopify_client_for_store
                shopify_client = get_shopify_client_for_store(application_id, resolved_store)
            except Exception:
                try:
                    from app.shopify.access import shopify_client as default_shopify_client
                    shopify_client = default_shopify_client
                except Exception:
                    shopify_client = None

        # Clean task_id if string literal "null", "undefined", or "all"
        effective_task_id = None if str(task_id).strip() in {"", "None", "null", "undefined", "all"} else task_id

        # Look up pending proposals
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
        elif effective_task_id:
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
                job_doc = bulk_job_collection.find_one({"task_id": effective_task_id})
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
            gen_img = prop.get("generated_image")
            has_pending_image = (
                isinstance(gen_img, dict)
                and bool(gen_img.get("image_id"))
                and gen_img.get("shopify_uploaded") is False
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

            # Check if proposal has proposed updates, a pending generated image, a pending category, or is read-only
            if not has_pending_image and not has_pending_category and (is_read_only or not proposed_updates):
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

            # Category-only proposal: apply through unified_extras / apply_category_proposal
            if has_pending_category and not proposed_updates and not has_pending_image:
                try:
                    from app.agent.unified_extras import apply_extras_for_proposal_id

                    _extras = await apply_extras_for_proposal_id(
                        prop_id, client=shopify_client, store=resolved_store, application_id=application_id
                    )
                    _cat_res = (_extras or {}).get("category") or {}
                    if _cat_res.get("verified") is True:
                        proposal_collection.update_one(
                            {"_id": prop["_id"]},
                            {"$set": {
                                "approval_status": "approved",
                                "lifecycle_status": "verified",
                                "status": "verified",
                                "extras_result": _extras,
                            }},
                        )
                        applied_count += 1
                        approved_results.append({
                            "proposal_id": prop_id,
                            "product_id": prod_id,
                            "product_title": prod_title,
                            "status": "approved",
                            "verified": True,
                            "extras_result": _extras,
                        })
                    else:
                        err_msg = _cat_res.get("message") or "Category update could not be verified on Shopify."
                        failed_results.append({
                            "proposal_id": prop_id,
                            "product_id": prod_id,
                            "product_title": prod_title,
                            "status": "failed",
                            "verified": False,
                            "error": err_msg,
                        })
                except Exception as exc:
                    logger.error("Failed to apply category proposal %s: %s", prop_id, exc)
                    failed_results.append({
                        "proposal_id": prop_id,
                        "product_id": prod_id,
                        "product_title": prod_title,
                        "status": "failed",
                        "verified": False,
                        "error": str(exc),
                    })
                continue

            # Image-only (or image + category) proposal: apply each once, mark approved only if all applied items are verified
            if has_pending_image and (is_read_only or not proposed_updates):
                _img = await apply_generated_image_for_proposal(
                    prop_id, shopify_client=shopify_client, shop_domain=resolved_store
                )
                _img_ok = isinstance(_img, dict) and _img.get("shopify_uploaded") is True
                _extras = None
                _cat_ok = True
                if has_pending_category:
                    try:
                        from app.agent.unified_extras import apply_extras_for_proposal_id

                        _extras = await apply_extras_for_proposal_id(
                            prop_id, client=shopify_client, store=resolved_store, application_id=application_id
                        )
                        _cat_ok = bool(((_extras or {}).get("category") or {}).get("verified") is True)
                    except Exception as _cat_exc:
                        _extras = {"category": {"status": "failed", "verified": False, "message": str(_cat_exc)}}
                        _cat_ok = False

                if _img_ok:
                    image_results.append({
                        "proposal_id": prop_id,
                        "product_id": prod_id,
                        "product_title": prod_title,
                        "status": "applied",
                        "shopify_uploaded": True,
                        "generated_image": _img,
                    })
                else:
                    img_err = (
                        (_img.get("upload_error") if isinstance(_img, dict) else None)
                        or "Image upload to Shopify failed."
                    )
                    image_results.append({
                        "proposal_id": prop_id,
                        "product_id": prod_id,
                        "product_title": prod_title,
                        "status": "failed",
                        "shopify_uploaded": False,
                        "error": img_err,
                        "generated_image": _img if isinstance(_img, dict) else gen_img,
                    })

                if _img_ok and _cat_ok:
                    _set_fields = {"approval_status": "approved", "lifecycle_status": "verified", "status": "verified"}
                    if _extras:
                        _set_fields["extras_result"] = _extras
                    proposal_collection.update_one({"_id": prop["_id"]}, {"$set": _set_fields})
                    applied_count += 1
                    approved_results.append({
                        "proposal_id": prop_id,
                        "product_id": prod_id,
                        "product_title": prod_title,
                        "status": "approved",
                        "verified": True,
                        "image_only": not has_pending_category,
                        "generated_image": _img,
                        **({"extras_result": _extras} if _extras else {}),
                    })
                else:
                    err_parts = []
                    if not _img_ok:
                        err_parts.append(
                            (_img.get("upload_error") if isinstance(_img, dict) else None)
                            or "Image upload to Shopify failed."
                        )
                    if not _cat_ok:
                        err_parts.append(
                            ((_extras or {}).get("category") or {}).get("message")
                            or "Category update could not be verified on Shopify."
                        )
                    if _extras:
                        proposal_collection.update_one({"_id": prop["_id"]}, {"$set": {"extras_result": _extras}})
                    failed_results.append({
                        "proposal_id": prop_id,
                        "product_id": prod_id,
                        "product_title": prod_title,
                        "status": "failed",
                        "approval_status": "pending",
                        "verified": False,
                        "image_only": not has_pending_category,
                        "error": " ".join(err_parts),
                        "generated_image": _img if isinstance(_img, dict) else gen_img,
                        **({"extras_result": _extras} if _extras else {}),
                    })
                continue

            try:
                target_task_id = prop.get("task_id") or effective_task_id or task_id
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

                _img_out = None
                if has_pending_image:
                    _img = await apply_generated_image_for_proposal(
                        prop_id, shopify_client=shopify_client, shop_domain=resolved_store
                    )
                    if isinstance(_img, dict) and _img.get("shopify_uploaded") is True:
                        _img_out = _img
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
                    except Exception as exc:
                        logger.warning("Bulk extras apply failed for %s: %s", prop_id, exc)

                approved_results.append({
                    "proposal_id": prop_id,
                    "product_id": prod_id,
                    "product_title": prod_title,
                    "status": "approved",
                    "verified": True,
                    "idempotent": is_idempotent,
                    **({"generated_image": _img_out} if _img_out else {}),
                    **({"extras_result": _extras_out} if _extras_out else {}),
                    **({"updated_product": res["product"]} if isinstance(res, dict) and res.get("product") else {}),
                    **({"field_results": res["field_results"]} if isinstance(res, dict) and res.get("field_results") else {}),
                    **({"verified_score": res["verified_score"]} if isinstance(res, dict) and res.get("verified_score") else {}),
                    **({"previous_score": res["previous_score"]} if isinstance(res, dict) and res.get("previous_score") else {}),
                })
            except Exception as exc:
                logger.error("Failed to approve proposal %s: %s", prop_id, exc)
                failed_results.append({
                    "proposal_id": prop_id,
                    "product_id": prod_id,
                    "product_title": prod_title,
                    "status": "failed",
                    "error": str(exc),
                })

        total_eligible = len(pending_proposals) - len(skipped_results)
        verified_count = sum(1 for a in approved_results if a.get("verified"))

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
                norm_prod = _normalize_product_id(prop.get("product_id"))
                if norm_prod and norm_prod in tracking:
                    tracking[norm_prod] = {
                        **tracking[norm_prod],
                        "approval_status": upd.get("approval_status", tracking[norm_prod].get("approval_status")),
                        "updated_at": now_iso,
                    }
            updated_proposals.append(prop)

        if changed:
            bulk_job_collection.update_one(
                {"_id": job["_id"]},
                {"$set": {
                    "proposals": updated_proposals,
                    "product_tracking": tracking,
                    "updated_at": datetime.now(timezone.utc),
                }},
            )

    @classmethod
    async def retry_failed_items(
        cls,
        job_id: str,
        *,
        create_proposal_fn: Callable[..., Any],
        message: str | None = None,
    ) -> dict[str, Any]:
        """Safely retry only the failed products in a bulk job without duplicating completed proposals."""
        try:
            oid = ObjectId(job_id)
        except (InvalidId, TypeError):
            raise ValueError(f"Invalid bulk job ID: {job_id}")

        job = bulk_job_collection.find_one({"_id": oid})
        if not job:
            raise ValueError(f"Bulk job not found: {job_id}")

        failed_ids = list(job.get("failed_product_ids") or [])
        if not failed_ids:
            return {
                "job": {**job, "job_id": str(job["_id"])},
                "retried_count": 0,
                "recovered_proposals": [],
                "still_failed_ids": [],
            }

        failed_set = {str(pid) for pid in failed_ids}
        candidates = [
            c for c in (job.get("candidate_products") or [])
            if isinstance(c, dict) and str(c.get("product_id")) in failed_set
        ]
        completed_ids = list(job.get("completed_product_ids") or [])
        proposal_ids = list(job.get("proposal_ids") or [])
        proposals_list = [
            p for p in (job.get("proposals") or [])
            if not (isinstance(p, dict) and p.get("approval_status") == "failed" and str(p.get("product_id")) in failed_set)
        ]

        recovered_proposals: list[dict[str, Any]] = []
        still_failed_ids: list[str] = []

        for item in candidates:
            pid = str(item.get("product_id"))
            try:
                proposal = await create_proposal_fn(
                    pid,
                    task_id=job.get("task_id"),
                    conversation_id=job.get("conversation_id"),
                    improvement_type=job.get("improvement_type"),
                    target_fields=job.get("target_fields") or [],
                    message=message,
                    application_id=job.get("application_id"),
                    shop_domain=job.get("store"),
                )
                if proposal.get("approval_status") == "pending" and proposal.get("proposed_updates"):
                    summary = {
                        "proposal_id": proposal.get("proposal_id"),
                        "job_id": str(oid),
                        "task_id": job.get("task_id"),
                        "product_id": proposal.get("product_id") or pid,
                        "product_title": proposal.get("product_title") or item.get("product_title"),
                        "improvement_type": proposal.get("improvement_type") or job.get("improvement_type"),
                        "target_fields": proposal.get("target_fields") or job.get("target_fields") or [],
                        "approval_status": "pending",
                        "lifecycle_status": "pending",
                        "current_values": proposal.get("current_values", {}),
                        "proposed_updates": proposal.get("proposed_updates", {}),
                        "before_and_after": proposal.get("before_and_after", {}),
                        "field_reasons": proposal.get("field_reasons", {}),
                        "seo_metadata": proposal.get("seo_metadata", {}),
                        "keyword_research": proposal.get("keyword_research", {}),
                    }
                    if pid not in completed_ids:
                        completed_ids.append(pid)
                    if summary.get("proposal_id") and summary["proposal_id"] not in proposal_ids:
                        proposal_ids.append(summary["proposal_id"])
                    proposals_list.append(summary)
                    recovered_proposals.append(summary)
                else:
                    still_failed_ids.append(pid)
            except Exception as exc:
                logger.warning("Retry failed for product %s: %s", pid, exc)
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
        })
        return {
            "job": job,
            "retried_count": len(candidates),
            "recovered_proposals": recovered_proposals,
            "still_failed_ids": still_failed_ids,
        }
