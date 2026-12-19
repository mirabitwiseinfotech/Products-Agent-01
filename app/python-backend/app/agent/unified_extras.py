"""Unified Fix All / Improve All extras.

Adds the two things the combined proposal did not cover (Shopify category and image
alt text) to the same proposal, and applies them together with the rest after the
merchant's single approval. It reuses the existing category and alt text services;
nothing here writes to Shopify except the existing, verified apply functions, and
only after approval.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

logger = logging.getLogger("uvicorn.error")

_COMBINED_BULK_RE = re.compile(r"\b(all\s+incomplete|bulk|every\s+product|all\s+products)\b", re.IGNORECASE)

_PRODUCT_QUERY = """
query UnifiedExtrasProduct($id: ID!) {
  product(id: $id) {
    id title descriptionHtml productType vendor tags
    category { id name fullName }
    media(first: 50) {
      nodes {
        id alt mediaContentType status
        ... on MediaImage { image { url altText } }
      }
    }
  }
}
"""


def _gid(product_id: Any) -> str:
    value = str(product_id or "").strip()
    return value if value.startswith("gid://") else f"gid://shopify/Product/{value}"


def should_attach(improvement_type: str | None, message: str | None = None) -> bool:
    """Combined / Fix All requests."""
    return (improvement_type or "").lower() in {"combined", "all", "improve_all", "improve_all_issues"}


def _keyword_alt(title: Any, keyword_research: dict, index: int, *, vendor: str = "", product_type: str = "", facts_corpus: str = "") -> str | None:
    """Clean, plain-text descriptive alt text validated by _build_clean_alt_text."""
    from app.agent_guides.seo.generator import _build_clean_alt_text

    clean_title = re.sub(r"\s+", " ", str(title or "")).strip()
    if not clean_title:
        return None
    suffix = f" (view {index})" if index and index > 1 else ""
    raw = _build_clean_alt_text(
        "",
        product_title=clean_title,
        vendor=vendor,
        product_type=product_type,
        facts_corpus=facts_corpus,
    )
    if not raw:
        return None
    return f"{raw}{suffix}"[:125].strip()


async def attach_unified_extras(
    proposal: dict[str, Any],
    *,
    client: Any,
    store: str,
    application_id: str | None,
    proposal_collection: Any,
    message: str | None = None,
) -> dict[str, Any]:
    """Attach category and alt text proposals to a pending combined proposal. Never raises."""
    notes: list[str] = []
    category_proposal = None
    alt_proposals: list[dict[str, Any]] = []
    try:
        if not isinstance(proposal, dict) or proposal.get("approval_status") not in {"pending", "needs_information", "already_good"}:
            return proposal
        product_id = proposal.get("product_id")
        if not product_id or client is None:
            return proposal

        data = await client.graphql(_PRODUCT_QUERY, {"id": _gid(product_id)})
        product = (data or {}).get("product")
        if not product or product.get("id") != _gid(product_id):
            return proposal

        keyword_research = proposal.get("keyword_research") if isinstance(proposal.get("keyword_research"), dict) else {}

        # Category
        try:
            from app.metafield_enrichment.category import is_uncategorized, suggest_category
            from app.metafield_enrichment.proposals import create_category_proposal, serialize

            if is_uncategorized(product.get("category")):
                suggestion = await asyncio.wait_for(
                    suggest_category(client, product, product.get("category")), timeout=45
                )
                if isinstance(suggestion, dict) and suggestion.get("status") == "suggested":
                    doc = None  # unified-patch2
                    try:
                        from app.metafield_enrichment.proposals import list_category_proposals as _list_cat
                        _num = str(product.get('id') or '').split('/')[-1]
                        doc = next((d for d in _list_cat(store=store, application_id=application_id, status='pending', limit=200) if str(d.get('product_id') or '').split('/')[-1] == _num), None)
                    except Exception:
                        doc = None
                    if doc is None:
                        doc = create_category_proposal(
                        store=store,
                        application_id=application_id,
                        product_id=product["id"],
                        product_title=product.get("title"),
                        current_category=product.get("category"),
                        suggestion=suggestion,
                    )
                    category_proposal = serialize(doc)
                else:
                    notes.append("No suitable Shopify category found")
        except Exception:
            logger.exception("Unified Fix All: category proposal failed")
            notes.append("The category proposal could not be prepared.")

        # Alt text for existing images that have none (single-product and combined bulk)
        if proposal.get("approval_status") in {"pending", "needs_information", "already_good"}:
            try:
                from app.metafield_enrichment import alt_text as base

                missing = base._missing_images((product.get("media") or {}).get("nodes"))
                if missing:
                    _facts_corpus = " ".join(
                        p for p in (
                            str(product.get("title") or ""),
                            str(product.get("vendor") or ""),
                            str(product.get("productType") or ""),
                            " ".join(str(t) for t in (product.get("tags") or []) if t),
                            re.sub(r"<[^>]*>", " ", str(product.get("descriptionHtml") or "")),
                        ) if p
                    )
                    images = []
                    for item in missing:
                        proposed = _keyword_alt(
                            product.get("title"),
                            keyword_research,
                            item.get("position") or 1,
                            vendor=str(product.get("vendor") or ""),
                            product_type=str(product.get("productType") or ""),
                            facts_corpus=_facts_corpus,
                        ) or base.build_alt_text(
                            product.get("title"), product.get("productType"), product.get("vendor"), item.get("position") or 1
                        )
                        images.append({
                            "media_id": item["media_id"],
                            "image_url": item["image_url"],
                            "current_alt": "",
                            "proposed_alt": proposed,
                        })
                    doc = base.create_alt_text_proposal(
                        store=store,
                        application_id=application_id,
                        product_id=product["id"],
                        product_title=product.get("title"),
                        images=images,
                    )
                    alt_proposals = [base.serialize(doc)]
            except Exception:
                logger.exception("Unified Fix All: alt text proposal failed")
                notes.append("The image alt text proposal could not be prepared.")

        extras = {
            "category_proposal": category_proposal,
            "alt_text_proposals": alt_proposals,
            "extras_notes": notes,
        }
        proposal.update(extras)
        try:
            from bson import ObjectId

            pid_str = proposal.get("proposal_id")
            if not pid_str and (category_proposal or alt_proposals):
                dup_q: dict[str, Any] = {
                    "store": store,
                    "product_id": product["id"],
                    "approval_status": "pending",
                }
                if proposal.get("task_id"):
                    dup_q["task_id"] = proposal["task_id"]
                existing_doc = proposal_collection.find_one(dup_q)
                if existing_doc:
                    pid_str = str(existing_doc["_id"])
                else:
                    new_doc = {
                        "store": store,
                        "application_id": application_id,
                        "product_id": product["id"],
                        "product_title": product.get("title") or proposal.get("product_title"),
                        "improvement_type": proposal.get("improvement_type") or "combined",
                        "target_fields": proposal.get("target_fields") or [],
                        "approval_status": "pending",
                        "lifecycle_status": "pending",
                        "status": "pending",
                        "proposed_updates": proposal.get("proposed_updates") or {},
                        "current_values": proposal.get("current_values") or {},
                        **({"task_id": proposal["task_id"]} if proposal.get("task_id") else {}),
                        **({"conversation_id": proposal["conversation_id"]} if proposal.get("conversation_id") else {}),
                        **extras,
                    }
                    ins = proposal_collection.insert_one(new_doc)
                    pid_str = str(ins.inserted_id)
                proposal["proposal_id"] = pid_str
                proposal["approval_status"] = "pending"
                proposal["lifecycle_status"] = "pending"
                proposal["status"] = "pending"
                proposal["is_already_good"] = False
            elif not pid_str and not category_proposal and not alt_proposals and notes and proposal.get("approval_status") == "already_good":
                proposal["approval_status"] = "needs_information"
                proposal["lifecycle_status"] = "needs_information"
                proposal["status"] = "needs_information"
                proposal["is_already_good"] = False
                proposal["missing_information"] = list(dict.fromkeys([*(proposal.get("missing_information") or []), *notes]))
            if pid_str:
                proposal_collection.update_one(
                    {"_id": ObjectId(pid_str)},
                    {"$set": extras},
                )
        except Exception:
            logger.exception("Unified Fix All: could not persist extras on the proposal")
    except Exception:
        logger.exception("Unified Fix All: extras failed")
    return proposal


async def apply_unified_extras(
    extras_source: dict[str, Any],
    *,
    client: Any,
    store: str,
    application_id: str | None,
) -> dict[str, Any]:
    """Apply (and read back) the linked category and alt text proposals after the main approval."""
    out: dict[str, Any] = {"category": None, "alt_text": []}
    category = (extras_source or {}).get("category_proposal")
    if isinstance(category, dict) and category.get("proposal_id"):
        try:
            from app.metafield_enrichment.proposals import apply_category_proposal

            res = await apply_category_proposal(
                client, store=store, application_id=application_id, proposal_id=category["proposal_id"]
            )
            out["category"] = {"proposal_id": category["proposal_id"], "status": res.get("status"), "verified": bool(res.get("verified")), "message": res.get("message")}
        except Exception as exc:
            logger.exception("Unified Fix All: category apply failed")
            out["category"] = {"proposal_id": category["proposal_id"], "status": "failed", "verified": False, "message": str(exc)}
    for alt in (extras_source or {}).get("alt_text_proposals") or []:
        if not isinstance(alt, dict) or not alt.get("proposal_id"):
            continue
        try:
            from app.metafield_enrichment import alt_text as base

            res = await base.apply_alt_text_proposal(
                client, store=store, application_id=application_id, proposal_id=alt["proposal_id"]
            )
            out["alt_text"].append({"proposal_id": alt["proposal_id"], "status": res.get("status"), "verified": bool(res.get("verified")), "message": res.get("message")})
        except Exception as exc:
            logger.exception("Unified Fix All: alt text apply failed")
            out["alt_text"].append({"proposal_id": alt["proposal_id"], "status": "failed", "verified": False, "message": str(exc)})
    return out


def summarize_extras(results: dict[str, Any]) -> str:
    lines = []
    cat = results.get("category")
    if cat:
        lines.append("Category: " + ("applied and verified on Shopify." if cat.get("verified") else f"not confirmed ({cat.get('message') or cat.get('status')})."))
    for alt in results.get("alt_text") or []:
        lines.append("Image alt text: " + ("applied and verified on Shopify." if alt.get("verified") else f"not confirmed ({alt.get('message') or alt.get('status')})."))
    return "\n".join(lines)


async def apply_extras_for_proposal_id(
    proposal_id: str,
    *,
    client: Any,
    store: str,
    application_id: str | None,
) -> dict[str, Any] | None:
    """Load the saved combined proposal and apply its linked extras. None when it has none."""
    try:
        from bson import ObjectId
        from app.db.mongodb import proposal_collection

        doc = proposal_collection.find_one({"_id": ObjectId(proposal_id), "store": store})
        if doc and application_id and doc.get("application_id") not in (application_id, None):
            return None
    except Exception:
        return None
    if not isinstance(doc, dict) or not (doc.get("category_proposal") or doc.get("alt_text_proposals")):
        return None
    if client is None or not store:
        return None
    return await apply_unified_extras(doc, client=client, store=store, application_id=application_id)
