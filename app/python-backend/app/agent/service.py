"""Backward-compatible facade for catalog, research, and proposal services."""

import asyncio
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
    get_proposal_details as _get_proposal_details,
    get_proposal_record as _get_proposal_record,
    get_proposal_status as _get_proposal_status,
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
from app.schemas.shopify_connection import normalize_shop_domain
from app.shopify.access import shopify_client as default_shopify_client


logger = logging.getLogger(__name__)

# Expose default client for backward compatibility
shopify_client = default_shopify_client


def _resolve_client_and_store(client_arg=None, shop_domain=None):
    if shop_domain:
        try:
            store = normalize_shop_domain(shop_domain)
        except ValueError:
            store = str(shop_domain).strip().lower()
    else:
        store = None

    if client_arg is not None:
        client = client_arg
        if not store:
            store = getattr(client, "shop_domain", None) or settings.SHOPIFY_STORE_DOMAIN
        return client, store

    if store and store != settings.SHOPIFY_STORE_DOMAIN.lower():
        from app.agent.proposals.views import _client_for_connected_store
        store_client = _client_for_connected_store(store)
        if store_client is None:
            raise ValueError(f"A store-specific Shopify client is required for '{store}'.")
        return store_client, store

    client = shopify_client
    resolved_store = store or getattr(client, "shop_domain", None) or settings.SHOPIFY_STORE_DOMAIN
    return client, resolved_store


async def run_product_audit(
    progress_callback=None,
    *,
    shopify_client=None,
    application_id=None,
):
    client, _ = _resolve_client_and_store(shopify_client)
    return await _run_product_audit(
        client,
        audit_collection,
        settings,
        progress_callback=progress_callback,
        application_id=application_id,
    )


async def get_product_readiness(product_id: str, *, shopify_client=None):
    client, _ = _resolve_client_and_store(shopify_client)
    return await _get_product_readiness(product_id, client)


async def get_product_details(product_id: str, *, shopify_client=None):
    client, _ = _resolve_client_and_store(shopify_client)
    return await _get_product_details(product_id, client)


async def get_product_suggestions(product_id: str, *, shopify_client=None):
    client, _ = _resolve_client_and_store(shopify_client)
    return await _get_product_suggestions(product_id, client)


async def search_products_by_name(
    names: list[str],
    message: str | None = None,
    *,
    shopify_client=None,
):
    client, _ = _resolve_client_and_store(shopify_client)
    return await _search_products_by_name(
        names,
        client,
        settings,
        message=message,
    )


async def create_description_proposal(
    product_id: str,
    application_id: str | None = None,
    *,
    shopify_client=None,
    shop_domain: str | None = None,
    improvement_type: str | None = None,
    target_fields: list[str] | None = None,
    message: str | None = None,
    seo_mode: str | None = None,
):
    client, store = _resolve_client_and_store(shopify_client, shop_domain)
    return await _create_description_proposal(
        product_id,
        shopify_client=client,
        proposal_collection=proposal_collection,
        settings=settings,
        build_verified_product_facts=build_verified_product_facts,
        research_product=research_product,
        validate_research_evidence=validate_research_evidence,
        prepare_description_proposal=prepare_description_proposal,
        application_id=application_id,
        shop_domain=store,
        improvement_type=improvement_type,
        target_fields=target_fields,
        message=message,
        seo_mode=seo_mode,
    )


async def create_shopify_facts_proposal(product_id: str, *, shopify_client=None, shop_domain=None, product_data=None):
    return await create_shopify_facts_proposal_for_task(
        product_id,
        shopify_client=shopify_client,
        shop_domain=shop_domain,
        product_data=product_data,
    )


_INFLIGHT_PROPOSALS: dict[tuple, asyncio.Task] = {}


async def create_shopify_facts_proposal_for_task(
    product_id: str,
    *,
    task_id: str | None = None,
    conversation_id: str | None = None,
    application_id: str | None = None,
    shopify_client=None,
    shop_domain: str | None = None,
    improvement_type: str | None = None,
    target_fields: list[str] | None = None,
    message: str | None = None,
    product_data: dict | None = None,
    seo_mode: str | None = None,
):
    client, store = _resolve_client_and_store(shopify_client, shop_domain)
    norm_pid = str(product_id or "").rstrip("/").split("/")[-1].strip()
    dedup_key = (
        str(store or ""),
        norm_pid,
        str(improvement_type or ""),
        tuple(sorted(str(f) for f in (target_fields or []))),
        str(seo_mode or ""),
    )

    existing_task = _INFLIGHT_PROPOSALS.get(dedup_key)
    if existing_task is not None and not existing_task.done():
        return dict(await asyncio.shield(existing_task))

    async def _run_proposal():
        # Dedicated image improvement workflow branch
        if improvement_type == "image" or (target_fields and target_fields == ["media"]):
            from app.agent.workflows.image_workflow import create_dedicated_image_proposal
            return await create_dedicated_image_proposal(
                product_id,
                shopify_client=client,
                proposal_collection=proposal_collection,
                task_id=task_id,
                conversation_id=conversation_id,
                application_id=application_id,
                shop_domain=store,
                message=message,
                product_data=product_data,
            )

        proposal = await _create_shopify_facts_proposal(
            product_id,
            shopify_client=client,
            proposal_collection=proposal_collection,
            settings=settings,
            prepare_description_proposal=prepare_description_proposal,
            task_id=task_id,
            conversation_id=conversation_id,
            application_id=application_id,
            shop_domain=store,
            improvement_type=improvement_type,
            target_fields=target_fields,
            message=message,
            product_data=product_data,
            seo_mode=seo_mode,
        )

        # Fix All / Improve All: add category and alt text to the same proposal
        from app.agent.unified_extras import attach_unified_extras, should_attach

        if should_attach(improvement_type, message):
            proposal = await attach_unified_extras(
                proposal,
                client=client,
                store=store,
                application_id=application_id,
                proposal_collection=proposal_collection,
                message=message,
            )
            if (
                proposal.get("approval_status") == "pending"
                and not proposal.get("proposed_updates")
                and not proposal.get("category_proposal")
                and not proposal.get("alt_text_proposals")
            ):
                proposal["approval_status"] = "already_good"
                proposal["lifecycle_status"] = "completed"
                proposal["is_already_good"] = True
                if proposal.get("proposal_id"):
                    try:
                        from bson import ObjectId
                        proposal_collection.update_one(
                            {"_id": ObjectId(proposal["proposal_id"])},
                            {"$set": {"approval_status": "already_good", "lifecycle_status": "completed", "is_already_good": True}},
                        )
                    except Exception:
                        pass
        return proposal

    task = asyncio.create_task(_run_proposal())
    _INFLIGHT_PROPOSALS[dedup_key] = task
    try:
        return await asyncio.shield(task)
    finally:
        if _INFLIGHT_PROPOSALS.get(dedup_key) is task:
            _INFLIGHT_PROPOSALS.pop(dedup_key, None)


async def verify_proposal_update(proposal_id: str, *, shopify_client=None, shop_domain=None):
    return await verify_proposal_update_bound(
        proposal_id,
        shopify_client=shopify_client,
        shop_domain=shop_domain,
    )


async def verify_proposal_update_bound(
    proposal_id: str,
    shopify_client=None,
    shop_domain=None,
    **action_context,
):
    client, store = _resolve_client_and_store(shopify_client, shop_domain)
    result = await _verify_proposal_update(
        proposal_id,
        shopify_client=client,
        proposal_collection=proposal_collection,
        settings=settings,
        shop_domain=store,
        **action_context,
    )
    if (
        result.get("verified") is True
        and result.get("idempotent") is not True
    ):
        try:
            report = await run_product_audit(
                shopify_client=client,
                application_id=action_context.get("application_id"),
            )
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


async def get_proposal_status(
    proposal_id: str,
    *,
    shopify_client=None,
    shop_domain: str | None = None,
    application_id: str | None = None,
):
    """Read the persisted proposal decision and compare it with live Shopify."""
    client, store = _resolve_client_and_store(shopify_client, shop_domain)
    return await _get_proposal_status(
        proposal_id,
        shopify_client=client,
        shop_domain=store,
        application_id=application_id,
        proposal_collection=proposal_collection,
    )


def get_proposal_record(
    proposal_id: str,
    *,
    shop_domain: str | None = None,
    application_id: str | None = None,
):
    """Return the persisted proposal lifecycle enforcing (application_id, store) scoping."""
    _, store = _resolve_client_and_store(shop_domain=shop_domain)
    return _get_proposal_record(
        proposal_id,
        shop_domain=store,
        application_id=application_id,
        proposal_collection=proposal_collection,
    )


def get_proposal_details(
    proposal_ids: list[str],
    *,
    product_id: str | None = None,
    prefer_rejected: bool = False,
    shop_domain: str | None = None,
    application_id: str | None = None,
):
    """Return saved proposal content, selecting from conversation-linked IDs and store."""
    _, store = _resolve_client_and_store(shop_domain=shop_domain)
    return _get_proposal_details(
        proposal_ids,
        product_id=product_id,
        prefer_rejected=prefer_rejected,
        shop_domain=store,
        application_id=application_id,
        proposal_collection=proposal_collection,
    )


async def approve_description_proposal(
    proposal_id: str,
    *,
    shopify_client=None,
    shop_domain=None,
    application_id=None,
    proposal_version: int | None = None,
    confirm_identity_change: bool = False,
):
    return await approve_description_proposal_bound(
        proposal_id,
        shopify_client=shopify_client,
        shop_domain=shop_domain,
        application_id=application_id,
        proposal_version=proposal_version,
        confirm_identity_change=confirm_identity_change,
    )


async def approve_description_proposal_bound(
    proposal_id: str,
    shopify_client=None,
    shop_domain=None,
    **action_context,
):
    client, store = _resolve_client_and_store(shopify_client, shop_domain)
    result = await _approve_description_proposal(
        proposal_id,
        shopify_client=client,
        proposal_collection=proposal_collection,
        settings=settings,
        shop_domain=store,
        **action_context,
    )

    if (
        result.get("approval_status") != "approved"
        or result.get("verified") is not True
        or result.get("idempotent") is True
    ):
        return result

    try:
        report = await run_product_audit(
            shopify_client=client,
            application_id=action_context.get("application_id"),
        )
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


def reject_description_proposal(
    proposal_id: str,
    *,
    shop_domain=None,
    application_id=None,
):
    _, store = _resolve_client_and_store(shop_domain=shop_domain)
    return _reject_description_proposal(
        proposal_id,
        proposal_collection=proposal_collection,
        settings=settings,
        shop_domain=store,
        application_id=application_id,
    )


def reject_description_proposal_bound(
    proposal_id: str,
    shop_domain=None,
    **action_context,
):
    _, store = _resolve_client_and_store(shop_domain=shop_domain)
    return _reject_description_proposal(
        proposal_id,
        proposal_collection=proposal_collection,
        settings=settings,
        shop_domain=store,
        **action_context,
    )


async def research_product_evidence(product_id: str, *, shopify_client=None):
    client, _ = _resolve_client_and_store(shopify_client)
    return await _research_product_evidence(product_id, client)
