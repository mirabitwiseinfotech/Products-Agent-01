"""Companion category and alt text proposals for the combined Fix All proposal.

They are created next to the main proposal and linked on it. After the main
proposal is approved they are applied with the existing apply and verify code.
Nothing in here raises into the caller or changes the main proposal.
"""
from __future__ import annotations

import logging
from typing import Any

from bson import ObjectId

from app.db.mongodb import proposal_collection

logger = logging.getLogger(__name__)

# Only the combined "fix everything" request gets companions, not single-field requests.
_COMBINED_TYPES = {None, "", "general"}


def _slim_category(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "proposal_id": str(doc["_id"]),
        "status": doc.get("status"),
        "current": (doc.get("current") or {}).get("fullName"),
        "proposed": (doc.get("proposed") or {}).get("fullName"),
        "confidence": doc.get("confidence"),
        "reason": doc.get("reason"),
    }


def _slim_alt_text(doc: dict[str, Any]) -> dict[str, Any]:
    images = doc.get("images") or []
    return {
        "proposal_id": str(doc["_id"]),
        "status": doc.get("status"),
        "image_count": len(images),
        "images": [
            {"current_alt": i.get("current_alt") or "", "proposed_alt": i.get("proposed_alt") or ""}
            for i in images[:10]
        ],
    }


async def prepare_companions(
    proposal: dict[str, Any],
    *,
    product_id,
    client,
    store,
    application_id,
    improvement_type=None,
    target_fields=None,
) -> dict[str, Any]:
    if target_fields or improvement_type not in _COMBINED_TYPES:
        return {}
    pid = str(proposal.get("proposal_id") or "")
    if client is None or not pid or not proposal.get("proposed_updates"):
        return {}
    gid = str(proposal.get("product_id") or product_id or "")
    if not gid:
        return {}

    out: dict[str, Any] = {}
    links: dict[str, Any] = {"store": store, "application_id": application_id}

    try:
        from app.metafield_enrichment.category import is_uncategorized, suggest_category
        from app.metafield_enrichment.proposals import create_category_proposal

        product = await client.get_product_by_id(gid)
        if isinstance(product, dict) and "category" in product and is_uncategorized(product.get("category")):
            suggestion = await suggest_category(client, product, product.get("category"))
            if isinstance(suggestion, dict) and suggestion.get("status") == "suggested":
                doc = create_category_proposal(
                    store=store,
                    application_id=application_id,
                    product_id=product["id"],
                    product_title=product.get("title"),
                    current_category=product.get("category"),
                    suggestion=suggestion,
                )
                out["category"] = links["category"] = _slim_category(doc)
    except Exception:
        logger.exception("Companion category proposal failed for %s", gid)

    try:
        from app.metafield_enrichment import alt_text, alt_text_single

        res = await alt_text_single.prepare_alt_text_for_product(
            client, store=store, application_id=application_id, product_id=gid
        )
        if isinstance(res, dict) and res.get("proposals"):
            query = {"store": store, "product_id": alt_text_single._to_gid(gid), "status": alt_text.PENDING}
            if application_id:
                query["application_id"] = application_id
            doc = alt_text.alt_text_collection.find_one(query, sort=[("created_at", -1)])
            if doc:
                out["alt_text"] = links["alt_text"] = _slim_alt_text(doc)
    except Exception:
        logger.exception("Companion alt text proposal failed for %s", gid)

    if out:
        try:
            proposal_collection.update_one(
                {"_id": ObjectId(pid)}, {"$set": {"companion_proposals": links}}
            )
        except Exception:
            logger.exception("Could not link companion proposals to %s", pid)
            return {}
    return out


async def apply_companions(proposal_id, *, client, store, application_id) -> dict[str, Any]:
    if client is None:
        return {}
    try:
        doc = proposal_collection.find_one({"_id": ObjectId(str(proposal_id))})
    except Exception:
        return {}
    links = (doc or {}).get("companion_proposals") or {}
    if not links:
        return {}
    st = links.get("store") or store
    app_id = links.get("application_id")

    out: dict[str, Any] = {}
    cat = links.get("category") or {}
    if cat.get("proposal_id"):
        try:
            from app.metafield_enrichment.proposals import apply_category_proposal

            out["category_result"] = await apply_category_proposal(
                client, store=st, application_id=app_id, proposal_id=cat["proposal_id"]
            )
        except Exception as exc:
            out["category_result"] = {"status": "failed", "verified": False, "message": str(exc)}

    alt = links.get("alt_text") or {}
    if alt.get("proposal_id"):
        try:
            from app.metafield_enrichment import alt_text

            out["alt_text_result"] = await alt_text.apply_alt_text_proposal(
                client, store=st, application_id=app_id, proposal_id=alt["proposal_id"]
            )
        except Exception as exc:
            out["alt_text_result"] = {"status": "failed", "verified": False, "message": str(exc)}

    if out:
        try:
            proposal_collection.update_one({"_id": doc["_id"]}, {"$set": {"companion_results": out}})
        except Exception:
            pass
    return out
