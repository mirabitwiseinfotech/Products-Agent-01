"""
Proposal builder module.

Responsibilities:
- Creation and preparation of product update proposals.
- External evidence-backed proposal creation (create_description_proposal).
- Shopify metadata-only proposal creation (create_shopify_facts_proposal).
- ProposalPreparationError carrying research and evidence context.
- APPROVABLE_PRODUCT_FIELDS whitelist definition.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

from app.agent.auditor import audit_product
from app.schemas.shopify_connection import normalize_shop_domain

logger = logging.getLogger("uvicorn.error")

_SEO_IMPROVEMENT_TYPES = frozenset({
    "seo",
    "description_and_seo",
    "description_seo",
    "combined",
    "all",
    "improve_all",
    "improve_all_issues",
})


def _is_seo_proposal(
    proposal: dict | None,
    improvement_type: str | None = None,
    target_fields: list[str] | None = None,
) -> bool:
    prop = proposal or {}
    imp = (improvement_type or prop.get("improvement_type") or "").strip().lower()
    if imp in {"image", "category"}:
        return False
    fields = set(target_fields or prop.get("target_fields") or [])
    if fields == {"media"} or fields == {"category"}:
        return False
    if imp in _SEO_IMPROVEMENT_TYPES or "seo" in fields:
        return True
    updates = prop.get("proposed_updates") or {}
    return isinstance(updates.get("seo"), dict)


def _find_pending_seo_proposals(
    proposal_collection: Any,
    product_id: str,
    resolved_store: str,
) -> list[dict[str, Any]]:
    prod_id_str = str(product_id)
    prod_num = prod_id_str.rstrip("/").split("/")[-1]
    prod_gid = f"gid://shopify/Product/{prod_num}"
    id_variants = list({prod_id_str, prod_num, prod_gid})
    query = {
        "store": resolved_store,
        "product_id": {"$in": id_variants},
        "approval_status": "pending",
        "$or": [
            {"improvement_type": {"$in": list(_SEO_IMPROVEMENT_TYPES)}},
            {"proposed_updates.seo": {"$exists": True}},
            {"target_fields": "seo"},
        ],
    }
    cursor = proposal_collection.find(query)
    try:
        return list(cursor.sort("_id", -1))
    except AttributeError:
        docs = list(cursor)
        docs.sort(key=lambda d: str(d.get("_id", "")), reverse=True)
        return docs


def _merge_missing_seo_fields(proposal: dict[str, Any], existing_pending: dict[str, Any]) -> list[str]:
    """Keep any field from existing_pending if the new proposal failed/dropped it."""
    new_updates = dict(proposal.get("proposed_updates") or {})
    old_updates = dict(existing_pending.get("proposed_updates") or {})
    new_seo = dict(new_updates.get("seo") or {})
    old_seo = dict(old_updates.get("seo") or {})
    new_reasons = dict(proposal.get("field_reasons") or {})
    old_reasons = dict(existing_pending.get("field_reasons") or {})
    kept: list[str] = []

    if not str(new_seo.get("title") or "").strip() and str(old_seo.get("title") or "").strip():
        new_seo["title"] = old_seo["title"]
        if "seo_title" not in new_reasons and "seo_title" in old_reasons:
            new_reasons["seo_title"] = old_reasons["seo_title"]
        kept.append("seo.title")

    if not str(new_seo.get("description") or "").strip() and str(old_seo.get("description") or "").strip():
        new_seo["description"] = old_seo["description"]
        if "seo_description" not in new_reasons and "seo_description" in old_reasons:
            new_reasons["seo_description"] = old_reasons["seo_description"]
        kept.append("seo.description")

    if new_seo:
        new_updates["seo"] = new_seo

    if not str(new_updates.get("descriptionHtml") or "").strip() and str(old_updates.get("descriptionHtml") or "").strip():
        new_updates["descriptionHtml"] = old_updates["descriptionHtml"]
        if "descriptionHtml" not in new_reasons and "descriptionHtml" in old_reasons:
            new_reasons["descriptionHtml"] = old_reasons["descriptionHtml"]
        kept.append("descriptionHtml")

    old_tags = old_updates.get("tags")
    new_tags = new_updates.get("tags")
    if (not isinstance(new_tags, list) or len(new_tags) == 0) and isinstance(old_tags, list) and len(old_tags) > 0:
        new_updates["tags"] = list(old_tags)
        if "tags" not in new_reasons and "tags" in old_reasons:
            new_reasons["tags"] = old_reasons["tags"]
        kept.append("tags")

    if kept:
        proposal["proposed_updates"] = new_updates
        proposal["field_reasons"] = new_reasons
        if not proposal.get("seo_metadata") and existing_pending.get("seo_metadata"):
            proposal["seo_metadata"] = dict(existing_pending["seo_metadata"])
        if not proposal.get("keyword_research") and existing_pending.get("keyword_research"):
            proposal["keyword_research"] = dict(existing_pending["keyword_research"])
        logger.info(
            "SEO regeneration kept fields from existing pending proposal %s: %s",
            existing_pending.get("_id"),
            ", ".join(kept),
        )
    return kept


def _score_with_rubric(proposal: dict[str, Any], product: dict[str, Any]) -> int | None:
    try:
        from app.agent_guides.seo.rubric import evaluate_proposal_seo

        meta = proposal.get("seo_metadata") if isinstance(proposal.get("seo_metadata"), dict) else {}
        kr = proposal.get("keyword_research") if isinstance(proposal.get("keyword_research"), dict) else {}
        res = evaluate_proposal_seo(
            product,
            proposal.get("proposed_updates") or {},
            primary_keyword=meta.get("primary_keyword") or kr.get("primary_keyword") or "",
            supporting_keywords=meta.get("supporting_keywords") or kr.get("supporting_keywords") or [],
        )
        return int(res["score"])
    except Exception:
        return None


def _upsert_seo_proposal(
    proposal: dict[str, Any],
    *,
    product: dict[str, Any],
    proposal_collection: Any,
    resolved_store: str,
    application_id: str | None,
    improvement_type: str | None,
    target_fields: list[str] | None,
    task_id: str | None = None,
    conversation_id: str | None = None,
) -> dict[str, Any] | None:
    """Enforce 1 pending SEO proposal per product, no-drop on regen, and no-downgrade."""
    existing_list = _find_pending_seo_proposals(proposal_collection, product["id"], resolved_store)
    if not existing_list:
        return None

    existing_pending = existing_list[0]
    if len(existing_list) > 1:
        older_ids = [d["_id"] for d in existing_list[1:] if d.get("_id") is not None]
        if older_ids:
            proposal_collection.update_many(
                {"_id": {"$in": older_ids}},
                {"$set": {
                    "approval_status": "superseded",
                    "lifecycle_status": "superseded",
                    "status": "superseded",
                }},
            )

    _merge_missing_seo_fields(proposal, existing_pending)
    _attach_seo_score(proposal, product)
    try:
        from app.agent.proposals.score_stages import compute_keyword_counts

        _meta = proposal.get("seo_metadata") if isinstance(proposal.get("seo_metadata"), dict) else {}
        _kr = proposal.get("keyword_research") if isinstance(proposal.get("keyword_research"), dict) else {}
        _kc = compute_keyword_counts(
            product,
            proposal.get("proposed_updates") or {},
            primary_keyword=_meta.get("primary_keyword") or _kr.get("primary_keyword") or "",
            supporting_keywords=_meta.get("supporting_keywords") or _kr.get("supporting_keywords") or [],
        )
        if isinstance(proposal.get("seo_metadata"), dict):
            proposal["seo_metadata"]["keyword_counts"] = _kc
    except Exception:
        pass

    new_score = _score_with_rubric(proposal, product)
    existing_score = _score_with_rubric(existing_pending, product)
    if new_score is not None and existing_score is not None and new_score < existing_score:
        msg = f"Trending version scored {new_score}, current proposal {existing_score} kept."
        kept_doc = {k: v for k, v in existing_pending.items() if k != "_id"}
        _attach_seo_score(kept_doc, product)
        kept_doc["proposal_id"] = str(existing_pending["_id"])
        kept_doc["proposal_version"] = existing_pending.get("proposal_version", 1)
        kept_doc["updated_at"] = existing_pending.get("updated_at")
        kept_doc["approval_status"] = "pending"
        kept_doc["lifecycle_status"] = "pending"
        kept_doc["downgrade_message"] = msg
        kept_doc["message"] = msg
        explanations = list(kept_doc.get("explanations") or [])
        if msg not in explanations:
            explanations.insert(0, msg)
        kept_doc["explanations"] = explanations
        logger.info("SEO no-downgrade kept proposal %s (%s)", kept_doc["proposal_id"], msg)
        return kept_doc

    proposal_id_str = str(existing_pending["_id"])
    next_version = int(existing_pending.get("proposal_version") or 1) + 1
    now_utc = datetime.now(timezone.utc)
    update_fields: dict[str, Any] = {
        "approval_status": "pending",
        "lifecycle_status": "pending",
        "proposal_version": next_version,
        "updated_at": now_utc,
        "downgrade_message": None,
        "current_values": proposal.get("current_values", existing_pending.get("current_values", {})),
        "proposed_updates": proposal.get("proposed_updates", {}),
        "improvement_type": improvement_type or proposal.get("improvement_type") or existing_pending.get("improvement_type") or "seo",
        "target_fields": target_fields or proposal.get("target_fields") or list((proposal.get("proposed_updates") or {}).keys()),
    }
    for meta_key in ("seo_metadata", "keyword_research", "field_reasons", "explanations", "research_status", "research", "missing_information"):
        if proposal.get(meta_key) is not None:
            update_fields[meta_key] = proposal[meta_key]
    if task_id:
        update_fields["task_id"] = task_id
    if conversation_id:
        update_fields["conversation_id"] = conversation_id

    proposal_collection.update_one(
        {"_id": existing_pending["_id"]},
        {"$set": update_fields},
    )
    proposal["proposal_id"] = proposal_id_str
    proposal["proposal_version"] = next_version
    proposal["updated_at"] = now_utc
    proposal["approval_status"] = "pending"
    proposal["lifecycle_status"] = "pending"
    proposal["task_id"] = task_id or existing_pending.get("task_id")
    proposal["conversation_id"] = conversation_id or existing_pending.get("conversation_id")
    return proposal

APPROVABLE_PRODUCT_FIELDS = frozenset({
    "title",
    "descriptionHtml",
    "productType",
    "tags",
    "seo",
    "media",
})


def _attach_seo_score(proposal: dict, product: dict) -> None:
    """Score the exact final SEO state of this proposal with the one fixed rubric."""
    updates = proposal.get("proposed_updates") or {}
    if not isinstance(updates.get("seo"), dict):
        _m = proposal.get("seo_metadata")
        if isinstance(_m, dict) and isinstance(_m.get("seo_score"), dict) and "rubric" not in _m["seo_score"]:
            # drop a stale old-scorer result; only the fixed rubric may supply a score
            proposal["seo_metadata"] = {k: v for k, v in _m.items() if k != "seo_score"}
        return
    meta = proposal.get("seo_metadata") if isinstance(proposal.get("seo_metadata"), dict) else {}
    kr = proposal.get("keyword_research") if isinstance(proposal.get("keyword_research"), dict) else {}
    try:
        from app.agent_guides.seo.rubric import card_shape, evaluate_proposal_seo

        result = evaluate_proposal_seo(
            product,
            updates,
            primary_keyword=meta.get("primary_keyword") or kr.get("primary_keyword") or "",
            supporting_keywords=meta.get("supporting_keywords") or kr.get("supporting_keywords") or [],
        )
        score = card_shape(result, product_id=product.get("id"))
    except Exception as exc:
        score = {"error": "Score unavailable (%s)" % type(exc).__name__}
    proposal["seo_metadata"] = {**meta, "seo_score": score}


class ProposalPreparationError(Exception):
    """Proposal error carrying the research/evidence already collected."""

    def __init__(self, message, *, research=None, evidence=None, product_title=None):
        super().__init__(message)
        self.research = research if isinstance(research, dict) else {}
        self.evidence = evidence if isinstance(evidence, dict) else {}
        self.product_title = product_title


async def create_description_proposal(
    product_id: str,
    *,
    shopify_client,
    proposal_collection,
    settings,
    build_verified_product_facts,
    research_product,
    validate_research_evidence,
    prepare_description_proposal,
    application_id: str | None = None,
    shop_domain: str | None = None,
    improvement_type: str | None = None,
    target_fields: list[str] | None = None,
    message: str | None = None,
    seo_mode: str | None = None,
) -> dict[str, Any]:
    """
    Research the exact Shopify product, validate available evidence,
    then prepare a proposal using only Shopify facts and accepted evidence.
    A research fallback is allowed, but it cannot contribute externally
    verified claims because the evidence validator rejects source-free reports.
    """
    product = await shopify_client.get_product_by_id(product_id)
    product_facts = build_verified_product_facts(product)

    research = {}
    evidence = {}
    try:
        research = await research_product(product_facts)
    except Exception as exc:
        research = {
            "research_status": "failed",
            "error_type": type(exc).__name__,
        }
        evidence = {
            "validation_status": "unavailable",
            "product_identity_match": False,
            "verified_facts": [],
            "uncertain_facts": [],
            "missing_information": [
                "External research was unavailable; use existing Shopify facts or provide more product details."
            ],
            "conflicts": [],
        }
    else:
        if not isinstance(research, dict):
            research = {
                "research_status": "invalid_response",
                "error_type": "InvalidResearchResponse",
            }
        try:
            evidence = await validate_research_evidence(
                product_facts=product_facts,
                research=research,
            )
        except Exception as exc:
            evidence = {
                "validation_status": "unavailable",
                "product_identity_match": False,
                "verified_facts": [],
                "uncertain_facts": [],
                "missing_information": [
                    "Research evidence could not be validated; no external claims will be used."
                ],
                "conflicts": [],
                "validation_error_type": type(exc).__name__,
            }
        if not isinstance(evidence, dict):
            evidence = {
                "validation_status": "unavailable",
                "product_identity_match": False,
                "verified_facts": [],
                "uncertain_facts": [],
                "missing_information": [
                    "Research returned an invalid evidence assessment; no external claims will be used."
                ],
                "conflicts": [],
            }

    has_verified_claims = bool(
        isinstance(evidence, dict)
        and evidence.get("validation_status") == "review_required"
        and evidence.get("product_identity_match") is True
        and evidence.get("verified_facts")
    )

    effective_evidence = evidence
    if not has_verified_claims:
        # Fall back gracefully to verified Shopify facts if external research yielded no verified claims
        effective_evidence = {
            "validation_status": "shopify_data_only",
            "product_identity_match": True,
            "verified_facts": [],
            "uncertain_facts": [],
            "missing_information": [
                *(evidence.get("missing_information") or []),
                "External research was unavailable or produced insufficient sources. Draft prepared using verified Shopify product data only.",
                "Additional product details (e.g. care instructions, dimensions, or materials) can be provided by the merchant to enrich this proposal.",
            ],
            "conflicts": [],
        }

    try:
        try:
            proposal = await prepare_description_proposal(
                product,
                evidence=effective_evidence,
                improvement_type=improvement_type,
                target_fields=target_fields,
                message=message,
                seo_mode=seo_mode,
            )
        except TypeError:
            proposal = await prepare_description_proposal(
                product,
                evidence=effective_evidence,
            )
    except ValueError as exc:
        seo = product.get("seo") or {}
        featured = product.get("featuredImage") or {}
        audit = audit_product(product)
        missing_notes = [
            *(effective_evidence.get("missing_information") or []),
            str(exc),
        ]
        return {
            "product_id": product["id"],
            "product_title": product.get("title"),
            "approval_status": "needs_information",
            "lifecycle_status": "needs_information",
            "status": "needs_information",
            "reason": str(exc),
            "lifecycle_status": "needs_information",
            "improvement_type": improvement_type or "general",
            "target_fields": target_fields or [],
            "current_values": {
                "title": product.get("title") or "",
                "descriptionHtml": product.get("descriptionHtml") or "",
                "productType": product.get("productType") or "",
                "tags": product.get("tags") or [],
                "seo_title": seo.get("title") or "",
                "seo_description": seo.get("description") or "",
                "media": {
                    "url": featured.get("url") or "",
                    "altText": featured.get("altText") or "",
                },
            },
            "proposed_updates": {},
            "before_and_after": {},
            "missing_information": missing_notes,
            "explanations": [
                "No unsupported Shopify facts or unverified marketing claims were generated."
            ],
            "research_status": research.get("research_status", "failed" if research.get("error_type") else "completed"),
            "evidence_status": "shopify_data_only",
            "evidence": effective_evidence,
            "research": research,
            "audit": audit,
            "proposal_id": None,
        }

    proposal["research"] = research
    proposal["evidence"] = effective_evidence
    proposal["research_status"] = research.get(
        "research_status",
        "failed" if research.get("error_type") else "completed",
    )
    proposal["evidence_status"] = effective_evidence.get("validation_status")

    resolved_store = (
        normalize_shop_domain(shop_domain)
        if shop_domain
        else (getattr(shopify_client, "shop_domain", None) or settings.SHOPIFY_STORE_DOMAIN)
    )

    if proposal.get("proposed_updates") and _is_seo_proposal(proposal, improvement_type, target_fields):
        upserted = _upsert_seo_proposal(
            proposal,
            product=product,
            proposal_collection=proposal_collection,
            resolved_store=resolved_store,
            application_id=application_id,
            improvement_type=improvement_type,
            target_fields=target_fields,
        )
        if upserted is not None:
            return upserted

    _has_extra_targets = bool(set(proposal.get("target_fields") or []) & {"category", "alt_text"})
    _has_combined_image_prompt = (
        (improvement_type == "combined" or proposal.get("improvement_type") == "combined")
        and bool(proposal.get("generation_prompt") or proposal.get("prompt"))
    )
    if not proposal.get("proposed_updates") and not (
        (_has_extra_targets and proposal.get("approval_status") == "pending")
        or _has_combined_image_prompt
    ):
        proposal["proposal_id"] = None
        if proposal.get("is_already_good"):
            proposal["approval_status"] = "already_good"
            proposal["lifecycle_status"] = "completed"
            proposal["status"] = "already_good"
        elif proposal.get("validation_failed"):
            proposal["approval_status"] = "validation_failed"
            proposal["lifecycle_status"] = "validation_failed"
            proposal["status"] = "failed"
            if not proposal.get("reason"):
                proposal["reason"] = "; ".join(proposal.get("missing_information") or []) or "SEO validation failed."
        else:
            proposal["approval_status"] = "needs_information"
            proposal["lifecycle_status"] = "needs_information"
            proposal["status"] = "needs_information"
            if not proposal.get("reason"):
                proposal["reason"] = "; ".join(proposal.get("missing_information") or []) or "Missing required product details."
        return proposal

    _attach_seo_score(proposal, product)

    # Check for existing pending proposal with identical proposed updates to prevent duplicates
    existing_pending = proposal_collection.find_one({
        "product_id": product["id"],
        "store": resolved_store,
        "approval_status": "pending",
    })
    if existing_pending and existing_pending.get("proposed_updates") == proposal.get("proposed_updates"):
        proposal["proposal_id"] = str(existing_pending["_id"])
        proposal["approval_status"] = "pending"
        proposal["lifecycle_status"] = "pending"
        return proposal
    saved_proposal = {
        **proposal,
        "store": resolved_store,
        "application_id": application_id,
        "product_id": product["id"],
        "approval_status": proposal.get("approval_status", "pending"),
        "lifecycle_status": proposal.get("lifecycle_status", "pending"),
        "proposal_version": 1,
    }
    result = proposal_collection.insert_one(saved_proposal)
    proposal["proposal_id"] = str(result.inserted_id)
    return proposal


async def create_shopify_facts_proposal(
    product_id: str,
    *,
    shopify_client,
    proposal_collection,
    settings,
    prepare_description_proposal,
    task_id: str | None = None,
    conversation_id: str | None = None,
    application_id: str | None = None,
    shop_domain: str | None = None,
    improvement_type: str | None = None,
    target_fields: list[str] | None = None,
    message: str | None = None,
    product_data: dict | None = None,
    seo_mode: str | None = None,
) -> dict[str, Any]:
    """Prepare safe metadata-only changes without invoking external research."""
    # Reuse freshly retrieved product data within the same request only if it is a complete product record
    product = None
    if (
        isinstance(product_data, dict)
        and product_data.get("id")
        and "descriptionHtml" in product_data
        and "tags" in product_data
        and "seo" in product_data
    ):
        data_id = str(product_data.get("id")).rstrip("/").split("/")[-1]
        req_id = str(product_id).rstrip("/").split("/")[-1]
        if data_id == req_id:
            product = product_data

    if not product:
        product = await shopify_client.get_product_by_id(product_id)
    audit = audit_product(product)
    evidence = {
        "validation_status": "shopify_data_only",
        "product_identity_match": True,
        "verified_facts": [],
        "uncertain_facts": [],
        "missing_information": [],
        "conflicts": [],
    }

    resolved_store = (
        normalize_shop_domain(shop_domain)
        if shop_domain
        else (getattr(shopify_client, "shop_domain", None) or settings.SHOPIFY_STORE_DOMAIN)
    )

    store_profile = None
    active_rules = None
    relevant_memories = None
    if application_id and resolved_store:
        try:
            from app.integrations.merchant_context import resolve_merchant_context
            ctx = resolve_merchant_context(
                application_id=application_id,
                shop_domain=resolved_store,
                query_text=message or product.get("title") or "",
            )
            store_profile = ctx.get("store_profile")
            active_rules = ctx.get("active_rules")
            relevant_memories = ctx.get("relevant_memories")
        except Exception:
            pass

    try:
        proposal = await prepare_description_proposal(
            product,
            evidence=evidence,
            store_profile=store_profile,
            active_rules=active_rules,
            relevant_memories=relevant_memories,
            improvement_type=improvement_type,
            target_fields=target_fields,
            message=message,
            shop_domain=resolved_store,
            seo_mode=seo_mode,
        )
    except TypeError:
        try:
            proposal = await prepare_description_proposal(
                product,
                evidence=evidence,
                store_profile=store_profile,
                active_rules=active_rules,
                relevant_memories=relevant_memories,
                improvement_type=improvement_type,
                target_fields=target_fields,
                message=message,
            )
        except TypeError:
            # Backward compatibility if prepare_description_proposal was monkeypatched with old signature
            proposal = await prepare_description_proposal(
                product,
                evidence=evidence,
            )
    except ValueError as exc:
        seo = product.get("seo") or {}
        featured = product.get("featuredImage") or {}
        return {
            "product_id": product["id"],
            "product_title": product.get("title"),
            "approval_status": "needs_information",
            "lifecycle_status": "needs_information",
            "status": "needs_information",
            "reason": str(exc),
            "improvement_type": improvement_type or "general",
            "target_fields": target_fields or [],
            "current_values": {
                "title": product.get("title") or "",
                "descriptionHtml": product.get("descriptionHtml") or "",
                "productType": product.get("productType") or "",
                "tags": product.get("tags") or [],
                "seo_title": seo.get("title") or "",
                "seo_description": seo.get("description") or "",
                "media": {
                    "url": featured.get("url") or "",
                    "altText": featured.get("altText") or "",
                },
            },
            "proposed_updates": {},
            "missing_information": [str(exc)],
            "explanations": [
                "No external research was performed. No unsupported Shopify facts were generated."
            ],
            "research_status": "not_requested",
            "evidence_status": "shopify_data_only",
            "evidence": evidence,
            "audit": audit,
        }

    kw_research_meta = proposal.get("keyword_research") or {}
    if isinstance(kw_research_meta, dict) and kw_research_meta.get("research_status"):
        proposal["research"] = {
            "research_status": kw_research_meta["research_status"],
            "sources": kw_research_meta.get("providers_used") or [],
        }
        proposal["research_status"] = kw_research_meta["research_status"]
    else:
        proposal["research"] = {"research_status": "not_requested", "sources": []}
        proposal["research_status"] = "not_requested"
    proposal["audit"] = audit
    proposal["evidence_status"] = "shopify_data_only"
    proposal["evidence"] = {**evidence, **proposal.get("evidence", {})}
    proposal["evidence"]["validation_status"] = "shopify_data_only"

    if proposal.get("proposed_updates") and _is_seo_proposal(proposal, improvement_type, target_fields):
        upserted = _upsert_seo_proposal(
            proposal,
            product=product,
            proposal_collection=proposal_collection,
            resolved_store=resolved_store,
            application_id=application_id,
            improvement_type=improvement_type,
            target_fields=target_fields,
            task_id=task_id,
            conversation_id=conversation_id,
        )
        if upserted is not None:
            return upserted

    _has_extra_targets = bool(set(proposal.get("target_fields") or []) & {"category", "alt_text"})
    _has_combined_image_prompt = (
        (improvement_type == "combined" or proposal.get("improvement_type") == "combined")
        and bool(proposal.get("generation_prompt") or proposal.get("prompt"))
    )
    if not proposal.get("proposed_updates") and not (
        (_has_extra_targets and proposal.get("approval_status") == "pending")
        or _has_combined_image_prompt
    ):
        proposal["proposal_id"] = None
        if proposal.get("is_already_good"):
            proposal["approval_status"] = "already_good"
            proposal["lifecycle_status"] = "completed"
            proposal["status"] = "already_good"
        elif proposal.get("validation_failed"):
            proposal["approval_status"] = "validation_failed"
            proposal["lifecycle_status"] = "validation_failed"
            proposal["status"] = "failed"
            if not proposal.get("reason"):
                proposal["reason"] = "; ".join(proposal.get("missing_information") or []) or "SEO validation failed."
        else:
            proposal["approval_status"] = "needs_information"
            proposal["lifecycle_status"] = "needs_information"
            proposal["status"] = "needs_information"
            if not proposal.get("reason"):
                proposal["reason"] = "; ".join(proposal.get("missing_information") or []) or "Missing required product details."
        return proposal

    _attach_seo_score(proposal, product)

    # Prevent duplicate pending proposals for same product, store & improvement type
    prod_id_str = str(product["id"])
    prod_num = prod_id_str.rstrip("/").split("/")[-1]
    prod_gid = f"gid://shopify/Product/{prod_num}"
    effective_imp_type = improvement_type or proposal.get("improvement_type") or "general"

    dup_filter = {
        "product_id": product["id"],
        "store": resolved_store,
        "approval_status": {"$in": ["pending", "stale"]},
    }
    if effective_imp_type and effective_imp_type != "general":
        dup_filter["improvement_type"] = effective_imp_type

    is_force_regen = bool(
        message and re.search(r"\b(regenerate|redo|force|rewrite)\b", message, re.IGNORECASE)
    )
    existing_pending = proposal_collection.find_one(dup_filter)
    if existing_pending is None and len({prod_id_str, prod_num, prod_gid}) > 1:
        existing_pending = proposal_collection.find_one({
            **dup_filter,
            "product_id": {"$in": list({prod_id_str, prod_num, prod_gid})},
        })
    if existing_pending and (
        existing_pending.get("proposed_updates") == proposal.get("proposed_updates")
        or (not is_force_regen and existing_pending.get("approval_status") == "pending")
    ):
        proposal_id_str = str(existing_pending["_id"])
        persisted_updates = (
            proposal.get("proposed_updates")
            if is_force_regen
            else existing_pending.get("proposed_updates", proposal.get("proposed_updates"))
        )
        now_utc = datetime.now(timezone.utc)
        next_version = (
            int(existing_pending.get("proposal_version") or 1) + 1
            if is_force_regen
            else int(existing_pending.get("proposal_version") or 1)
        )
        update_fields = {
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "proposal_version": next_version,
            "updated_at": now_utc if is_force_regen else existing_pending.get("updated_at", now_utc),
            "current_values": proposal.get("current_values", existing_pending.get("current_values", {})),
            "proposed_updates": persisted_updates,
        }
        if is_force_regen:
            for meta_key in ("seo_metadata", "keyword_research", "field_reasons", "explanations", "research_status", "research"):
                if proposal.get(meta_key) is not None:
                    update_fields[meta_key] = proposal[meta_key]
        else:
            # Keep returned payload synchronized with the persisted DB record
            for meta_key in ("seo_metadata", "keyword_research", "field_reasons", "explanations", "research_status", "research"):
                if meta_key in existing_pending:
                    proposal[meta_key] = existing_pending[meta_key]
            proposal["proposed_updates"] = persisted_updates
        if task_id:
            update_fields["task_id"] = task_id
        if conversation_id:
            update_fields["conversation_id"] = conversation_id
        _attach_seo_score(proposal, product)
        if isinstance(proposal.get("seo_metadata"), dict):
            update_fields["seo_metadata"] = proposal["seo_metadata"]
        proposal_collection.update_one(
            {"_id": existing_pending["_id"]},
            {"$set": update_fields},
        )
        proposal["proposal_id"] = proposal_id_str
        proposal["proposal_version"] = next_version
        proposal["updated_at"] = update_fields["updated_at"]
        proposal["approval_status"] = "pending"
        proposal["lifecycle_status"] = "pending"
        proposal["task_id"] = task_id or existing_pending.get("task_id")
        proposal["conversation_id"] = conversation_id or existing_pending.get("conversation_id")
        return proposal

    proposal["store"] = resolved_store
    proposal["application_id"] = application_id
    proposal["product_id"] = product["id"]
    proposal["improvement_type"] = improvement_type or proposal.get("improvement_type") or "general"
    proposal["target_fields"] = target_fields or list(proposal.get("proposed_updates", {}).keys())
    proposal["approval_status"] = "pending"
    proposal["lifecycle_status"] = "pending"
    proposal["proposal_version"] = 1
    proposal.setdefault("updated_at", datetime.now(timezone.utc))
    proposal["task_id"] = task_id
    proposal["conversation_id"] = conversation_id
    result = proposal_collection.insert_one(proposal)
    proposal["proposal_id"] = str(result.inserted_id)
    return proposal
