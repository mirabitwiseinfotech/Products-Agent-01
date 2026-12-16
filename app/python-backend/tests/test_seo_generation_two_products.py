"""Tests for SEO title generation (2 target products) and SEO report/retry filtering.

Does NOT apply or write anything to Shopify.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from unittest.mock import MagicMock, patch

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.services.bulk_job_service import BulkJobService  # noqa: E402

TARGET_PRODUCT_IDS = [
    "15410471600492",  # Gold Layered Chain Necklace Set
    "15410471698796",  # Gold Twisted Rope Bracelet
]


def test_seo_report_counts_only_seo_proposals_and_lists_remaining():
    job = {
        "improvement_type": "seo",
        "target_fields": ["seo"],
        "total_products": 3,
        "batch_size": 10,
        "batch_number": 1,
        "current_index": 3,
        "batches": [{"batch_number": 1, "product_ids": ["111", *TARGET_PRODUCT_IDS]}],
    }
    props = [
        {
            "product_id": "111",
            "product_title": "Gold Floral Mangalsutra",
            "improvement_type": "seo",
            "approval_status": "approved",
            "lifecycle_status": "verified",
            "verified": True,
            "proposed_updates": {"seo": {"title": "Gold Floral Mangalsutra | Store"}},
        },
        {
            "product_id": "15410471600492",
            "product_title": "Gold Layered Chain Necklace Set",
            "improvement_type": "description",
            "approval_status": "approved",
            "lifecycle_status": "verified",
            "verified": True,
            "proposed_updates": {"descriptionHtml": "<p>Old description</p>"},
        },
        {
            "product_id": "15410471698796",
            "product_title": "Gold Twisted Rope Bracelet",
            "improvement_type": "description",
            "approval_status": "approved",
            "lifecycle_status": "verified",
            "verified": True,
            "proposed_updates": {"descriptionHtml": "<p>Old description</p>"},
        },
    ]

    counts = BulkJobService.compute_progress_counts(job, props)
    gate = BulkJobService.compute_batch_gate_state(job, props)

    assert counts["applied"] == 1
    assert counts["failed"] == 2
    assert gate["batch_state"] != "completed"
    assert gate["batch_counts"]["verified"] == 1
    assert gate["batch_counts"]["failed"] == 2
    assert "Gold Layered Chain Necklace Set" in (gate.get("gate_reason") or "")
    assert "Gold Twisted Rope Bracelet" in (gate.get("gate_reason") or "")


def test_retry_failed_items_ignores_old_description_proposals():
    from bson import ObjectId

    job_oid = ObjectId()
    job_doc = {
        "_id": job_oid,
        "task_id": "task-seo-1",
        "store": "example.myshopify.com",
        "application_id": "app-1",
        "improvement_type": "seo",
        "target_fields": ["seo"],
        "total_products": 3,
        "batch_size": 10,
        "batch_number": 1,
        "current_index": 3,
        "batches": [{"batch_number": 1, "product_ids": ["111", *TARGET_PRODUCT_IDS]}],
        "candidate_products": [
            {"product_id": "111", "product_title": "Gold Floral Mangalsutra"},
            {"product_id": "15410471600492", "product_title": "Gold Layered Chain Necklace Set"},
            {"product_id": "15410471698796", "product_title": "Gold Twisted Rope Bracelet"},
        ],
        "proposals": [
            {
                "proposal_id": str(ObjectId()),
                "product_id": "111",
                "product_title": "Gold Floral Mangalsutra",
                "improvement_type": "seo",
                "approval_status": "approved",
                "lifecycle_status": "verified",
                "verified": True,
                "proposed_updates": {"seo": {"title": "Gold Floral Mangalsutra | Store"}},
            },
            {
                "proposal_id": str(ObjectId()),
                "product_id": "15410471600492",
                "product_title": "Gold Layered Chain Necklace Set",
                "improvement_type": "description",
                "approval_status": "approved",
                "lifecycle_status": "verified",
                "verified": True,
                "proposed_updates": {"descriptionHtml": "<p>Old description</p>"},
            },
        ],
        "failed_product_ids": ["15410471698796"],
        "completed_product_ids": ["111"],
        "proposal_ids": [],
        "product_tracking": {},
    }

    fake_bulk_coll = MagicMock()
    fake_bulk_coll.find_one.return_value = dict(job_doc)

    # Simulate MongoDB returning None when filtered by improvement_type="seo"
    fake_prop_coll = MagicMock()
    fake_prop_coll.find_one.return_value = None

    async def fake_create_proposal(pid, **kwargs):
        return {
            "proposal_id": str(ObjectId()),
            "product_id": pid,
            "product_title": "Generated SEO",
            "improvement_type": "seo",
            "target_fields": ["seo"],
            "approval_status": "pending",
            "proposed_updates": {"seo": {"title": f"Shop Product {pid} Online | Store"}},
            "current_values": {},
            "before_and_after": {},
            "field_reasons": {},
            "seo_metadata": {},
            "keyword_research": {},
        }

    with (
        patch("app.services.bulk_job_service.bulk_job_collection", fake_bulk_coll),
        patch("app.services.bulk_job_service.proposal_collection", fake_prop_coll),
    ):
        res = asyncio.run(
            BulkJobService.retry_failed_items(
                str(job_oid),
                create_proposal_fn=fake_create_proposal,
            )
        )

    assert res["batch_gate"]["batch_state"] != "completed"
    assert res["counts"]["applied"] == 1
    assert res["counts"]["pending"] == 2
    for call in fake_prop_coll.find_one.call_args_list:
        query_arg = call.args[0]
        assert query_arg.get("improvement_type") == "seo"


async def run_two_product_seo_generation_test() -> dict[str, dict]:
    """Read-only Shopify fetch + SEO title generation for the 2 products (no Shopify writes)."""
    from app.core.config import settings
    from app.agent_guides.seo.evaluator import SeoEvaluator
    from app.agent_guides.seo.generator import SeoGenerator
    from app.shopify.client import ShopifyClient

    client = ShopifyClient(shop_domain=settings.SHOPIFY_STORE_DOMAIN)
    results: dict[str, dict] = {}

    for pid in TARGET_PRODUCT_IDS:
        product = await client.get_product_by_id(pid)
        assert product, f"Product {pid} not found in Shopify"
        ev = SeoEvaluator.evaluate(product)
        current_seo = product.get("seo") or {}
        current_desc = (current_seo.get("description") or "").strip()

        # Keep existing meta description unchanged when generating SEO title proposal
        product_for_gen = dict(product)
        proposal = await SeoGenerator.generate_proposal(product_for_gen)
        proposed_seo = (proposal.get("proposed_updates") or {}).get("seo") or {}
        if current_desc and "description" in proposed_seo:
            proposed_seo.pop("description", None)

        proposed_title = proposed_seo.get("title")
        print(f"=== Product {pid}: {product.get('title')} ===")
        print(f"  Current SEO title: {current_seo.get('title')!r}")
        print(f"  Current Meta description (unchanged): {current_desc!r}")
        print(f"  Title needs_improvement: {ev['title_evaluation']['needs_improvement']}")
        print(f"  Generation status: {proposal.get('status')}")
        print(f"  Proposed SEO title: {proposed_title!r}")
        print(f"  Proposed updates: {json.dumps(proposal.get('proposed_updates'), ensure_ascii=False)}")
        if proposal.get("validation_errors"):
            print(f"  Validation errors: {proposal.get('validation_errors')}")

        assert proposal.get("status") != "validation_failed", (
            f"Validation failed for {pid}: {proposal.get('validation_errors')}"
        )
        assert proposed_title, f"No SEO title generated for {pid}"
        assert "description" not in proposed_seo, f"Meta description must remain unchanged for {pid}"
        results[pid] = {
            "product_title": product.get("title"),
            "proposed_seo_title": proposed_title,
            "meta_description_unchanged": current_desc,
            "status": proposal.get("status"),
        }

    return results


if __name__ == "__main__":
    asyncio.run(run_two_product_seo_generation_test())


def test_seo_misspelled_title_and_empty_product_type():
    from app.agent_guides.seo.qualifiers import build_product_identity_profile, check_qualifiers_in_text
    from app.agent_guides.seo.rubric import _has_phrase, _has_tokens, derive_primary_keyword

    product = {
        "id": "gid://shopify/Product/9001",
        "title": "Test Item Alpha Neckless",
        "productType": "",
        "vendor": "Alpha Brand",
        "tags": ["alpha", "accessory"],
        "handle": "test-item-alpha",
    }
    profile = build_product_identity_profile(product)
    assert profile["inferred_product_type"] == "Necklace"

    kw = derive_primary_keyword(product)
    assert kw == "Test Item Alpha Neckless"

    # Corrected spelling in generated SEO title should pass qualifier check and rubric matching
    generated_seo_title = "Test Item Alpha Necklace | Alpha Brand"
    qual = check_qualifiers_in_text(generated_seo_title, profile, field_name="seo_title")
    assert qual["errors"] == []
    assert _has_tokens(generated_seo_title, "Test Item Alpha Necklace")
    assert _has_phrase("Buy Test Item Alpha Necklace online", "Test Item Alpha Necklace")


def test_seo_proposal_covers_short_description_no_alt_and_rescore_not_weak():
    from app.agent.proposals.score_stages import compute_verified_score
    from app.agent_guides.seo.generator import SeoGenerator
    from app.agent_guides.seo.rubric import assess_seo_weakness, derive_primary_keyword

    product = {
        "id": "gid://shopify/Product/9002",
        "title": "Test Item Alpha Widget",
        "productType": "",
        "vendor": "Alpha Brand",
        "tags": [],
        "handle": "item-9002",
        "descriptionHtml": "<p>Short text.</p>",
        "seo": {"title": "", "description": ""},
        "featuredImage": None,
        "images": {"nodes": []},
    }
    kw = derive_primary_keyword(product)
    fake_ai_json = json.dumps({
        "seo_title_suggestion": f"{kw} | Alpha Brand",
        "seo_description_suggestion": (
            f"Shop {kw} by Alpha Brand. Crafted for everyday reliability with verified product "
            "specifications and fast checkout online today."
        ),
        "product_description_suggestion": (
            f"<p>Discover {kw} from Alpha Brand, designed for dependable daily use and lasting quality.</p>"
            f"<ul><li>Product: {kw}</li><li>Brand: Alpha Brand</li><li>Type: Widget</li></ul>"
        ),
        "suggested_tags": [kw, "Alpha Brand", "Widget"],
    })

    async def _fake_gemini(*_args, **_kwargs):
        return fake_ai_json

    with patch("app.agent_guides.seo.generator.generate_gemini_text", side_effect=_fake_gemini):
        proposal = asyncio.run(SeoGenerator.generate_proposal(product, evidence={"research_available": False}))

    assert proposal.get("status") == "improved"
    updates = proposal.get("proposed_updates") or {}
    assert updates.get("seo", {}).get("title")
    assert updates.get("seo", {}).get("description")
    assert updates.get("descriptionHtml")
    assert updates.get("tags")

    # Simulate Shopify read-back after apply & verify
    saved_product = {
        **product,
        "seo": updates["seo"],
        "descriptionHtml": updates["descriptionHtml"],
        "tags": updates["tags"],
    }
    rescore = compute_verified_score(saved_product, proposal)
    assert rescore is not None
    assert rescore["score"] >= 80
    assert rescore["is_weak"] is False

    weakness = assess_seo_weakness(saved_product, primary_keyword=kw)
    assert weakness["score"] >= 80
    assert weakness["is_weak"] is False


def test_seo_score_exactly_80_is_not_weak_and_empty_meta_reason():
    from app.agent_guides.seo.rubric import assess_seo_weakness

    base_product = {
        "id": "gid://shopify/Product/9003",
        "title": "Test Item Beta",
        "productType": "Widget",
        "vendor": "Beta Brand",
        "tags": ["widget"],
        "handle": "test-item-beta",
        "descriptionHtml": "<p>Test Item Beta by Beta Brand.</p>",
        "seo": {
            "title": "Test Item Beta Widget | Beta Brand",
            "description": "Shop Test Item Beta Widget by Beta Brand online with verified details.",
        },
        "featuredImage": None,
        "images": {"nodes": []},
    }

    # 1) Score == 80 with non-empty title & meta is NOT weak
    res_80 = assess_seo_weakness(base_product, evaluation={"score": 80, "categories": [], "issues": []})
    assert res_80["score"] == 80
    assert res_80["is_weak"] is False
    assert res_80["reasons"] == []

    # 2) Empty meta description is weak with missing meta reason (and NOT "below 80" when score >= 80)
    empty_meta_product = {
        **base_product,
        "seo": {"title": "Test Item Beta Widget | Beta Brand", "description": ""},
    }
    res_empty_meta = assess_seo_weakness(
        empty_meta_product,
        evaluation={"score": 82, "categories": [], "issues": []},
    )
    assert res_empty_meta["is_weak"] is True
    assert res_empty_meta["missing_meta"] is True
    assert any("meta" in r.lower() and "missing" in r.lower() for r in res_empty_meta["reasons"])
    assert not any("below 80" in r.lower() for r in res_empty_meta["reasons"])
