"""Upload a proposal's generated product image to Shopify after the text approval (additive helper)."""
from __future__ import annotations

import logging
from typing import Any

from bson import ObjectId

logger = logging.getLogger(__name__)


def _say(message: str) -> None:
    print(f"[image-upload] {message}", flush=True)


def _product_id_candidates(*raw_values: Any) -> list[str]:
    """The image service compares product ids as stored; try the raw, gid and numeric forms."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in raw_values:
        s = str(raw or "").strip()
        if not s:
            continue
        tail = s.rstrip("/").split("/")[-1]
        for candidate in (s, f"gid://shopify/Product/{tail}", tail):
            if candidate and candidate not in seen:
                seen.add(candidate)
                out.append(candidate)
    return out


def _stored_image_product_id(image_id: Any) -> str:
    """The product id exactly as saved on the image file (what the upload lock compares against)."""
    try:
        from app.services.merchant_image_generator import mongodb_storage as _ms

        file_doc = _ms._files_collection().find_one({"_id": ObjectId(str(image_id))})
        return str(((file_doc or {}).get("metadata") or {}).get("product_id") or "").strip()
    except Exception as exc:
        _say(f"could not read stored product id: {exc}")
        return ""


def _load_proposal(proposal_collection: Any, proposal_id: str):
    doc = None
    try:
        doc = proposal_collection.find_one({"_id": ObjectId(str(proposal_id))})
    except Exception:
        doc = None
    if doc is None:
        doc = proposal_collection.find_one({"proposal_id": str(proposal_id)})
    return doc


def _find_generated_image(doc: dict, proposal_id: str):
    gen = doc.get("generated_image")
    if isinstance(gen, dict) and gen.get("image_id"):
        return gen
    try:
        from app.db.mongodb import database

        ids = list({str(proposal_id), str(doc.get("_id"))})
        tasks = []
        if doc.get("task_id"):
            tasks.append(database["agent_tasks"].find_one({"task_id": doc.get("task_id")}))
        tasks.append(
            database["agent_tasks"].find_one(
                {"result.proposals.proposal_id": {"$in": ids}}, sort=[("_id", -1)]
            )
        )
        for task in tasks:
            for p in ((task or {}).get("result") or {}).get("proposals") or []:
                if isinstance(p, dict) and str(p.get("proposal_id")) in ids:
                    g = p.get("generated_image")
                    if isinstance(g, dict) and g.get("image_id"):
                        return g
    except Exception as exc:
        _say(f"task lookup failed: {exc}")
    return None


async def apply_generated_image_for_proposal(
    proposal_id: str,
    *,
    shopify_client: Any,
    shop_domain: str | None = None,
) -> dict | None:
    """Return the updated generated_image dict, or None when there is nothing to upload.

    Safe to call on every approve path: skips images already uploaded and never raises.
    """
    doc = None
    gen: dict = {}
    proposal_collection = None
    try:
        from app.db.mongodb import proposal_collection as _pc

        proposal_collection = _pc
        doc = _load_proposal(proposal_collection, proposal_id)
        if not doc:
            _say(f"skip {proposal_id}: proposal not found in Mongo")
            return None
        gen = _find_generated_image(doc, proposal_id)
        if not gen:
            _say(f"skip {proposal_id}: no generated image found on the proposal or its task")
            return None
        if gen.get("shopify_uploaded"):
            _say(f"skip {proposal_id}: image already uploaded")
            return None
        status = str(doc.get("approval_status") or "").lower()
        if status in {"rejected", "declined"}:
            _say(f"skip {proposal_id}: proposal status is {status}")
            return None
        store = shop_domain or doc.get("store")
        if not store:
            _say(f"skip {proposal_id}: no store domain")
            return None
        if shopify_client is None:
            _say(f"skip {proposal_id}: no Shopify client")
            return None

        from app.services.merchant_image_generator.service import approve_and_apply_product_image

        stored_pid = _stored_image_product_id(gen["image_id"])
        wanted_tails = {str(v).rstrip("/").split("/")[-1] for v in (gen.get("product_id"), doc.get("product_id")) if v}
        if stored_pid and wanted_tails and stored_pid.rstrip("/").split("/")[-1] not in wanted_tails:
            _say(f"image {gen.get('image_id')} was generated for product {stored_pid}, not for this proposal's product {sorted(wanted_tails)}")
            raise ValueError("This image was generated for a different product than this proposal.")
        _say(f"image is stored for product id: {stored_pid!r}")
        candidates = _product_id_candidates(stored_pid, gen.get("product_id"), doc.get("product_id"))
        _say(f"uploading image {gen.get('image_id')} for proposal {proposal_id} to {store}; product id forms to try: {candidates}")

        res = None
        last_error: Exception | None = None
        for pid in candidates:
            try:
                res = await approve_and_apply_product_image(
                    image_id=gen["image_id"],
                    product_id=pid,
                    store_id=store,
                    shopify_client=shopify_client,
                    alt_text_override=gen.get("alt_text"),  # option-b
                )
                _say(f"product id form accepted: {pid}")
                break
            except ValueError as exc:
                if "does not belong" in str(exc).lower():
                    last_error = exc
                    _say(f"product id form rejected: {pid}")
                    continue
                raise
        if res is None:
            raise last_error or ValueError("No product id could be matched to this image.")

        updated = {
            **gen,
            "status": res.get("status", "approved_applied"),
            "shopify_uploaded": bool(res.get("shopify_uploaded", True)),
            "shopify_image_url": res.get("shopify_image_url"),
            "alt_text": res.get("alt_text") or gen.get("alt_text"),
        }
        proposal_collection.update_one(
            {"_id": doc["_id"]},
            {"$set": {"generated_image": updated}, "$unset": {"generated_image_error": ""}},
        )
        _say(f"uploaded OK: {updated.get('shopify_image_url')}")
        return updated
    except Exception as exc:  # never break the text approval because of the image
        logger.exception("Generated image upload failed for proposal %s", proposal_id)
        message = str(exc) or "Could not upload the image to Shopify."
        _say(f"FAILED for {proposal_id}: {message}")
        try:
            if proposal_collection is not None and doc:
                proposal_collection.update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"generated_image_error": message}},
                )
        except Exception:
            pass
        return {**(gen if isinstance(gen, dict) else {}), "status": "failed", "shopify_uploaded": False, "upload_error": message}