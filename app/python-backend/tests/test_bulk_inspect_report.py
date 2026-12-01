"""Comprehensive tests for POST /api/v1/report/bulk endpoint.

Covers:
1. Multiple incomplete products with various issues
2. All-passed complete products (100% readiness)
3. Empty product_ids list (returns 400 Bad Request)
4. Invalid / not found product ID (skipped/handled gracefully)
5. Shopify failure (graceful error capture in failed_products)
6. Gemini unavailable fallback (recommendations_available: false or fallback text, never fails report)
7. Verification that report/bulk endpoint is STRICTLY READ-ONLY (never creates a proposal or calls mutations)
"""

import pytest
from unittest.mock import AsyncMock, patch
from fastapi.testclient import TestClient

from app.main import app
from app.api.v1.agent_chat_dependencies import catalog_read_context
from app.integrations.merchant_context import StoreContext
from app.agent.audit import audit_product_issues
from app.agent.report import aggregate_bulk_report

CATALOG_READ_DEP = catalog_read_context

SAMPLE_COMPLETE_PRODUCT = {
    "id": "gid://shopify/Product/1001",
    "title": "Eco-Friendly Ceramic Plant Pot",
    "descriptionHtml": (
        "<p>A beautiful handcrafted ceramic planter designed for indoor plants, succulents, "
        "and herbs with optimal drainage and durability. Made from premium glazed stoneware clay, "
        "this pot regulates soil moisture to prevent root rot while adding an elegant aesthetic.</p>"
    ),
    "vendor": "GreenRoot",
    "productType": "Planter",
    "tags": ["ceramic", "indoor planter", "handmade", "pottery"],
    "seo": {
        "title": "Ceramic Plant Pot | Handcrafted Indoor Planter",
        "description": "Discover our handcrafted ceramic plant pot designed for indoor succulents and herbs. Premium quality.",
    },
    "images": {
        "nodes": [
            {"id": "img1", "url": "https://cdn.shopify.com/img1.jpg", "altText": "Front view of ceramic plant pot"},
        ]
    },
    "featuredImage": {"url": "https://cdn.shopify.com/img1.jpg"},
}

SAMPLE_INCOMPLETE_PRODUCT_1 = {
    "id": "gid://shopify/Product/1002",
    "title": "Jade Plant - Small",
    "descriptionHtml": "",  # Missing description
    "vendor": "GreenRoot",
    "productType": "Succulent",
    "tags": [],  # Missing tags
    "seo": {
        "title": "",
        "description": "",
    },
    "images": {"nodes": []},
    "featuredImage": None,
}

SAMPLE_INCOMPLETE_PRODUCT_2 = {
    "id": "gid://shopify/Product/1003",
    "title": "Monstera Deliciosa",
    "descriptionHtml": "<p>A plant.</p>",  # Weak description
    "vendor": "GreenRoot",
    "productType": "Indoor Plant",
    "tags": ["plants"],
    "seo": {
        "title": "Monstera",
        "description": "",  # Missing meta description
    },
    "images": {
        "nodes": [
            {"id": "img2", "url": "https://cdn.shopify.com/img2.jpg", "altText": ""},  # Missing alt text
        ]
    },
    "featuredImage": {"url": "https://cdn.shopify.com/img2.jpg"},
}


@pytest.fixture
def client():
    return TestClient(app)


def test_aggregate_bulk_report_deterministic():
    """Verify aggregate_bulk_report produces exact schema without AI."""
    audit1 = audit_product_issues(SAMPLE_INCOMPLETE_PRODUCT_1)
    audit2 = audit_product_issues(SAMPLE_INCOMPLETE_PRODUCT_2)

    res = aggregate_bulk_report([audit1, audit2])

    assert res["type"] == "bulk_inspection_report"
    assert res["status"] == "completed"
    assert res["audit_scope"]["audited_count"] == 2
    assert res["issues_found"] > 0
    assert 0 <= res["avg_readiness_score"] <= 100
    assert len(res["categories"]) == 6
    assert len(res["products"]) == 2
    assert len(res["available_actions"]) > 0

    # Ensure sorted by score ascending
    assert res["products"][0]["score"] <= res["products"][1]["score"]


def test_aggregate_bulk_report_all_complete():
    """Verify report when all products pass commerce readiness standards."""
    audit = audit_product_issues(SAMPLE_COMPLETE_PRODUCT)
    res = aggregate_bulk_report([audit])

    assert res["issues_found"] == 0
    assert res["avg_readiness_score"] >= 80
    for cat in res["categories"]:
        assert cat["status"] == "passed"
        assert cat["affected_count"] == 0
        assert cat["recommended_action"] == "No action needed."


def test_bulk_report_endpoint_incomplete_products(client, monkeypatch):
    """Test POST /api/v1/report/bulk with multiple incomplete products."""
    mock_client = AsyncMock()
    async def get_by_id(pid):
        if "1002" in pid:
            return SAMPLE_INCOMPLETE_PRODUCT_1
        return SAMPLE_INCOMPLETE_PRODUCT_2
    mock_client.get_product_by_id = AsyncMock(side_effect=get_by_id)

    fake_context = StoreContext(
        application_id="test-app",
        shop_domain="test.myshopify.com",
        shopify_client=mock_client,
        connection={"shop_domain": "test.myshopify.com", "is_active": True},
    )
    app.dependency_overrides[CATALOG_READ_DEP] = lambda: fake_context

    # Ensure fallback works even if Gemini is disabled
    async def fake_gemini(prompt):
        raise RuntimeError("Gemini offline in test")
    monkeypatch.setattr("app.agent.gemini_fix.generate_gemini_text", fake_gemini)

    try:
        response = client.post(
            "/api/v1/report/bulk",
            json={"product_ids": ["gid://shopify/Product/1002", "gid://shopify/Product/1003"]},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["type"] == "bulk_inspection_report"
        assert data["status"] == "completed"
        assert data["audit_scope"]["audited_count"] == 2
        assert data["issues_found"] > 0
        assert isinstance(data["categories"], list)
        assert len(data["categories"]) == 6
        assert len(data["products"]) == 2
        assert any(a["id"] == "fix_all_bulk_issues" for a in data["available_actions"])
    finally:
        app.dependency_overrides.pop(CATALOG_READ_DEP, None)


def test_bulk_report_endpoint_empty_product_ids(client):
    """Test POST /api/v1/report/bulk with empty list returns 400 Bad Request."""
    fake_context = StoreContext(
        application_id="test-app",
        shop_domain="test.myshopify.com",
        shopify_client=AsyncMock(),
        connection={"shop_domain": "test.myshopify.com", "is_active": True},
    )
    app.dependency_overrides[CATALOG_READ_DEP] = lambda: fake_context

    try:
        response = client.post("/api/v1/report/bulk", json={"product_ids": []})
        assert response.status_code == 400
        assert "cannot be empty" in response.json()["detail"]
    finally:
        app.dependency_overrides.pop(CATALOG_READ_DEP, None)


def test_bulk_report_endpoint_shopify_failure(client, monkeypatch):
    """Test POST /api/v1/report/bulk handles Shopify API failure gracefully in failed_products."""
    mock_client = AsyncMock()
    async def get_by_id(pid):
        if "1002" in pid:
            return SAMPLE_INCOMPLETE_PRODUCT_1
        raise RuntimeError("Shopify 500 error: service unavailable")
    mock_client.get_product_by_id = AsyncMock(side_effect=get_by_id)

    fake_context = StoreContext(
        application_id="test-app",
        shop_domain="test.myshopify.com",
        shopify_client=mock_client,
        connection={"shop_domain": "test.myshopify.com", "is_active": True},
    )
    app.dependency_overrides[CATALOG_READ_DEP] = lambda: fake_context

    async def fake_gemini(prompt):
        raise RuntimeError("Gemini offline in test")
    monkeypatch.setattr("app.agent.gemini_fix.generate_gemini_text", fake_gemini)

    try:
        response = client.post(
            "/api/v1/report/bulk",
            json={"product_ids": ["gid://shopify/Product/1002", "gid://shopify/Product/9999"]},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["type"] == "bulk_inspection_report"
        assert len(data["failed_products"]) == 1
        assert data["failed_products"][0]["product_id"] == "gid://shopify/Product/9999"
        assert "Shopify 500" in data["failed_products"][0]["error"]
    finally:
        app.dependency_overrides.pop(CATALOG_READ_DEP, None)


def test_bulk_report_is_strictly_read_only(client, monkeypatch):
    """Verify POST /api/v1/report/bulk never touches proposal_collection or Shopify mutations."""
    mock_client = AsyncMock()
    mock_client.get_product_by_id = AsyncMock(return_value=SAMPLE_INCOMPLETE_PRODUCT_1)
    # Ensure no mutation methods are called
    mock_client.update_product = AsyncMock()
    mock_client.create_product = AsyncMock()

    fake_context = StoreContext(
        application_id="test-app",
        shop_domain="test.myshopify.com",
        shopify_client=mock_client,
        connection={"shop_domain": "test.myshopify.com", "is_active": True},
    )
    app.dependency_overrides[CATALOG_READ_DEP] = lambda: fake_context

    with patch("app.db.mongodb.proposal_collection.insert_one") as mock_insert, \
         patch("app.db.mongodb.proposal_collection.update_one") as mock_update, \
         patch("app.agent.gemini_fix.generate_gemini_text", side_effect=RuntimeError("offline")):
        try:
            response = client.post(
                "/api/v1/report/bulk",
                json={"product_ids": ["gid://shopify/Product/1002"]},
            )
            assert response.status_code == 200
            # Ensure proposals were NOT created or modified in DB
            assert mock_insert.call_count == 0
            assert mock_update.call_count == 0
            # Ensure no mutations called on Shopify
            assert mock_client.update_product.call_count == 0
            assert mock_client.create_product.call_count == 0
        finally:
            app.dependency_overrides.pop(CATALOG_READ_DEP, None)
