"""Tests for Product All-Issues and Bulk All-Issues report functionality.

Covers:
- Deterministic 7-field Python issue auditing (Missing vs Weak vs Complete)
- Gemini recommendations & deterministic fallback resilience
- Markdown table formatting for individual and bulk reports
- POST /api/v1/report/product endpoint
- POST /api/v1/report/bulk endpoint
- Partial bulk failures and error handling
"""

import pytest
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient

from app.main import app
from app.integrations.auth import authenticate_application
from app.api.v1.agent_chat_dependencies import catalog_read_context
from app.integrations.merchant_context import StoreContext
from app.agent.audit import audit_product_issues
import app.agent.gemini_fix as gemini_fix
from app.agent.report import format_individual_report, format_bulk_report

# Shared dependency key
CATALOG_READ_DEP = catalog_read_context

SAMPLE_COMPLETE_PRODUCT = {
    "id": "gid://shopify/Product/1001",
    "title": "Eco-Friendly Ceramic Plant Pot",
    "descriptionHtml": (
        "<p>A beautiful handcrafted ceramic planter designed for indoor plants, succulents, "
        "and herbs with optimal drainage and durability. Made from premium glazed stoneware clay, "
        "this pot regulates soil moisture to prevent root rot while adding an elegant, timeless "
        "aesthetic to your home office, living room windowsill, or tabletop garden display.</p>"
    ),
    "vendor": "GreenRoot",
    "productType": "Planter",
    "tags": ["ceramic", "indoor planter", "handmade", "pottery"],
    "seo": {
        "title": "Ceramic Plant Pot | Handcrafted Indoor Planter",
        "description": "Discover our handcrafted ceramic plant pot designed for indoor succulents and herbs. Premium quality with built-in drainage.",
    },
    "images": {
        "nodes": [
            {"id": "img1", "url": "https://cdn.shopify.com/img1.jpg", "altText": "Front view of ceramic plant pot"},
            {"id": "img2", "url": "https://cdn.shopify.com/img2.jpg", "altText": "Side view showing glaze finish"},
        ]
    },
    "featuredImage": {"url": "https://cdn.shopify.com/img1.jpg"},
    "variants": {"nodes": [{"id": "v1", "price": "24.99", "sku": "POT-001"}]},
}

SAMPLE_INCOMPLETE_PRODUCT_A = {
    "id": "gid://shopify/Product/1002",
    "title": "Minimalist Wooden Desk Lamp",
    "descriptionHtml": "",  # Missing description
    "vendor": "Lumina",
    "productType": "Lighting",
    "tags": ["lighting", "desk lamp"],
    "seo": {
        "title": "",  # Missing SEO title
        "description": "",  # Missing SEO meta description
    },
    "images": {"nodes": []},  # Missing images
    "featuredImage": None,
    "variants": {"nodes": [{"id": "v2", "price": "49.99"}]},
}

SAMPLE_INCOMPLETE_PRODUCT_B = {
    "id": "gid://shopify/Product/1003",
    "title": "New Product",  # Weak title (generic placeholder)
    "descriptionHtml": "<p>Good product best quality.</p>",  # Weak description (<15 words & generic)
    "vendor": "Artisans",
    "productType": "Home",
    "tags": [],  # Missing tags
    "seo": {
        "title": "Short",  # Weak SEO title (<15 chars)
        "description": "Brief description here.",  # Weak meta description (<50 chars)
    },
    "images": {
        "nodes": [
            {"id": "img3", "url": "https://cdn.shopify.com/img3.jpg", "altText": ""},  # Missing alt text
        ]
    },
    "featuredImage": {"url": "https://cdn.shopify.com/img3.jpg"},
    "variants": {"nodes": [{"id": "v3", "price": "19.99"}]},
}


@pytest.fixture
def client():
    return TestClient(app)


def test_audit_product_issues_complete():
    """Verify complete product produces 0 confirmed issues and OK table columns."""
    result = audit_product_issues(SAMPLE_COMPLETE_PRODUCT)
    assert result["is_complete"] is True
    assert len(result["confirmed_issues"]) == 0
    assert result["table_columns"]["title"] == "OK"
    assert result["table_columns"]["description"] == "OK"
    assert result["table_columns"]["seo"] == "OK"
    assert result["table_columns"]["tags"] == "OK"
    assert result["table_columns"]["images"] == "OK"


def test_audit_product_issues_missing():
    """Verify missing fields are properly identified with status Missing."""
    result = audit_product_issues(SAMPLE_INCOMPLETE_PRODUCT_A)
    assert result["is_complete"] is False
    fields = result["fields"]

    assert fields["description"]["status"] == "Missing"
    assert fields["seo_title"]["status"] == "Missing"
    assert fields["seo_description"]["status"] == "Missing"
    assert fields["images"]["status"] == "Missing"
    assert fields["image_alt_text"]["status"] == "Missing"

    # Bulk table columns
    cols = result["table_columns"]
    assert cols["description"] == "Missing"
    assert cols["seo"] == "Missing"
    assert cols["images"] == "Missing"


def test_audit_product_issues_weak():
    """Verify weak fields are properly distinguished from missing fields."""
    result = audit_product_issues(SAMPLE_INCOMPLETE_PRODUCT_B)
    assert result["is_complete"] is False
    fields = result["fields"]

    assert fields["title"]["status"] == "Weak"
    assert fields["description"]["status"] == "Weak"
    assert fields["seo_title"]["status"] == "Weak"
    assert fields["seo_description"]["status"] == "Weak"
    assert fields["tags"]["status"] == "Missing"
    assert fields["images"]["status"] == "Complete"
    assert fields["image_alt_text"]["status"] == "Weak"

    cols = result["table_columns"]
    assert cols["title"] == "Weak"
    assert cols["description"] == "Weak"
    assert cols["seo"] == "Weak"
    assert cols["images"] == "Missing Alt"


def test_individual_report_markdown_complete():
    """Verify individual report markdown for a complete product."""
    audit_res = audit_product_issues(SAMPLE_COMPLETE_PRODUCT)
    markdown = format_individual_report(audit_res, [])

    assert "**Product: Eco-Friendly Ceramic Plant Pot**" in markdown
    assert "| Title | Complete |" in markdown
    assert "| Description | Complete |" in markdown
    assert "| SEO Title | Complete |" in markdown
    assert "| Meta Description | Complete |" in markdown
    assert "| Tags | Complete |" in markdown
    assert "| Images | Complete |" in markdown
    assert "| Image Alt Text | Complete |" in markdown
    assert "The product is complete." in markdown


def test_individual_report_markdown_issues():
    """Verify individual report markdown with confirmed issues."""
    audit_res = audit_product_issues(SAMPLE_INCOMPLETE_PRODUCT_A)
    recs = [
        {"field": "Description", "current_problem": "Description is missing.", "recommended_improvement": "Draft comprehensive copy."},
        {"field": "SEO Title", "current_problem": "SEO title is missing.", "recommended_improvement": "Add 45-character SEO title."},
    ]
    markdown = format_individual_report(audit_res, recs)

    assert "**Product: Minimalist Wooden Desk Lamp**" in markdown
    assert "| Description | Issue | Description is missing. |" in markdown
    assert "| SEO Title | Issue | SEO title is missing. |" in markdown
    assert "**Gemini Recommendations**" in markdown
    assert "Draft comprehensive copy." in markdown


def test_bulk_report_markdown_structure():
    """Verify bulk report markdown contains both tables and the summary."""
    audit_a = audit_product_issues(SAMPLE_INCOMPLETE_PRODUCT_A)
    audit_b = audit_product_issues(SAMPLE_INCOMPLETE_PRODUCT_B)

    recs = [
        {"product": "Minimalist Wooden Desk Lamp", "field": "Description", "current_problem": "Missing", "recommended_improvement": "Generate a detailed product-specific description"},
        {"product": "Minimalist Wooden Desk Lamp", "field": "SEO", "current_problem": "Missing", "recommended_improvement": "Generate an SEO title and meta description"},
        {"product": "New Product", "field": "Tags", "current_problem": "Insufficient", "recommended_improvement": "Recommend relevant product tags"},
    ]

    report = format_bulk_report([audit_a, audit_b], recs)

    assert "### Bulk All-Issues Report (2 Incomplete Products)" in report
    assert "| Product | Title | Description | SEO | Tags | Images | Score |" in report
    assert "| Minimalist Wooden Desk Lamp | OK | Missing | Missing |" in report
    assert "| New Product | Weak | Weak | Weak |" in report
    assert "**AI Recommended Improvements**" in report
    assert "| Product | Field | Current Problem | Recommended Improvement |" in report
    assert "**Common Issues Summary:**" in report
    assert "**Description**:" in report


def test_gemini_fallback_on_error(monkeypatch):
    """Verify that if Gemini API raises an exception, deterministic fallback recommendations are provided."""
    import asyncio
    audit_res = audit_product_issues(SAMPLE_INCOMPLETE_PRODUCT_A)
    confirmed = audit_res["confirmed_issues"]

    async def fake_fail(prompt):
        raise RuntimeError("Gemini API connection error")

    monkeypatch.setattr(gemini_fix, "generate_gemini_text", fake_fail)
    recs = asyncio.run(gemini_fix.get_individual_product_recommendations(SAMPLE_INCOMPLETE_PRODUCT_A, confirmed))
    assert len(recs) == len(confirmed)
    for r in recs:
        assert r["recommended_improvement"]
        assert len(r["recommended_improvement"]) > 10


def test_product_report_endpoint_success(client, monkeypatch):
    """Test POST /api/v1/report/product endpoint with mock shopify client."""
    mock_client = AsyncMock()
    mock_client.get_product_by_id = AsyncMock(return_value=SAMPLE_INCOMPLETE_PRODUCT_A)

    fake_context = StoreContext(
        application_id="report-test-app",
        shop_domain="test.myshopify.com",
        shopify_client=mock_client,
        connection={"shop_domain": "test.myshopify.com", "is_active": True},
    )
    app.dependency_overrides[CATALOG_READ_DEP] = lambda: fake_context

    async def fake_fail(prompt):
        raise RuntimeError("API offline")

    monkeypatch.setattr(gemini_fix, "generate_gemini_text", fake_fail)

    try:
        response = client.post("/api/v1/report/product", json={"product_id": "gid://shopify/Product/1002"})
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["product_title"] == "Minimalist Wooden Desk Lamp"
        assert "report_markdown" in data
        assert "| Description | Issue |" in data["report_markdown"]
        assert len(data["recommendations"]) > 0
    finally:
        app.dependency_overrides.pop(CATALOG_READ_DEP, None)


def test_product_report_endpoint_not_found(client):
    """Test POST /api/v1/report/product when product is not found."""
    mock_client = AsyncMock()
    mock_client.get_product_by_id = AsyncMock(side_effect=ValueError("Shopify product not found"))

    fake_context = StoreContext(
        application_id="report-test-app",
        shop_domain="test.myshopify.com",
        shopify_client=mock_client,
        connection={"shop_domain": "test.myshopify.com", "is_active": True},
    )
    app.dependency_overrides[CATALOG_READ_DEP] = lambda: fake_context

    try:
        response = client.post("/api/v1/report/product", json={"product_id": "gid://shopify/Product/9999"})
        assert response.status_code == 404
    finally:
        app.dependency_overrides.pop(CATALOG_READ_DEP, None)


def test_bulk_report_endpoint_success(client, monkeypatch):
    """Test POST /api/v1/report/bulk endpoint with multiple products."""
    mock_client = AsyncMock()
    async def get_by_id(pid):
        if "1002" in pid:
            return SAMPLE_INCOMPLETE_PRODUCT_A
        return SAMPLE_INCOMPLETE_PRODUCT_B
    mock_client.get_product_by_id = AsyncMock(side_effect=get_by_id)

    fake_context = StoreContext(
        application_id="report-test-app",
        shop_domain="test.myshopify.com",
        shopify_client=mock_client,
        connection={"shop_domain": "test.myshopify.com", "is_active": True},
    )
    app.dependency_overrides[CATALOG_READ_DEP] = lambda: fake_context

    async def fake_fail(prompt):
        raise RuntimeError("API offline")

    monkeypatch.setattr(gemini_fix, "generate_gemini_text", fake_fail)

    try:
        response = client.post(
            "/api/v1/report/bulk",
            json={"product_ids": ["gid://shopify/Product/1002", "gid://shopify/Product/1003"]},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["products_audited"] == 2
        assert "average_readiness_score" in data
        assert isinstance(data["average_readiness_score"], (int, float))
        assert "### Bulk All-Issues Report (2 Incomplete Products)" in data["report_markdown"]
        assert "**AI Recommended Improvements**" in data["report_markdown"]
    finally:
        app.dependency_overrides.pop(CATALOG_READ_DEP, None)


def test_bulk_report_endpoint_partial_failure(client, monkeypatch):
    """Test POST /api/v1/report/bulk when one product fails to fetch."""
    mock_client = AsyncMock()
    async def get_by_id(pid):
        if "1002" in pid:
            return SAMPLE_INCOMPLETE_PRODUCT_A
        raise RuntimeError("Shopify API 500 internal error")
    mock_client.get_product_by_id = AsyncMock(side_effect=get_by_id)

    fake_context = StoreContext(
        application_id="report-test-app",
        shop_domain="test.myshopify.com",
        shopify_client=mock_client,
        connection={"shop_domain": "test.myshopify.com", "is_active": True},
    )
    app.dependency_overrides[CATALOG_READ_DEP] = lambda: fake_context

    async def fake_fail(prompt):
        raise RuntimeError("API offline")

    monkeypatch.setattr(gemini_fix, "generate_gemini_text", fake_fail)

    try:
        response = client.post(
            "/api/v1/report/bulk",
            json={"product_ids": ["gid://shopify/Product/1002", "gid://shopify/Product/9999"]},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["products_audited"] == 2
        assert len(data["failed_products"]) == 1
        assert "Minimalist Wooden Desk Lamp" in data["report_markdown"]
    finally:
        app.dependency_overrides.pop(CATALOG_READ_DEP, None)


def test_bulk_report_empty_product_ids(client):
    """Test POST /api/v1/report/bulk with empty product_ids returns 400."""
    fake_context = StoreContext(
        application_id="report-test-app",
        shop_domain="test.myshopify.com",
        shopify_client=AsyncMock(),
        connection={"shop_domain": "test.myshopify.com", "is_active": True},
    )
    app.dependency_overrides[CATALOG_READ_DEP] = lambda: fake_context
    try:
        response = client.post("/api/v1/report/bulk", json={"product_ids": []})
        assert response.status_code == 400
    finally:
        app.dependency_overrides.pop(CATALOG_READ_DEP, None)
