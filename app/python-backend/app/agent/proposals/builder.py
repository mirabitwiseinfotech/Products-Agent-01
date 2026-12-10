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

import re
from typing import Any

from app.agent.auditor import audit_product
from app.schemas.shopify_connection import normalize_shop_domain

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

    if not proposal.get("proposed_updates"):
        proposal["proposal_id"] = None
        if proposal.get("is_already_good"):
            proposal["approval_status"] = "already_good"
            proposal["lifecycle_status"] = "completed"
        else:
            proposal["approval_status"] = "needs_information"
            proposal["lifecycle_status"] = "needs_information"
        return proposal

    resolved_store = (
        normalize_shop_domain(shop_domain)
        if shop_domain
        else (getattr(shopify_client, "shop_domain", None) or settings.SHOPIFY_STORE_DOMAIN)
    )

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

    if not proposal.get("proposed_updates"):
        proposal["proposal_id"] = None
        if proposal.get("is_already_good"):
            proposal["approval_status"] = "already_good"
            proposal["lifecycle_status"] = "completed"
        else:
            proposal["approval_status"] = "needs_information"
            proposal["lifecycle_status"] = "needs_information"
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
        update_fields = {
            "approval_status": "pending",
            "lifecycle_status": "pending",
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
    proposal["task_id"] = task_id
    proposal["conversation_id"] = conversation_id
    result = proposal_collection.insert_one(proposal)
    proposal["proposal_id"] = str(result.inserted_id)
    return proposal
