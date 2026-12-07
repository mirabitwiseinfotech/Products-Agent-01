"""Category proposal routes (create, list, approve, reject, verify)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.integrations.merchant_context import StoreContext, require_store_context
from app.metafield_enrichment.category import suggest_category
from app.metafield_enrichment.discovery import discover_product_metafields
from app.metafield_enrichment.report import build_report
from app.metafield_enrichment.values import propose_values
from app.metafield_enrichment.value_apply import apply_value_proposal, reverify_value_proposal, revert_value_proposal
from app.metafield_enrichment.value_proposals import (
    approve_value_proposal,
    create_value_proposals,
    list_value_proposals,
    reject_value_proposal,
)
from app.metafield_enrichment.proposals import (
    apply_category_proposal,
    create_category_proposal,
    get_category_proposal,
    list_category_proposals,
    reject_category_proposal,
    serialize,
    verify_category_proposal,
)
from app.schemas.shopify_connection import normalize_shop_domain
from app.core.config import settings

router = APIRouter()

_WRITE = require_store_context("proposals:write", allow_legacy_fallback=True)
_READ = require_store_context("proposals:read", allow_legacy_fallback=True)


class CategoryActionRequest(BaseModel):
    category_id: str | None = None


def _store(context: StoreContext) -> str:
    return normalize_shop_domain(context.shop_domain) if context.shop_domain else settings.SHOPIFY_STORE_DOMAIN


def _http(exc: ValueError) -> HTTPException:
    message = str(exc)
    lowered = message.lower()
    code = 400 if "invalid" in lowered else 404 if "not found" in lowered else 409
    return HTTPException(status_code=code, detail=message)


@router.post("/{product_id}/category-proposal")
async def create_category_proposal_route(product_id: str, context: StoreContext = Depends(_WRITE)):
    try:
        client = context.shopify_client
        analysis = await discover_product_metafields(client, product_id)
        product = await client.get_product_by_id(product_id)
        suggestion = await suggest_category(client, product if isinstance(product, dict) else {}, analysis.get("category"))
        if suggestion.get("status") != "suggested":
            return {"proposal": None, "category_suggestion": suggestion}
        doc = create_category_proposal(
            store=_store(context),
            application_id=context.application_id,
            product_id=analysis["product_id"],
            product_title=analysis.get("product_title"),
            current_category=analysis.get("category"),
            suggestion=suggestion,
        )
        return {"proposal": serialize(doc), "category_suggestion": suggestion}
    except ValueError as exc:
        raise _http(exc)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/category-proposals")
async def list_category_proposals_route(
    product_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
    context: StoreContext = Depends(_READ),
):
    docs = list_category_proposals(
        store=_store(context), application_id=context.application_id,
        product_id=product_id, status=status, limit=limit,
    )
    return {"proposals": [serialize(d) for d in docs]}


@router.post("/category-proposals/{proposal_id}/approve")
async def approve_category_proposal_route(
    proposal_id: str,
    request: CategoryActionRequest | None = None,
    context: StoreContext = Depends(_WRITE),
):
    try:
        store = _store(context)
        if request and request.category_id:
            stored = get_category_proposal(store=store, application_id=context.application_id, proposal_id=proposal_id)
            if stored["proposed"]["id"] != request.category_id:
                raise ValueError("Proposal changed; refresh before acting.")
        return await apply_category_proposal(
            context.shopify_client, store=store, application_id=context.application_id, proposal_id=proposal_id,
        )
    except ValueError as exc:
        raise _http(exc)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/category-proposals/{proposal_id}/reject")
async def reject_category_proposal_route(proposal_id: str, context: StoreContext = Depends(_WRITE)):
    try:
        return reject_category_proposal(store=_store(context), application_id=context.application_id, proposal_id=proposal_id)
    except ValueError as exc:
        raise _http(exc)


@router.get("/{product_id}/enrichment-report")
async def enrichment_report_route(product_id: str, context: StoreContext = Depends(_READ)):
    """Read-only: existing, proposed, not-applicable and unmatched attributes for one product."""
    try:
        client = context.shopify_client
        analysis = await discover_product_metafields(client, product_id)
        product = await client.get_product_by_id(product_id)
        proposals = await propose_values(
            client, product if isinstance(product, dict) else {}, analysis.get("category"), analysis["attributes"],
        )
        return build_report(analysis, proposals)
    except ValueError as exc:
        raise _http(exc)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


class ValueApproveRequest(BaseModel):
    confirmed: bool = False


@router.post("/{product_id}/value-proposals")
async def create_value_proposals_route(product_id: str, context: StoreContext = Depends(_WRITE)):
    """Builds the enrichment report and stores each proposed value as a pending proposal. No Shopify write."""
    try:
        client = context.shopify_client
        analysis = await discover_product_metafields(client, product_id)
        product = await client.get_product_by_id(product_id)
        proposals = await propose_values(
            client, product if isinstance(product, dict) else {}, analysis.get("category"), analysis["attributes"],
        )
        report = build_report(analysis, proposals)
        docs = create_value_proposals(
            store=_store(context), application_id=context.application_id,
            product_id=analysis["product_id"], product_title=analysis.get("product_title"), report=report,
        )
        return {"proposals": [serialize(d) for d in docs], "report": report}
    except ValueError as exc:
        raise _http(exc)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/value-proposals")
async def list_value_proposals_route(
    product_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
    context: StoreContext = Depends(_READ),
):
    docs = list_value_proposals(
        store=_store(context), application_id=context.application_id,
        product_id=product_id, status=status, limit=limit,
    )
    return {"proposals": [serialize(d) for d in docs]}


@router.post("/value-proposals/{proposal_id}/approve")
async def approve_value_proposal_route(
    proposal_id: str,
    request: ValueApproveRequest | None = None,
    context: StoreContext = Depends(_WRITE),
):
    try:
        return approve_value_proposal(
            store=_store(context), application_id=context.application_id, proposal_id=proposal_id,
            confirmed=bool(request and request.confirmed),
        )
    except ValueError as exc:
        raise _http(exc)


@router.post("/value-proposals/{proposal_id}/reject")
async def reject_value_proposal_route(proposal_id: str, context: StoreContext = Depends(_WRITE)):
    try:
        return reject_value_proposal(store=_store(context), application_id=context.application_id, proposal_id=proposal_id)
    except ValueError as exc:
        raise _http(exc)


@router.post("/value-proposals/{proposal_id}/apply")
async def apply_value_proposal_route(proposal_id: str, context: StoreContext = Depends(_WRITE)):
    """Writes one approved value to Shopify (never overwrites) and verifies it by read-back."""
    try:
        return await apply_value_proposal(
            context.shopify_client, store=_store(context), application_id=context.application_id, proposal_id=proposal_id,
        )
    except ValueError as exc:
        raise _http(exc)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/value-proposals/{proposal_id}/revert")
async def revert_value_proposal_route(proposal_id: str, context: StoreContext = Depends(_WRITE)):
    """Deletes only the metafield this proposal wrote, if it is unchanged, and verifies it is gone."""
    try:
        return await revert_value_proposal(
            context.shopify_client, store=_store(context), application_id=context.application_id, proposal_id=proposal_id,
        )
    except ValueError as exc:
        raise _http(exc)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/value-proposals/{proposal_id}/reverify")
async def reverify_value_proposal_route(proposal_id: str, context: StoreContext = Depends(_WRITE)):
    """Read-only re-check of a written value after a failed or missing read-back. Never resends the write."""
    try:
        return await reverify_value_proposal(
            context.shopify_client, store=_store(context), application_id=context.application_id, proposal_id=proposal_id,
        )
    except ValueError as exc:
        raise _http(exc)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/category-proposals/{proposal_id}/verify")
async def verify_category_proposal_route(proposal_id: str, context: StoreContext = Depends(_WRITE)):
    try:
        return await verify_category_proposal(
            context.shopify_client, store=_store(context), application_id=context.application_id, proposal_id=proposal_id,
        )
    except ValueError as exc:
        raise _http(exc)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))