"""Attach a real FLUX image (MongoDB GridFS, pending merchant approval) to an image proposal. Add-only.

Runs only when the merchant's message is an image-GENERATE request (not a prompt-only request).
Nothing is uploaded to Shopify here: the card's Approve & Apply button does that.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId

logger = logging.getLogger(__name__)

# Keep one bulk request under the ~95s proxy limit: stop starting new images late in a batch.
import time
_BATCH_CLOCK: dict = {}
_BATCH_BUDGET_SECONDS = 50.0


def _tail(value: Any) -> str:
    return str(value or "").rstrip("/").split("/")[-1]


def _job_already_generating(summary: dict, proposal_collection: Any) -> bool:
    """True when this bulk job/task already produced generated images (so "Next batch" keeps generating)."""
    if proposal_collection is None:
        return False
    ors = []
    if summary.get("job_id"):
        ors.append({"job_id": str(summary["job_id"])})
    if summary.get("task_id"):
        ors.append({"task_id": summary["task_id"]})
    if not ors:
        return False
    try:
        return proposal_collection.find_one(
            {"generated_image.image_id": {"$exists": True}, "$or": ors}, {"_id": 1}
        ) is not None
    except Exception:
        return False

async def attach_generated_image(
    summary: dict,
    proposal_doc: dict | None,
    proposal_collection: Any,
    store: str,
    message: str | None,
    force_generate: bool = False,
):
    if not force_generate:
        from app.agent.workflows.image_intent_router import classify_image_intent

        intent = classify_image_intent(message)
        if intent in ("prompt_only", "analyze", "pasted_prompt"):
            return None
        if intent != "generate" and not _job_already_generating(summary, proposal_collection):
            return None

    # never generate twice for the same proposal
    existing = (proposal_doc or {}).get("generated_image")
    if isinstance(existing, dict) and existing.get("image_id"):
        summary["generated_image"] = existing
        return existing

    prompt = str(summary.get("generation_prompt") or summary.get("prompt") or "").strip()
    product_id = _tail(summary.get("product_id"))
    if not prompt or not product_id or not store:
        return None
    if len(prompt) > 2000:
        prompt = prompt[:2000].rsplit(" ", 1)[0]

    _key = (str(summary.get("job_id")), str(summary.get("batch_number")))
    _now = time.monotonic()
    _started = _BATCH_CLOCK.setdefault(_key, _now)
    if len(_BATCH_CLOCK) > 50:
        for _old in sorted(_BATCH_CLOCK, key=_BATCH_CLOCK.get)[:25]:
            _BATCH_CLOCK.pop(_old, None)
    if _now - _started > _BATCH_BUDGET_SECONDS:
        logger.warning("Image batch time budget reached; left %s as a prompt card (use Generate Image).", summary.get("product_id"))
        return None
    from app.services.merchant_image_generator.service import generate_and_store_product_image, build_alt_text_from_summary  # option-b
    from app.services.image_prompt_builder import build_safe_object_prompt

    _cat = ""
    if isinstance(summary.get("category_proposal"), dict):
        _cat = str((summary["category_proposal"].get("proposed") or {}).get("fullName") or "")
    _ptype = str((summary.get("current_values") or {}).get("productType") or "")
    safe_fallback = build_safe_object_prompt(
        summary.get("product_title") or "Product",
        product_type=_ptype,
        category=_cat,
    )
    result = await generate_and_store_product_image(
        prompt=prompt,
        store_id=store,
        product_id=product_id,
        fallback_prompt=safe_fallback,
    )
    image_id = result["file_id"]
    gen = {
        "image_id": image_id,
        "image_url": f"/api/v1/merchant-images/{image_id}",
        "product_id": product_id,
        "product_title": summary.get("product_title") or "Product",
        "status": "generated_pending_merchant_approval",
        "storage": "mongodb_gridfs",
        "shopify_uploaded": False,
        "alt_text": summary.get("alt_text") or build_alt_text_from_summary(summary),
    }
    summary["generated_image"] = gen

    try:
        proposal_id = summary.get("proposal_id")
        if proposal_id and proposal_collection is not None:
            proposal_collection.update_one(
                {"_id": ObjectId(str(proposal_id))},
                {"$set": {"generated_image": gen, "updated_at": datetime.now(timezone.utc)}},
            )
    except Exception as exc:
        logger.warning("Could not persist generated_image on proposal %s: %s", summary.get("proposal_id"), exc)
    return gen