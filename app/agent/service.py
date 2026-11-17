"""Backward-compatible facade for catalog, research, and proposal services."""

import logging

from bson import ObjectId
from bson.errors import InvalidId

from app.agent.catalog_service import (
    get_product_details as _get_product_details,
    get_product_readiness as _get_product_readiness,
    get_product_suggestions as _get_product_suggestions,
    run_product_audit as _run_product_audit,
    search_products_by_name as _search_products_by_name,
)
from app.agent.evidence_validator import validate_research_evidence
from app.agent.proposals import (
    APPROVABLE_PRODUCT_FIELDS,
    ProposalPreparationError,
    _normalize_comparable_value,
    _proposal_matches_shopify_product,
    approve_description_proposal as _approve_description_proposal,
    create_description_proposal as _create_description_proposal,
    create_shopify_facts_proposal as _create_shopify_facts_proposal,
    proposal_lifecycle_status,
    reject_description_proposal as _reject_description_proposal,
    verify_proposal_update as _verify_proposal_update,
)
from app.agent.recommender import (
    build_verified_product_facts,
    prepare_description_proposal,
)
from app.agent.research_service import (
    research_product_evidence as _research_product_evidence,
)
from app.agent.researcher import research_product
from app.core.config import settings
from app.db.mongodb import audit_collection, proposal_collection
from app.shopify.access import shopify_client


logger = logging.getLogger(__name__)


async def run_product_audit(progress_callback=None):
    return await _run_product_audit(
        shopify_client,
        audit_collection,
        settings,
        progress_callback=progress_callback,
    )


async def get_product_readiness(product_id: str):
    return await _get_product_readiness(product_id, shopify_client)


async def get_product_details(product_id: str):
    return await _get_product_details(product_id, shopify_client)


async def get_product_suggestions(product_id: str):
    return await _get_product_suggestions(product_id, shopify_client)


async def search_products_by_name(names: list[str], message: str | None = None):
    return await _search_products_by_name(
        names,
        shopify_client,
        settings,
        message=message,
    )


async def create_description_proposal(product_id: str):
    return await _create_description_proposal(
        product_id,
        shopify_client=shopify_client,
        proposal_collection=proposal_collection,
        settings=settings,
        build_verified_product_facts=build_verified_product_facts,
        research_product=research_product,
        validate_research_evidence=validate_research_evidence,
        prepare_description_proposal=prepare_description_proposal,
    )


async def create_shopify_facts_proposal(product_id: str):
    return await create_shopify_facts_proposal_for_task(product_id)


async def create_shopify_facts_proposal_for_task(
    product_id: str,
    *,
    task_id: str | None = None,
    conversation_id: str | None = None,
):
    return await _create_shopify_facts_proposal(
        product_id,
        shopify_client=shopify_client,
        proposal_collection=proposal_collection,
        settings=settings,
        prepare_description_proposal=prepare_description_proposal,
        task_id=task_id,
        conversation_id=conversation_id,
    )


async def verify_proposal_update(proposal_id: str):
    return await verify_proposal_update_bound(proposal_id)


async def verify_proposal_update_bound(proposal_id: str, **action_context):
    result = await _verify_proposal_update(
        proposal_id,
        shopify_client=shopify_client,
        proposal_collection=proposal_collection,
        settings=settings,
        **action_context,
    )
    if (
        result.get("verified") is True
        and result.get("idempotent") is not True
    ):
        try:
            report = await run_product_audit()
        except Exception as exc:
            logger.exception(
                "Verified Shopify update, but catalog readiness refresh failed"
            )
            result["readiness_refresh"] = {
                "status": "failed",
                "message": (
                    "The Shopify update was verified, but a fresh catalog "
                    "readiness audit could not be completed."
                ),
                "error": str(exc),
            }
        else:
            result["readiness_refresh"] = {
                "status": "completed",
                "report": report,
            }
    return result


async def get_proposal_status(proposal_id: str):
    """Read the persisted proposal decision and compare it with live Shopify."""
    try:
        object_id = ObjectId(proposal_id)
    except (InvalidId, TypeError) as exc:
        raise ValueError("Invalid saved proposal ID.") from exc

    proposal = proposal_collection.find_one({
        "_id": object_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
    })
    if not proposal:
        raise ValueError("Saved proposal not found.")

    product_id = proposal.get("product_id")
    if not product_id:
        raise ValueError("Saved proposal has no Shopify product ID.")
    product = await shopify_client.get_product_by_id(product_id)
    expected_product_id = shopify_client.normalize_product_id(product_id)
    if product.get("id") != expected_product_id:
        raise RuntimeError("Shopify returned a different product for this proposal.")

    original_values = proposal.get("current_values") or {}
    proposed_updates = proposal.get("proposed_updates") or {}
    field_comparisons = {}
    baseline_complete = True
    for field, expected in proposed_updates.items():
        if field == "seo" and isinstance(expected, dict):
            entries = [
                (
                    f"seo.{seo_field}",
                    expected_value,
                    "seo_" + seo_field,
                    (product.get("seo") or {}).get(seo_field),
                )
                for seo_field, expected_value in expected.items()
            ]
        else:
            entries = [
                (
                    field,
                    expected,
                    field,
                    product.get(field),
                )
            ]

        for label, expected_value, baseline_key, actual_value in entries:
            if baseline_key not in original_values:
                baseline_complete = False
                field_comparisons[label] = {
                    "baseline_available": False,
                    "expected": expected_value,
                    "actual": actual_value,
                    "matches_proposal": actual_value == expected_value,
                }
                continue
            original_value = original_values.get(baseline_key)
            actual_comparable = actual_value if actual_value is not None else ""
            original_comparable = original_value if original_value is not None else ""
            expected_comparable = expected_value if expected_value is not None else ""
            if label == "tags":
                actual_comparable = sorted(
                    str(item).strip().casefold()
                    for item in (actual_value or [])
                )
                original_comparable = sorted(
                    str(item).strip().casefold()
                    for item in (original_value or [])
                )
                expected_comparable = sorted(
                    str(item).strip().casefold()
                    for item in (expected_value or [])
                )
            field_comparisons[label] = {
                "baseline_available": True,
                "unchanged_from_proposal_baseline": (
                    actual_comparable == original_comparable
                ),
                "matches_proposal": actual_comparable == expected_comparable,
                "original": original_value,
                "proposed": expected_value,
                "actual": actual_value,
            }

    mutation_history = {
        "mutation_started_at": proposal.get("shopify_update_started_at"),
        "mutation_fields": proposal.get("mutation_fields"),
        "approved_at": proposal.get("approved_at"),
        "verified_at": proposal.get("verified_at"),
        "verification_result": proposal.get("verification_result"),
        "rejected_at": proposal.get("rejected_at"),
        "mutation_attempted": bool(
            proposal.get("shopify_update_started_at")
            or proposal.get("mutation_fields")
            or proposal.get("approved_at")
        ),
    }
    no_changes_confirmed = (
        proposal.get("approval_status") == "rejected"
        and not mutation_history["mutation_attempted"]
        and baseline_complete
        and bool(field_comparisons)
        and all(
            field.get("unchanged_from_proposal_baseline") is True
            for field in field_comparisons.values()
        )
    )
    verified_applied = (
        proposal.get("approval_status") == "approved"
        and proposal.get("verification_result") == "matched"
        and bool(field_comparisons)
        and all(
            field.get("matches_proposal") is True
            for field in field_comparisons.values()
        )
    )
    saved_status = proposal.get("approval_status", "unknown")
    if saved_status == "verification_failed":
        proposal_status = "verification_failed"
    elif verified_applied:
        proposal_status = "applied"
    else:
        proposal_status = saved_status

    shopify_changes_applied = (
        False if no_changes_confirmed
        else True if verified_applied
        else None
    )
    title = proposal.get("product_title") or product.get("title") or "This product"
    if no_changes_confirmed:
        message = (
            f"The {title} proposal was rejected. "
            "No Shopify changes were applied."
        )
    elif proposal.get("approval_status") == "rejected":
        message = (
            f"The {title} proposal is recorded as rejected, but its saved "
            "mutation history or current Shopify values do not confirm that "
            "the product remained unchanged."
        )
    elif proposal_status == "verification_failed":
        message = (
            f"The {title} proposal has status 'verification_failed'. "
            "Shopify read-back did not confirm the approved values; see the "
            "field comparison and verification history."
        )
    elif proposal_status == "applied":
        message = (
            f"The {title} proposal was approved and its changes are applied. "
            "A fresh Shopify read confirmed the approved values."
        )
    elif mutation_history["mutation_attempted"]:
        message = (
            f"The {title} proposal status is '{proposal.get('approval_status')}'. "
            "A Shopify mutation is recorded; see the live field comparison "
            "and verification history before concluding whether it was applied."
        )
    else:
        message = (
            f"The {title} proposal status is '{proposal.get('approval_status')}'. "
            "No Shopify mutation is recorded for this proposal."
        )

    return {
        "proposal_id": str(proposal["_id"]),
        "product_id": product_id,
        "product_title": title,
        "approval_status": proposal.get("approval_status", "unknown"),
        "proposal_status": proposal_status,
        "message": message,
        "mutation_history": mutation_history,
        "field_comparisons": field_comparisons,
        "no_changes_confirmed": no_changes_confirmed,
        "shopify_changes_applied": shopify_changes_applied,
        "shopify_product": product,
    }


def get_proposal_record(proposal_id: str):
    """Return the persisted proposal lifecycle without relying on chat snapshots."""
    try:
        object_id = ObjectId(proposal_id)
    except (InvalidId, TypeError) as exc:
        raise ValueError("Invalid saved proposal ID.") from exc

    proposal = proposal_collection.find_one({
        "_id": object_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
    })
    if not proposal:
        raise ValueError("Saved proposal not found.")

    return {
        "proposal_id": str(proposal["_id"]),
        "task_id": proposal.get("task_id"),
        "conversation_id": proposal.get("conversation_id"),
        "product_id": proposal.get("product_id"),
        "product_title": proposal.get("product_title"),
        "approval_status": proposal.get("approval_status", "unknown"),
        "lifecycle_status": proposal_lifecycle_status(proposal),
        "proposal_version": proposal.get("proposal_version", 1),
        "current_values": proposal.get("current_values") or {},
        "proposed_updates": proposal.get("proposed_updates") or {},
        "approved_fields": proposal.get("approved_fields") or {},
        "field_reasons": proposal.get("field_reasons") or {},
        "explanations": proposal.get("explanations") or [],
        "evidence": proposal.get("evidence") or {},
        "verification_result": proposal.get("verification_result"),
        "verification_error": proposal.get("verification_error"),
        "field_results": proposal.get("field_results") or {},
        "mutation_fields": proposal.get("mutation_fields") or [],
        "mutation_result": proposal.get("mutation_result"),
        "mutation_error": proposal.get("mutation_error"),
        "mutation_errors": proposal.get("mutation_errors") or [],
        "updated_product": proposal.get("updated_product"),
        "observed_product": proposal.get("observed_product"),
        "approved_at": proposal.get("approved_at"),
        "verified_at": proposal.get("verified_at"),
        "shopify_update_started_at": proposal.get("shopify_update_started_at"),
    }


def get_proposal_details(
    proposal_ids: list[str],
    *,
    product_id: str | None = None,
    prefer_rejected: bool = False,
):
    """Return saved proposal content, selecting from conversation-linked IDs."""
    object_ids = []
    seen = set()
    for proposal_id in proposal_ids:
        try:
            object_id = ObjectId(str(proposal_id))
        except (InvalidId, TypeError):
            continue
        if object_id not in seen:
            seen.add(object_id)
            object_ids.append(object_id)
    if not object_ids:
        return {
            "proposal": None,
            "message": "No saved proposal record was found for this conversation.",
            "ambiguous": False,
        }

    query = {
        "_id": {"$in": object_ids},
        "store": settings.SHOPIFY_STORE_DOMAIN,
    }
    if product_id:
        query["product_id"] = product_id
    proposals = list(proposal_collection.find(query))
    if not proposals:
        return {
            "proposal": None,
            "message": (
                "I could not retrieve a saved proposal for that product "
                "from this conversation."
            ),
            "ambiguous": False,
        }

    def recency(proposal):
        value = (
            proposal.get("updated_at")
            or proposal.get("rejected_at")
            or proposal.get("created_at")
        )
        return value.isoformat() if hasattr(value, "isoformat") else str(value or "")

    proposals.sort(key=recency, reverse=True)
    if prefer_rejected:
        rejected = [
            proposal for proposal in proposals
            if proposal.get("approval_status") == "rejected"
        ]
        if rejected:
            proposals = rejected
    if len(proposals) > 1 and not product_id:
        product_ids = {
            proposal.get("product_id")
            for proposal in proposals
        }
        if len(product_ids) > 1:
            return {
                "proposal": None,
                "message": (
                    "I found proposals for multiple products. Please specify "
                    "the product title so I can show the correct proposal."
                ),
                "ambiguous": True,
            }

    proposal = proposals[0]
    return {
        "proposal": {
            "proposal_id": str(proposal["_id"]),
            "product_id": proposal.get("product_id"),
            "product_title": proposal.get("product_title"),
            "approval_status": proposal.get("approval_status", "unknown"),
            "proposal_version": proposal.get("proposal_version"),
            "current_values": proposal.get("current_values") or {},
            "proposed_updates": proposal.get("proposed_updates") or {},
            "field_reasons": proposal.get("field_reasons") or {},
            "explanations": proposal.get("explanations") or [],
            "evidence": proposal.get("evidence") or {},
            "created_at": proposal.get("created_at"),
            "rejected_at": proposal.get("rejected_at"),
            "approved_at": proposal.get("approved_at"),
            "verified_at": proposal.get("verified_at"),
            "verification_result": proposal.get("verification_result"),
            "mutation_fields": proposal.get("mutation_fields") or [],
            "shopify_update_started_at": proposal.get("shopify_update_started_at"),
        },
        "message": "",
        "ambiguous": False,
    }


async def approve_description_proposal(proposal_id: str):
    return await approve_description_proposal_bound(proposal_id)


async def approve_description_proposal_bound(proposal_id: str, **action_context):
    result = await _approve_description_proposal(
        proposal_id,
        shopify_client=shopify_client,
        proposal_collection=proposal_collection,
        settings=settings,
        **action_context,
    )

    if (
        result.get("approval_status") != "approved"
        or result.get("verified") is not True
        or result.get("idempotent") is True
    ):
        return result

    try:
        report = await run_product_audit()
    except Exception as exc:
        logger.exception(
            "Verified Shopify update, but catalog readiness refresh failed"
        )
        result["readiness_refresh"] = {
            "status": "failed",
            "message": (
                "The Shopify update was verified, but a fresh catalog "
                "readiness audit could not be completed."
            ),
            "error": str(exc),
        }
    else:
        result["readiness_refresh"] = {
            "status": "completed",
            "report": report,
        }

    return result


def reject_description_proposal(proposal_id: str):
    return _reject_description_proposal(
        proposal_id,
        proposal_collection=proposal_collection,
        settings=settings,
    )


def reject_description_proposal_bound(proposal_id: str, **action_context):
    return _reject_description_proposal(
        proposal_id,
        proposal_collection=proposal_collection,
        settings=settings,
        **action_context,
    )


async def research_product_evidence(product_id: str):
    return await _research_product_evidence(product_id, shopify_client)
