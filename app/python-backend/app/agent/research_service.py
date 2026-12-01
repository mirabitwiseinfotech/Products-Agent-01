"""Application service for researching and validating one Shopify product."""

from app.agent.evidence_validator import validate_research_evidence
from app.agent.recommender import build_verified_product_facts
from app.agent.researcher import research_product


async def research_product_evidence(product_id: str, shopify_client):
    product = await shopify_client.get_product_by_id(product_id)
    product_facts = build_verified_product_facts(product)
    research = await research_product(product_facts)
    evidence = await validate_research_evidence(
        product_facts=product_facts,
        research=research,
    )
    return {
        "product_id": product["id"],
        "product_title": product["title"],
        "research": research,
        "evidence": evidence,
    }
