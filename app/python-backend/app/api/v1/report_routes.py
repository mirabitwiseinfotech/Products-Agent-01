"""API endpoints for Product All-Issues and Bulk All-Issues reports.

Provides:
- POST /api/v1/report/product: Single product all-issues audit + Gemini recommendations
- POST /api/v1/report/bulk: Multi-product all-issues audit + Gemini recommendations
"""

import logging
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.agent.audit import audit_product_issues
from app.agent.gemini_fix import (
    get_bulk_recommendations,
    get_individual_product_recommendations,
)
from app.agent.report import (
    aggregate_bulk_report,
    format_bulk_report,
    format_individual_report,
)
from app.api.v1.agent_chat_dependencies import StoreContext, catalog_read_context
from app.api.v1.agent_chat_helpers import _save_simple_chat_message
from app.core.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/report",
    tags=["Product Readiness Reports"],
)


class BulkReportRequest(BaseModel):
    product_ids: list[str] = Field(
        ...,
        description="Shopify product IDs of incomplete products to audit",
    )
    conversation_id: str | None = Field(
        None,
        description="Optional conversation ID to associate report with chat stream",
    )


class ProductReportRequest(BaseModel):
    product_id: str = Field(
        ...,
        description="Shopify product ID to audit",
    )
    conversation_id: str | None = Field(
        None,
        description="Optional conversation ID to associate report with chat stream",
    )


def _resolve_client(context: StoreContext | None):
    if context and getattr(context, "shopify_client", None):
        return context.shopify_client
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="No authenticated Shopify store client is available.",
    )


@router.post("/product")
async def generate_product_report(
    request: ProductReportRequest,
    context: StoreContext = Depends(catalog_read_context),
):
    """Generate a detailed All-Issues report for a single product.

    1. Fetches latest Shopify product information.
    2. Runs deterministic Python audit for all 7 key fields.
    3. Asks Gemini for recommendations on confirmed issues.
    4. Formats a standardized Markdown report table.
    """
    pid = str(request.product_id or "").strip()
    if not pid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="product_id is required.",
        )

    client = _resolve_client(context)

    # 1. Fetch latest Shopify product data
    product_data = None
    try:
        product_data = await client.get_product_by_id(pid)
    except Exception as exc:
        logger.warning("Could not fetch product %s from Shopify: %s", pid, exc)
        err_msg = str(exc)
        if "not found" in err_msg.lower() or "not_found" in err_msg.lower():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Shopify product {pid} was not found or has been deleted.",
            )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to fetch product data from Shopify: {exc}",
        )

    if not product_data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Shopify product {pid} was not found.",
        )

    # 2. Deterministic Python audit
    audit_result = audit_product_issues(product_data)

    # 3. Gemini recommendations for confirmed issues
    confirmed_issues = audit_result.get("confirmed_issues", [])
    recommendations = await get_individual_product_recommendations(
        product_data,
        confirmed_issues,
    )

    # 4. Generate Markdown report
    report_markdown = format_individual_report(audit_result, recommendations)

    response_payload = {
        "success": True,
        "report_type": "individual_report",
        "product_id": audit_result.get("product_id", pid),
        "product_title": audit_result.get("product_title", ""),
        "numeric_id": audit_result.get("numeric_id", ""),
        "readiness_score": audit_result.get("readiness_score", 0),
        "is_complete": audit_result.get("is_complete", False),
        "confirmed_issues_count": len(confirmed_issues),
        "total_inspected": 1,
        "total_incomplete": 0 if audit_result.get("is_complete") else 1,
        "total_confirmed_issues": len(confirmed_issues),
        "report_markdown": report_markdown,
        "audit": audit_result,
        "recommendations": recommendations,
    }

    # 5. Persist to conversation if requested
    if request.conversation_id:
        try:
            app_id = getattr(context, "application_id", "") or ""
            shop_domain = getattr(context, "shop_domain", "") or settings.SHOPIFY_STORE_DOMAIN
            _save_simple_chat_message(
                conversation_id=request.conversation_id,
                role="agent",
                message=report_markdown,
                application_id=app_id,
                shop_domain=shop_domain,
                data=response_payload,
            )
        except Exception as exc:
            logger.warning("Could not persist report to conversation: %s", exc)

    return response_payload


@router.post("/bulk")
async def generate_bulk_report(
    request: BulkReportRequest,
    context: StoreContext = Depends(catalog_read_context),
):
    from app.api.v1.agent_chat_routes import _run_with_background_fallback
    return await _run_with_background_fallback(
        _generate_bulk_report_impl(request=request, context=context),
        context.shop_domain,
        getattr(request, "conversation_id", None),
    )


async def _generate_bulk_report_impl(
    request: BulkReportRequest,
    context: StoreContext,
):
    """Generate a consolidated All-Issues report for a scoped set of incomplete products.

    1. Receives scoped product IDs.
    2. Fetches latest Shopify product information for each.
    3. Runs deterministic Python audit for every product.
    4. Asks Gemini for recommendations on confirmed issues.
    5. Formats one consolidated Markdown report table + AI recommendations table + common issues summary.
    """
    raw_pids = request.product_ids or []
    product_ids = list(dict.fromkeys(str(p).strip() for p in raw_pids if str(p).strip()))

    if not product_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="product_ids list cannot be empty.",
        )

    client = _resolve_client(context)

    audited_products: list[dict[str, Any]] = []
    failed_products: list[dict[str, Any]] = []

    # Fetch each product from Shopify and run deterministic audit
    for pid in product_ids:
        try:
            prod_data = await client.get_product_by_id(pid)
            if prod_data:
                audit_res = audit_product_issues(prod_data)
                audited_products.append(audit_res)
            else:
                audit_res = audit_product_issues({"id": pid, "title": f"Product #{pid.split('/')[-1]}"})
                audited_products.append(audit_res)
        except Exception as exc:
            logger.warning("Failed fetching product %s in bulk report: %s", pid, exc)
            numeric = pid.rstrip("/").split("/")[-1]
            failed_audit = {
                "product_id": pid,
                "product_title": f"Product #{numeric} (Fetch Error)",
                "numeric_id": numeric,
                "readiness_score": 0,
                "is_complete": False,
                "fields": {},
                "confirmed_issues": [
                    {
                        "field": "product",
                        "display_name": "Product",
                        "status": "Issue",
                        "is_issue": True,
                        "issue_description": f"Could not retrieve from Shopify: {exc}",
                        "action": "Verify product exists in store.",
                    }
                ],
                "table_columns": {
                    "title": "Error",
                    "description": "Error",
                    "seo": "Error",
                    "tags": "Error",
                    "images": "Error",
                    "score": "0%",
                },
            }
            audited_products.append(failed_audit)
            failed_products.append({"product_id": pid, "error": str(exc)})

    # Generate Gemini recommendations across all audited incomplete products
    recommendations = await get_bulk_recommendations(audited_products)

    # Format consolidated Markdown report
    report_markdown = format_bulk_report(audited_products, recommendations)

    # Deterministic aggregation for structured UI and schema compatibility
    aggregated = aggregate_bulk_report(audited_products, recommendations)

    incomplete_count = sum(1 for p in audited_products if not p.get("is_complete"))
    total_confirmed = sum(len(p.get("confirmed_issues", [])) for p in audited_products)

    response_payload = {
        **aggregated,
        "success": True,
        "type": "bulk_inspection_report",
        "report_type": "bulk_inspection_report",
        "status": "completed",
        "total_requested": len(product_ids),
        "products_audited": len(audited_products),
        "products_with_issues": incomplete_count,
        "total_inspected": len(audited_products),
        "total_incomplete": incomplete_count,
        "total_confirmed_issues": total_confirmed,
        "average_readiness_score": aggregated.get("avg_readiness_score", 0),
        "report_markdown": report_markdown,
        "failed_products": failed_products,
        "skipped": failed_products,
        "results": audited_products,
        "recommendations": recommendations,
    }

    # Persist to conversation if requested
    if request.conversation_id:
        try:
            app_id = getattr(context, "application_id", "") or ""
            shop_domain = getattr(context, "shop_domain", "") or settings.SHOPIFY_STORE_DOMAIN
            _save_simple_chat_message(
                conversation_id=request.conversation_id,
                role="agent",
                message=report_markdown,
                application_id=app_id,
                shop_domain=shop_domain,
                data=response_payload,
            )
        except Exception as exc:
            logger.warning("Could not persist bulk report to conversation: %s", exc)

    return response_payload
