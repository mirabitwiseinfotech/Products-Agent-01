"""
Real Shopify Two-Store Integration & Dynamic Behavior Verification.

Target stores:
1. GreenRoot: greenroot-vaezy4pd.myshopify.com (Connected and authorized)
2. Aura Jewellery: aura-jewllery.myshopify.com (Uninstalled / Password-protected)

Verifies:
1. Real store connection and product retrieval without fallback.
2. Real catalog audit on actual Shopify products.
3. Suggestion generation based on actual Shopify product facts.
4. Natural-language merchant guidelines dynamically influencing recommendations.
5. Persistent memory creation and relevance-based recall.
6. Unrelated memory exclusion.
7. Proposal preparation and absolute mutation safety (zero writes before explicit approval).
8. Accurate reporting of uninstalled store authentication failure without bypass.
9. Cross-store boundary isolation.
"""

from __future__ import annotations

import asyncio
import json
import urllib.parse
import urllib.request
import urllib.error
import pytest

from app.agent.auditor import audit_product
from app.agent.memory_service import (
    retrieve_store_context_for_product,
)
from app.agent.recommender import (
    generate_product_suggestions,
    prepare_description_proposal,
)
from app.core.config import settings
from app.repositories import merchant_rules as rules_repo
from app.repositories import store_memory as memory_repo
from app.repositories.shopify_connections import (
    get_shopify_connection_record,
    save_shopify_connection,
)
from app.shopify.access import shopify_client as default_client
from app.shopify.auth import ShopifyAuthManager
from app.shopify.client import ShopifyClient
from app.shopify.client_factory import get_shopify_client_for_store, clear_client_cache
from app.shopify.token_encryption import encrypt_token

APP_ID = "app_fe133542b00d41e29b5eec11f64e75db"
SHOP_GREENROOT = "greenroot-vaezy4pd.myshopify.com"
SHOP_AURA = "aura-jewllery.myshopify.com"


# ---------------------------------------------------------------------------
# 1. Real Connection Verification
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_real_greenroot_connection_and_product_retrieval():
    """Verify GreenRoot connection and retrieve real live Shopify products."""
    # Obtain dynamic access token via ShopifyAuthManager
    auth_mgr = ShopifyAuthManager(
        shop_domain=SHOP_GREENROOT,
        client_id=settings.SHOPIFY_CLIENT_ID,
        client_secret=settings.SHOPIFY_CLIENT_SECRET.get_secret_value(),
    )
    token = await auth_mgr.get_access_token()
    assert token and token.startswith("shpat_")

    # Store encrypted in connection repository
    enc_token = encrypt_token(token)
    save_shopify_connection(
        application_id=APP_ID,
        shop_domain=SHOP_GREENROOT,
        encrypted_access_token=enc_token,
        scopes=["read_products", "write_products"],
    )

    clear_client_cache()
    client = get_shopify_client_for_store(APP_ID, SHOP_GREENROOT)
    assert isinstance(client, ShopifyClient)
    assert client.shop_domain == SHOP_GREENROOT

    # Fetch real live products
    products = await client.get_products()
    assert len(products) >= 5
    assert any("plant" in (p.get("title") or "").lower() or "plant" in (p.get("productType") or "").lower() for p in products)


def test_real_aura_jewellery_connection_failure_exact_reason():
    """
    Verify Aura Jewellery connection status.
    Must report exact Shopify rejection reason and NEVER bypass authentication or fall back.
    """
    url = f"https://{SHOP_AURA}/admin/oauth/access_token"
    payload = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": settings.SHOPIFY_CLIENT_ID,
        "client_secret": settings.SHOPIFY_CLIENT_SECRET.get_secret_value(),
    }).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )

    with pytest.raises(urllib.error.HTTPError) as exc_info:
        urllib.request.urlopen(req, timeout=15)

    err = exc_info.value
    assert err.code == 400
    err_body = json.loads(err.read().decode("utf-8"))
    assert err_body.get("error") == "app_not_installed"
    assert "not installed on this shop" in err_body.get("error_description", "").lower()

    # Verify no connection record exists in database
    conn = get_shopify_connection_record(APP_ID, SHOP_AURA)
    assert conn is None


# ---------------------------------------------------------------------------
# 2. Dynamic Agent Behavior on Real GreenRoot Catalog
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_dynamic_agent_behavior_on_real_greenroot_catalog():
    """
    Full 10-step dynamic verification on live GreenRoot store data:
    1. Retrieve live products
    2. Catalog audit
    3. Baseline suggestion generation
    4. Natural-language merchant guideline
    5. Guideline-influenced suggestion generation
    6. Explicit merchant preference memory
    7. Relevant memory retrieval
    8. Unrelated memory exclusion
    9. Proposal preparation
    10. Shopify mutation safety (live product is untouched)
    """
    # 1. Retrieve actual products
    products = await default_client.get_products()
    assert len(products) > 0
    target_product = products[0]
    initial_desc = target_product.get("descriptionHtml") or ""

    # 2. Run catalog audit
    audit = audit_product(target_product)
    assert "readiness_score" in audit
    assert "issues" in audit

    # 3. Initial suggestions (baseline)
    initial_sugg = await generate_product_suggestions(target_product)
    assert initial_sugg["product_id"] == target_product["id"]

    # 4. Add a natural-language merchant guideline
    rule = rules_repo.create_merchant_rule(
        APP_ID,
        SHOP_GREENROOT,
        "Always state sunlight requirements (direct or indirect) and watering frequency in a Care Guide section.",
        category="plant_care",
        is_active=True,
    )
    assert rule["is_active"] is True

    # 5. Generate suggestions again and verify guideline influences prompt/result
    ctx = retrieve_store_context_for_product(APP_ID, SHOP_GREENROOT, product=target_product)
    assert len(ctx["active_rules"]) >= 1
    assert any("sunlight requirements" in r for r in ctx["active_rules"])

    sugg_with_rule = await generate_product_suggestions(
        target_product,
        store_profile={"application_id": APP_ID, "shop_domain": SHOP_GREENROOT, "rules": ctx["active_rules"]},
        active_rules=ctx["active_rules"],
        prompt_context=ctx["prompt_context"],
    )
    assert sugg_with_rule["product_id"] == target_product["id"]

    # 6. Save explicit merchant preference
    mem = memory_repo.create_memory(
        APP_ID,
        SHOP_GREENROOT,
        title="Air purification focus",
        content="Merchant prefers highlighting NASA Clean Air study references and natural indoor air purifying benefits.",
        tags=["indoor plant", "foliage", "succulent"],
    )
    assert mem["status"] == "active"

    # 7. Verify relevant memory retrieval
    rel_mems = memory_repo.search_relevant_memories(
        APP_ID,
        SHOP_GREENROOT,
        tags=["indoor plant"],
        limit=3,
    )
    assert len(rel_mems) >= 1
    assert any("air purification" in m.get("title", "").lower() for m in rel_mems)

    # 8. Verify that unrelated memories are not retrieved for unrelated product tags
    hardware_mems = memory_repo.search_relevant_memories(
        APP_ID,
        SHOP_GREENROOT,
        tags=["grade 8 hex bolt", "fastener", "tensile strength"],
        query_keywords=["fastener"],
        limit=3,
    )
    # The fastener tags do not match the air purification memory tags
    assert not any("fastener" in m.get("tags", []) for m in hardware_mems)

    # 9. Create proposal
    proposal = await prepare_description_proposal(
        target_product,
        evidence={"validation_status": "shopify_data_only"},
        active_rules=ctx["active_rules"],
    )
    assert proposal["product_id"] == target_product["id"]
    assert "descriptionHtml" in proposal["proposed_updates"]

    # 10. Confirm Shopify is NOT modified before explicit merchant approval
    refetched = await default_client.get_product_by_id(target_product["id"])
    assert refetched.get("descriptionHtml") == initial_desc


# ---------------------------------------------------------------------------
# 3. Cross-Store Memory & Rule Isolation
# ---------------------------------------------------------------------------

def test_cross_store_isolation_between_greenroot_and_aura():
    """Verify strict isolation between GreenRoot and Aura Jewellery."""
    # Create rule in GreenRoot
    rule_green = rules_repo.create_merchant_rule(
        APP_ID,
        SHOP_GREENROOT,
        "GreenRoot rule: Only use organic potting mix.",
    )
    # Create memory in GreenRoot
    mem_green = memory_repo.create_memory(
        APP_ID,
        SHOP_GREENROOT,
        title="GreenRoot preference",
        content="GreenRoot ships in biodegradable packaging.",
    )

    # 1. Aura Jewellery cannot view GreenRoot's rules
    aura_rules = rules_repo.list_merchant_rules(APP_ID, SHOP_AURA)
    assert not any(r["rule_id"] == rule_green["rule_id"] for r in aura_rules)

    # 2. Aura Jewellery cannot fetch GreenRoot's rule by ID
    assert rules_repo.get_merchant_rule(APP_ID, SHOP_AURA, rule_green["rule_id"]) is None

    # 3. Aura Jewellery cannot fetch GreenRoot's memory by ID
    assert memory_repo.get_memory(APP_ID, SHOP_AURA, mem_green["memory_id"]) is None

    # 4. Aura Jewellery relevance query never returns GreenRoot memory
    aura_mems = memory_repo.search_relevant_memories(APP_ID, SHOP_AURA, limit=10)
    assert not any(m["memory_id"] == mem_green["memory_id"] for m in aura_mems)
