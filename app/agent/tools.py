from app.agent.service import (
    run_product_audit,
    get_product_details,
    get_product_suggestions,
    create_description_proposal,
)


async def audit_catalog_tool(progress_callback=None):
    """Inspect the Shopify product catalog."""

    return await run_product_audit(progress_callback=progress_callback)


async def inspect_product_tool(product_id: str):
    """Return Shopify product details and its readiness assessment."""

    return await get_product_details(product_id)


async def get_suggestions_tool(product_id: str):
    """Generate AI improvement suggestions for one product."""

    return await get_product_suggestions(product_id)


async def prepare_proposal_tool(product_id: str):
    """Prepare a proposal without updating Shopify."""

    return await create_description_proposal(product_id)