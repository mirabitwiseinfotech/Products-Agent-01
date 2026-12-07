"""Read-only metafield analysis route. Nothing here writes to Shopify."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.integrations.merchant_context import StoreContext, require_store_context
from app.metafield_enrichment.category import suggest_category
from app.metafield_enrichment.discovery import discover_product_metafields
from app.metafield_enrichment.proposal_routes import router as category_proposal_router

router = APIRouter(
    prefix="/agent/metafields",
    tags=["Metafield Enrichment"],
)


router.include_router(category_proposal_router)


@router.get("/{product_id}/analysis")
async def analyze_product_metafields(
    product_id: str,
    context: StoreContext = Depends(require_store_context("proposals:read", allow_legacy_fallback=True)),
):
    try:
        client = context.shopify_client
        analysis = await discover_product_metafields(client, product_id)
        product = await client.get_product_by_id(product_id)
        suggestion = await suggest_category(
            client,
            product if isinstance(product, dict) else {},
            analysis.get("category"),
        )
        return {**analysis, "category_suggestion": suggestion}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))