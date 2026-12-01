"""
Focused tests for Centralized System Instructions, Intent Routing,
Bulk Workflow Stabilization, SEO/Title Validation, Audit Cache Invalidation,
MongoDB Indexes, Image Prompt History, and AI Provider Failover.
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from bson import ObjectId

from app.agent import planner, recommender, system_instructions
from app.agent.ai_providers.provider_config import ProviderConfig
from app.agent.ai_providers.provider_manager import ProviderManager
from app.agent.auditor import audit_product
from app.agent.intent_router import classify_message, classify_product_intent
from app.agent.proposals.executor import approve_description_proposal
from app.agent.proposals.verifier import invalidate_audit_cache_for_product
from app.agent.workflows.image_workflow import create_dedicated_image_proposal
from app.agent.workflows.merchant_request import run_merchant_request
from app.agent.workflows.proposal_approval import handle_pending_proposal
from app.agent_guides.seo.generator import SeoGenerator
from app.services.bulk_job_service import BulkJobService


# ---------------------------------------------------------------------------
# 1. Centralized System Instructions
# ---------------------------------------------------------------------------

def test_central_system_instructions_defines_identity_and_behaviour():
    assert "intelligent Shopify Product Growth Agent" in system_instructions.AGENT_IDENTITY
    for num in range(1, 11):
        assert f"{num}." in system_instructions.AGENT_BEHAVIOUR_RULES

    planner_prompt = system_instructions.build_planner_instructions([], "Audit my catalog")
    desc_prompt = system_instructions.build_description_instructions({"title": "Jade Plant"})
    seo_prompt = system_instructions.build_seo_instructions({"product_title": "Jade Plant"})
    title_prompt = system_instructions.build_title_instructions("jade plant", "GreenRoot", "Plant", [])
    research_prompt = system_instructions.build_research_instructions({"title": "Jade Plant"})
    val_prompt = system_instructions.build_evidence_validator_instructions(
        {"title": "Jade Plant"}, "summary", [], []
    )
    img_prompt = system_instructions.build_image_prompt_instructions(
        title="Jade Plant", product_type="Plant", category="Plants",
        vendor="GreenRoot", desc_excerpt="", tags=[], has_images=False,
    )
    vision_prompt = system_instructions.build_vision_inspector_instructions("Jade Plant")

    for prompt_text in (
        planner_prompt, desc_prompt, seo_prompt, title_prompt,
        research_prompt, val_prompt, img_prompt, vision_prompt,
    ):
        assert system_instructions.AGENT_IDENTITY in prompt_text


# ---------------------------------------------------------------------------
# 2-8, 11-12. Intent Routing & Workflow Dispatch
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "message, expected_intent",
    [
        ("Audit my catalog.", "catalog_audit"),
        ("How many products are in my store?", "catalog_product_count"),
        ("Show products with missing descriptions.", "catalog_issue_filter"),
        ("Show products with description issues.", "catalog_issue_filter"),
        ("Show me products with missing images.", "catalog_issue_filter"),
        ("Improve descriptions for all products with missing descriptions.", "catalog_improvement"),
        ("Improve descriptions for the 3 products with missing descriptions.", "catalog_improvement"),
        ("Improve SEO for all products with missing SEO.", "catalog_improvement"),
        ("Show pending proposals.", "pending_proposals_question"),
        ("What changes have already been approved?", "proposal_status_question"),
        ("What approved changes have been applied?", "proposal_status_question"),
    ],
)
def test_intent_routing_distinguishes_all_core_requests(message, expected_intent):
    assert classify_message(message) == expected_intent


def test_individual_product_description_and_seo_intent():
    msg = "Improve descriptions and SEO for Jade Plant."
    assert classify_message(msg) == "product_request"
    parsed = classify_product_intent(msg)
    assert parsed["action_type"] == "improve"
    assert parsed["improvement_type"] == "description_and_seo"
    assert parsed["target_fields"] == ["descriptionHtml", "seo"]


@pytest.mark.asyncio
async def test_approved_changes_question_does_not_search_shopify_and_lists_approved():
    saved_messages = []
    fake_prop_coll = MagicMock()
    approved_doc = {
        "_id": ObjectId(),
        "product_id": "gid://shopify/Product/101",
        "product_title": "Jade Plant - Small",
        "store": "demo-shop.myshopify.com",
        "application_id": "app_1",
        "approval_status": "approved",
        "verification_status": "verified",
        "proposed_updates": {"descriptionHtml": "<p>Natural succulent plant.</p>"},
        "target_fields": ["descriptionHtml"],
    }

    def find_side_effect(query):
        cursor = MagicMock()
        if "approved" in str(query):
            cursor.sort.return_value = cursor
            cursor.limit.return_value = [approved_doc]
        else:
            cursor.sort.return_value = cursor
            cursor.limit.return_value = []
        cursor.__iter__.return_value = iter(cursor.limit.return_value)
        return cursor

    fake_prop_coll.find.side_effect = find_side_effect
    search_spy = AsyncMock()

    res = await run_merchant_request(
        "What changes have already been approved?",
        conversation_id="conv_1",
        application_id="app_1",
        shop_domain="demo-shop.myshopify.com",
        proposal_collection=fake_prop_coll,
        validate_conversation_fn=lambda cid: None,
        classify_message_fn=classify_message,
        save_message_fn=lambda *a, **kw: saved_messages.append((a, kw)),
        create_conversation_fn=lambda: "conv_1",
        extract_product_limit_fn=lambda *a, **kw: 10,
        answer_catalog_suggestions_fn=AsyncMock(),
        is_selected_products_proposal_request_fn=lambda m: False,
        get_latest_task_fn=lambda cid: None,
        get_conversation_tasks_fn=lambda cid, limit=100: [],
        get_proposal_status_fn=AsyncMock(),
        get_proposal_details_fn=lambda *a, **kw: {},
        selected_candidates_from_suggestion_task_fn=lambda t: [],
        start_selected_products_proposal_workflow_fn=AsyncMock(),
        get_active_task_fn=lambda cid: None,
        task_result_fn=lambda t: (t or {}).get("result") or {},
        handle_active_task_fn=AsyncMock(),
        get_conversation_messages_fn=lambda cid, limit=10: [],
        understand_merchant_request_fn=AsyncMock(),
        normalize_message_fn=lambda m: m.lower().strip(),
        create_task_fn=lambda *a, **kw: "task_1",
        supersede_stale_research_task_fn=lambda *a: None,
        update_task_fn=lambda *a, **kw: None,
        audit_catalog_tool_fn=AsyncMock(),
        prioritize_description_products_fn=lambda r: r,
        inspect_product_tool_fn=AsyncMock(),
        get_suggestions_tool_fn=AsyncMock(),
        search_products_by_name_fn=search_spy,
        transition_task_fn=lambda *a, **kw: None,
        create_shopify_facts_proposal_fn=AsyncMock(),
    )

    search_spy.assert_not_called()
    assert res["status"] == "approved"
    assert res["result"]["task_type"] == "approved_changes_status"
    assert res["result"]["approved_count"] == 1
    assert "Jade Plant - Small" in res["result"]["message"]
    agent_saves = [kw for args, kw in saved_messages if len(args) >= 2 and args[1] == "agent"]
    assert len(agent_saves) == 1
    assert agent_saves[0]["data"]["task_type"] == "approved_changes_status"
    assert len(agent_saves[0]["data"]["approved_proposals"]) == 1
    row = agent_saves[0]["data"]["approved_proposals"][0]
    assert row["product_title"] == "Jade Plant - Small"
    assert row["updated_fields"] == ["descriptionHtml"]
    assert row["verified"] is True
    assert row["status_label"] == "Verified"
    assert row["shopify_result"] == "Successfully applied"
    assert "proposed_updates" not in row
    assert "updated_product" not in row


def _make_run_merchant_request_kwargs(fake_prop_coll, saved_messages):
    return dict(
        conversation_id="conv_1",
        application_id="app_1",
        shop_domain="demo-shop.myshopify.com",
        proposal_collection=fake_prop_coll,
        validate_conversation_fn=lambda cid: None,
        classify_message_fn=classify_message,
        save_message_fn=lambda *a, **kw: saved_messages.append((a, kw)),
        create_conversation_fn=lambda: "conv_1",
        extract_product_limit_fn=lambda *a, **kw: 10,
        answer_catalog_suggestions_fn=AsyncMock(),
        is_selected_products_proposal_request_fn=lambda m: False,
        get_latest_task_fn=lambda cid: None,
        get_conversation_tasks_fn=lambda cid, limit=100: [],
        get_proposal_status_fn=AsyncMock(),
        get_proposal_details_fn=lambda *a, **kw: {},
        selected_candidates_from_suggestion_task_fn=lambda t: [],
        start_selected_products_proposal_workflow_fn=AsyncMock(),
        get_active_task_fn=lambda cid: None,
        task_result_fn=lambda t: (t or {}).get("result") or {},
        handle_active_task_fn=AsyncMock(),
        get_conversation_messages_fn=lambda cid, limit=10: [],
        understand_merchant_request_fn=AsyncMock(),
        normalize_message_fn=lambda m: m.lower().strip(),
        create_task_fn=lambda *a, **kw: "task_1",
        supersede_stale_research_task_fn=lambda *a: None,
        update_task_fn=lambda *a, **kw: None,
        audit_catalog_tool_fn=AsyncMock(),
        prioritize_description_products_fn=lambda r: r,
        inspect_product_tool_fn=AsyncMock(),
        get_suggestions_tool_fn=AsyncMock(),
        search_products_by_name_fn=AsyncMock(),
        transition_task_fn=lambda *a, **kw: None,
        create_shopify_facts_proposal_fn=AsyncMock(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("approved_total", [1, 50, 65])
async def test_approved_changes_counts_accurate_across_1_50_and_over_50(approved_total):
    saved_messages = []
    now = datetime.now(timezone.utc)
    approved_docs = [
        {
            "_id": ObjectId(),
            "product_id": f"gid://shopify/Product/{1000 + idx}",
            "product_title": f"Plant {idx + 1}",
            "store": "demo-shop.myshopify.com",
            "application_id": "app_1",
            "approval_status": "approved",
            "lifecycle_status": "verified",
            "verification_result": "matched",
            "approved_at": now,
            "verified_at": now,
            "proposed_updates": {"seo": {"title": f"Plant {idx + 1}", "description": "Botanical plant."}},
            "updated_product": {"id": f"gid://shopify/Product/{1000 + idx}", "descriptionHtml": "<p>Large snapshot</p>"},
        }
        for idx in range(approved_total)
    ]
    pending_docs = [
        {
            "_id": ObjectId(),
            "product_id": f"gid://shopify/Product/{9000 + idx}",
            "product_title": f"Pending Plant {idx + 1}",
            "store": "demo-shop.myshopify.com",
            "application_id": "app_1",
            "approval_status": "pending",
        }
        for idx in range(55)
    ]

    class FakeCursor:
        def __init__(self, rows):
            self._rows = rows

        def sort(self, *_a, **_kw):
            return self

        def limit(self, n):
            return FakeCursor(self._rows[:n] if n and n > 0 else self._rows)

        def __iter__(self):
            return iter(self._rows)

    fake_prop_coll = MagicMock()
    fake_prop_coll.find.side_effect = lambda query: FakeCursor(
        pending_docs if "pending" in str(query) and "verification_failed" not in str(query) else approved_docs
    )

    res = await run_merchant_request(
        "What changes have already been approved?",
        **_make_run_merchant_request_kwargs(fake_prop_coll, saved_messages),
    )

    result = res["result"]
    assert result["approved_count"] == approved_total
    assert result["verified_count"] == approved_total
    assert result["pending_count"] == 55
    assert result["approval_summary"]["total_approved"] == approved_total
    assert result["approval_summary"]["verified_applied"] == approved_total
    assert result["approval_summary"]["pending_approval"] == 55
    assert len(result["approved_proposals"]) == approved_total
    assert all("updated_product" not in row and "proposed_updates" not in row for row in result["approved_proposals"])


@pytest.mark.asyncio
async def test_approved_changes_distinguishes_verified_unverified_failed_and_verification_required():
    saved_messages = []
    now = datetime.now(timezone.utc)
    docs = [
        {
            "_id": ObjectId(),
            "product_id": "gid://shopify/Product/1",
            "product_title": "Jasmine Plant",
            "approval_status": "approved",
            "lifecycle_status": "verified",
            "verification_result": "matched",
            "approved_at": now,
            "verified_at": now,
            "proposed_updates": {"seo": {"title": "Jasmine", "description": "Desc"}},
        },
        {
            "_id": ObjectId(),
            "product_id": "gid://shopify/Product/2",
            "product_title": "Areca Palm",
            "approval_status": "approved",
            "lifecycle_status": "approved",
            "approved_at": now,
            "proposed_updates": {"descriptionHtml": "<p>Very long HTML</p>"},
        },
        {
            "_id": ObjectId(),
            "product_id": "gid://shopify/Product/3",
            "product_title": "Snake Plant",
            "approval_status": "verification_failed",
            "lifecycle_status": "verification_failed",
            "verification_result": "mismatch",
            "verified_at": now,  # executor sets verified_at even on mismatch
            "verification_error": "Shopify read-back did not match descriptionHtml",
            "proposed_updates": {"descriptionHtml": "<p>Mismatch HTML</p>"},
        },
        {
            "_id": ObjectId(),
            "product_id": "gid://shopify/Product/4",
            "product_title": "Boston Fern",
            "approval_status": "verification_required",
            "lifecycle_status": "verification_required",
            "verification_result": "unverified",
            "verification_error": "Shopify API timeout during read-back",
            "proposed_updates": {"tags": ["fern", "indoor"]},
        },
    ]
    pending_docs = [
        {
            "_id": ObjectId(),
            "product_id": "gid://shopify/Product/5",
            "product_title": "Aloe Vera",
            "approval_status": "pending",
        }
    ]

    class FakeMixedCursor:
        def __init__(self, rows):
            self._rows = rows

        def sort(self, *_a, **_kw):
            return self

        def limit(self, n):
            return FakeMixedCursor(self._rows[:n] if n and n > 0 else self._rows)

        def __iter__(self):
            return iter(self._rows)

    fake_prop_coll = MagicMock()
    fake_prop_coll.find.side_effect = lambda query: FakeMixedCursor(
        pending_docs if "pending" in str(query) and "verification_failed" not in str(query) else docs
    )

    res = await run_merchant_request(
        "What changes have already been approved?",
        **_make_run_merchant_request_kwargs(fake_prop_coll, saved_messages),
    )

    result = res["result"]
    assert result["approved_count"] == 4
    assert result["verified_count"] == 1
    assert result["unverified_count"] == 1
    assert result["failed_count"] == 1
    assert result["verification_required_count"] == 1
    assert result["failed_or_verification_required_count"] == 2
    assert result["pending_count"] == 1

    by_title = {row["product_title"]: row for row in result["approved_proposals"]}
    assert by_title["Jasmine Plant"]["verified"] is True
    assert by_title["Jasmine Plant"]["status_label"] == "Verified"
    assert by_title["Jasmine Plant"]["shopify_result"] == "Successfully applied"

    assert by_title["Areca Palm"]["verified"] is False
    assert by_title["Areca Palm"]["status_label"] == "Approved (not verified)"

    assert by_title["Snake Plant"]["verified"] is False
    assert by_title["Snake Plant"]["status_label"] == "Failed"
    assert "did not match" in by_title["Snake Plant"]["shopify_result"].lower()

    assert by_title["Boston Fern"]["verified"] is False
    assert by_title["Boston Fern"]["status_label"] == "Verification required"
    assert "timeout" in by_title["Boston Fern"]["shopify_result"].lower()


def test_approved_changes_persisted_message_restored_for_refresh_and_older_loading():
    from app.repositories import workflow_state

    conv_id = str(ObjectId())
    shop = "demo-shop.myshopify.com"
    older_id = ObjectId()
    newer_id = ObjectId()
    persisted_docs = [
        {
            "_id": newer_id,
            "conversation_id": conv_id,
            "store": shop,
            "role": "agent",
            "content": "1 product proposal(s) have already been approved:",
            "created_at": datetime(2026, 11, 27, 10, 5, tzinfo=timezone.utc),
            "data": {
                "task_type": "approved_changes_status",
                "status": "approved",
                "approved_count": 1,
                "verified_count": 1,
                "failed_or_verification_required_count": 0,
                "pending_count": 2,
                "approved_proposals": [
                    {
                        "proposal_id": "p1",
                        "product_id": "gid://shopify/Product/1",
                        "product_title": "Jasmine Plant",
                        "updated_fields": ["seo"],
                        "approval_status": "approved",
                        "lifecycle_status": "verified",
                        "verification_result": "matched",
                        "verified": True,
                        "status_label": "Verified",
                        "shopify_result": "Successfully applied",
                    }
                ],
            },
        },
        {
            "_id": older_id,
            "conversation_id": conv_id,
            "store": shop,
            "role": "agent",
            "content": "Older approved changes snapshot",
            "created_at": datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc),
            "data": {
                "task_type": "approved_changes_status",
                "status": "approved",
                "approved_count": 1,
                "verified_count": 0,
                "failed_or_verification_required_count": 1,
                "pending_count": 0,
                "approved_proposals": [
                    {
                        "proposal_id": "p0",
                        "product_id": "gid://shopify/Product/0",
                        "product_title": "Old Plant",
                        "updated_fields": ["descriptionHtml"],
                        "approval_status": "verification_failed",
                        "lifecycle_status": "verification_failed",
                        "verification_result": "mismatch",
                        "verified": False,
                        "status_label": "Failed",
                        "shopify_result": "Verification mismatch",
                    }
                ],
            },
        },
    ]

    class FakeMsgCursor:
        def __init__(self, docs):
            self.docs = list(docs)

        def sort(self, *_a, **_kw):
            return self

        def skip(self, n):
            return FakeMsgCursor(self.docs[n:])

        def limit(self, n):
            return FakeMsgCursor(self.docs[:n])

        def __iter__(self):
            return iter(self.docs)

    class FakeMsgColl:
        def find(self, query, *_a, **_kw):
            docs = [dict(d) for d in persisted_docs]
            if "_id" in query and "$lt" in query["_id"]:
                lt_id = query["_id"]["$lt"]
                docs = [d for d in docs if d["_id"] < lt_id]
            return FakeMsgCursor(docs)

    orig_msg_col = workflow_state.message_collection
    orig_validate = workflow_state.validate_conversation
    try:
        workflow_state.message_collection = FakeMsgColl()
        workflow_state.validate_conversation = lambda *a, **k: None

        # Refresh / conversation switch loads full structured data
        refreshed = workflow_state.get_conversation_messages(conv_id, shop_domain=shop)
        assert len(refreshed) == 2
        assert refreshed[1]["result"]["task_type"] == "approved_changes_status"
        assert refreshed[1]["result"]["approved_proposals"][0]["product_title"] == "Jasmine Plant"

        # Older message loading with before_id restores older structured table payload
        older = workflow_state.get_conversation_messages(
            conv_id,
            shop_domain=shop,
            before_id=str(newer_id),
        )
        assert len(older) == 1
        assert older[0]["result"]["approved_proposals"][0]["product_title"] == "Old Plant"
        assert older[0]["result"]["approved_proposals"][0]["status_label"] == "Failed"
    finally:
        workflow_state.message_collection = orig_msg_col
        workflow_state.validate_conversation = orig_validate


@pytest.mark.asyncio
async def test_pending_proposals_question_returns_scoped_pending_without_missing_evidence_error():
    fake_prop_coll = MagicMock()
    pending_doc = {
        "_id": ObjectId(),
        "product_id": "gid://shopify/Product/202",
        "product_title": "Monstera Deliciosa",
        "store": "demo-shop.myshopify.com",
        "application_id": "app_1",
        "task_id": "task_bulk_1",
        "approval_status": "pending",
        "proposed_updates": {"descriptionHtml": "<p>Monstera overview.</p>"},
        "target_fields": ["descriptionHtml"],
    }

    def find_side_effect(query):
        cursor = MagicMock()
        is_pending_q = "pending" in str(query)
        rows = [pending_doc] if is_pending_q else []
        cursor.sort.return_value = cursor
        cursor.limit.return_value = rows
        cursor.__iter__.return_value = iter(rows)
        return cursor

    fake_prop_coll.find.side_effect = find_side_effect

    res = await run_merchant_request(
        "Show pending proposals",
        conversation_id="conv_2",
        application_id="app_1",
        shop_domain="demo-shop.myshopify.com",
        proposal_collection=fake_prop_coll,
        validate_conversation_fn=lambda cid: None,
        classify_message_fn=classify_message,
        save_message_fn=lambda *a, **kw: None,
        create_conversation_fn=lambda: "conv_2",
        extract_product_limit_fn=lambda *a, **kw: 10,
        answer_catalog_suggestions_fn=AsyncMock(),
        is_selected_products_proposal_request_fn=lambda m: False,
        get_latest_task_fn=lambda cid: None,
        get_conversation_tasks_fn=lambda cid, limit=100: [],
        get_proposal_status_fn=AsyncMock(),
        get_proposal_details_fn=lambda *a, **kw: {},
        selected_candidates_from_suggestion_task_fn=lambda t: [],
        start_selected_products_proposal_workflow_fn=AsyncMock(),
        get_active_task_fn=lambda cid: None,
        task_result_fn=lambda t: (t or {}).get("result") or {},
        handle_active_task_fn=AsyncMock(),
        get_conversation_messages_fn=lambda cid, limit=10: [],
        understand_merchant_request_fn=AsyncMock(),
        normalize_message_fn=lambda m: m.lower().strip(),
        create_task_fn=lambda *a, **kw: "task_2",
        supersede_stale_research_task_fn=lambda *a: None,
        update_task_fn=lambda *a, **kw: None,
        audit_catalog_tool_fn=AsyncMock(),
        prioritize_description_products_fn=lambda r: r,
        inspect_product_tool_fn=AsyncMock(),
        get_suggestions_tool_fn=AsyncMock(),
        search_products_by_name_fn=AsyncMock(),
        transition_task_fn=lambda *a, **kw: None,
        create_shopify_facts_proposal_fn=AsyncMock(),
    )

    assert res["status"] == "awaiting_proposal_approval"
    assert res["result"]["task_type"] == "pending_proposals"
    assert len(res["result"]["proposals"]) == 1
    assert "Monstera Deliciosa" in res["result"]["message"]
    assert "no saved research" not in res["result"]["message"].lower()


# ---------------------------------------------------------------------------
# 5 & 9 & 10. Description/SEO Validation, Bulk Partial Failure & Approval
# ---------------------------------------------------------------------------

def test_seo_and_title_validation_enforces_bounds_and_strips_claims():
    product = {
        "id": "gid://shopify/Product/301",
        "title": "Fiddle Leaf Fig Plant",
        "vendor": "GreenRoot",
        "productType": "Indoor Plant",
        "tags": ["foliage", "ficus"],
        "descriptionHtml": "<p>Fiddle Leaf Fig Plant in nursery pot.</p>",
    }
    validated = recommender.validate_seo_and_title_fields(
        product,
        seo_title="Fiddle Leaf Fig Plant | GreenRoot Nursery Botanicals & Indoor Foliage Collection Express",
        seo_description="Luxury guaranteed to bring beautiful blooms! Discover Fiddle Leaf Fig Plant from GreenRoot for bright indoor spaces and modern botanical decor.",
        proposed_title="TBD",
    )
    assert validated["seo_title"] is not None
    assert len(validated["seo_title"]) <= 70
    assert "luxury" not in validated["seo_description"].lower()
    assert "beautiful blooms" not in validated["seo_description"].lower()
    assert validated["title"] is None


@pytest.mark.asyncio
async def test_seo_generator_uses_category_metafields_profile_and_context(monkeypatch):
    captured = {}

    async def fake_ai(prompt):
        captured["prompt"] = prompt
        return '{"seo_title_suggestion": "Snake Plant Laurentii | GreenRoot", "seo_description_suggestion": "Shop Snake Plant Laurentii from GreenRoot with verified nursery plant details, 6 inch pot info, and botanical indoor collection.", "primary_keyword": "snake plant", "related_keywords": ["indoor plant", "greenroot", "sansevieria"], "suggested_handle": "snake-plant-laurentii"}'

    async def fake_research(*args, **kwargs):
        return {
            "available": False,
            "research_status": "Shopify Facts Only",
            "providers_used": ["Shopify Product Record"],
            "source": "Shopify Product Record",
            "country": "IN",
            "language": "en",
            "keyword_ideas": [],
        }

    monkeypatch.setattr("app.services.keyword_research_service.research_product_keywords", fake_research)
    monkeypatch.setattr("app.agent_guides.seo.generator.generate_gemini_text", fake_ai)
    product = {
        "id": "gid://shopify/Product/302",
        "title": "Snake Plant Laurentii",
        "vendor": "GreenRoot",
        "productType": "Indoor Plant",
        "category": {"fullName": "Home & Garden > Plants"},
        "descriptionHtml": "<p>Upright architectural foliage.</p>",
        "tags": ["indoor", "foliage"],
        "seo": {"title": "", "description": ""},
        "metafields": {"nodes": [{"namespace": "custom", "key": "pot_diameter", "value": "6 inch"}]},
    }
    res = await SeoGenerator.generate_proposal(
        product,
        store_profile={"brand_voice": "Warm botanical specialist"},
        active_rules=["Never invent watering schedules"],
        message="Improve SEO for all products with missing SEO",
    )
    assert "6 inch" in captured["prompt"]
    assert "Home & Garden > Plants" in captured["prompt"]
    assert "Warm botanical specialist" in captured["prompt"]
    assert "Never invent watering schedules" in captured["prompt"]
    assert res["is_updated"] is True
    assert res["proposed_updates"]["seo"]["title"] == "Snake Plant Laurentii | GreenRoot"


@pytest.mark.asyncio
async def test_bulk_approve_handles_verification_failure_without_marking_approved():
    store = "demo-shop.myshopify.com"
    p1_id = str(ObjectId())
    p2_id = str(ObjectId())
    proposals = [
        {
            "_id": ObjectId(p1_id),
            "product_id": "gid://shopify/Product/1",
            "product_title": "Valid Plant",
            "store": store,
            "approval_status": "pending",
            "proposed_updates": {"descriptionHtml": "<p>Updated</p>"},
        },
        {
            "_id": ObjectId(p2_id),
            "product_id": "gid://shopify/Product/2",
            "product_title": "Mismatch Plant",
            "store": store,
            "approval_status": "pending",
            "proposed_updates": {"descriptionHtml": "<p>Updated 2</p>"},
        },
    ]

    async def fake_approve(prop_id, **kwargs):
        if prop_id == p1_id:
            return {"approval_status": "approved", "verified": True, "idempotent": False}
        return {
            "approval_status": "verification_failed",
            "verified": False,
            "detail": "Read-back mismatch on descriptionHtml",
        }

    with patch("app.services.bulk_job_service.proposal_collection") as mock_prop_col, \
         patch("app.agent.confirmation.get_shopify_client_for_store", return_value=MagicMock()):
        mock_prop_col.find.return_value = proposals
        result = await BulkJobService.bulk_approve_eligible(
            proposal_ids=[p1_id, p2_id],
            shop_domain=store,
            application_id="app_1",
            approve_fn=fake_approve,
        )

    assert result["approved_count"] == 1
    assert result["failed_count"] == 1
    assert result["applied_count"] == 1
    assert result["verified_count"] == 1
    assert result["approved_proposals"][0]["proposal_id"] == p1_id
    assert result["failed_proposals"][0]["proposal_id"] == p2_id
    assert "mismatch" in result["failed_proposals"][0]["error"].lower()


@pytest.mark.asyncio
async def test_handle_pending_proposal_chat_bulk_approve_passes_context_and_marks_failed():
    p1_id = str(ObjectId())
    p2_id = str(ObjectId())
    active_task = {
        "_id": ObjectId(),
        "status": "awaiting_proposal_approval",
        "application_id": "app_1",
        "store": "demo-shop.myshopify.com",
        "result": {
            "proposals": [
                {"proposal_id": p1_id, "product_id": "gid://shopify/Product/1", "product_title": "Plant A", "approval_status": "pending"},
                {"proposal_id": p2_id, "product_id": "gid://shopify/Product/2", "product_title": "Plant B", "approval_status": "pending"},
            ]
        },
    }
    captured = {}

    async def fake_bulk_approve(**kwargs):
        captured.update(kwargs)
        return {
            "approved_count": 1,
            "failed_count": 1,
            "approved_proposals": [{"proposal_id": p1_id, "product_title": "Plant A", "status": "approved", "verified": True}],
            "failed_proposals": [{"proposal_id": p2_id, "product_title": "Plant B", "status": "failed", "error": "Product not found"}],
        }

    fake_client = MagicMock()
    with patch("app.services.bulk_job_service.BulkJobService.bulk_approve_eligible", side_effect=fake_bulk_approve):
        res = await handle_pending_proposal(
            "Approve all proposals",
            "conv_3",
            active_task,
            approve_fn=AsyncMock(),
            reject_fn=Mock(),
            verify_fn=AsyncMock(),
            transition_fn=lambda **kw: kw,
            get_task_fn=lambda tid: active_task,
            save_response_fn=lambda tid, cid, msg, status, data: {"task_id": tid, "status": status, "result": data, "response": msg},
            task_result_fn=lambda t: t["result"],
            is_approve_fn=lambda m: True,
            is_reject_fn=lambda m: False,
            update_decision_fn=Mock(),
            application_id="app_1",
            shop_domain="demo-shop.myshopify.com",
            shopify_client=fake_client,
        )

    assert captured["shopify_client"] is fake_client
    assert captured["shop_domain"] == "demo-shop.myshopify.com"
    assert captured["application_id"] == "app_1"
    props_by_id = {p["proposal_id"]: p for p in res["result"]["proposals"]}
    assert props_by_id[p1_id]["approval_status"] == "approved"
    assert props_by_id[p2_id]["approval_status"] == "failed"
    assert props_by_id[p2_id]["verified"] is False


# ---------------------------------------------------------------------------
# 13 & 14. Read-Back Verification & Audit Cache Invalidation
# ---------------------------------------------------------------------------

def test_audit_cache_invalidation_updates_results_by_product_id():
    store = "demo-shop.myshopify.com"
    prod_id = "gid://shopify/Product/77"
    saved_product = {
        "id": prod_id,
        "title": "Ceramic Vase",
        "vendor": "EarthCraft",
        "productType": "Decor",
        "descriptionHtml": "<p>" + " ".join(["crafted"] * 45) + "</p>",
        "tags": ["ceramic", "decor", "home"],
        "seo": {"title": "Ceramic Vase | EarthCraft", "description": "Explore Ceramic Vase handcrafted for home decor and minimalist shelf styling."},
        "images": {"nodes": [{"url": "https://cdn.shopify.com/vase.jpg", "altText": "Ceramic vase"}]},
        "variants": {"nodes": [{"title": "Default Title", "sku": "CV-1", "price": "25.00"}]},
    }
    mock_audit_coll = MagicMock()
    old_doc = {
        "_id": ObjectId(),
        "store": store,
        "results": [
            {"product_id": prod_id, "title": "Ceramic Vase", "is_ready": False, "issues": [{"field": "description", "issue": "Description is missing."}], "fields": []}
        ],
    }

    def update_many_side_effect(query, update, array_filters=None):
        if "results.product_id" in query:
            old_doc["results"][0] = update["$set"]["results.$[elem]"]
            old_doc["stale"] = update["$set"]["stale"]

    mock_audit_coll.update_many.side_effect = update_many_side_effect
    mock_audit_coll.find.return_value = [old_doc]

    with patch("app.db.mongodb.audit_collection", mock_audit_coll):
        invalidate_audit_cache_for_product(saved_product, store)

    assert old_doc["results"][0]["product_id"] == prod_id
    assert old_doc["results"][0]["has_description"] is True
    assert mock_audit_coll.update_one.called


# ---------------------------------------------------------------------------
# 15 & 16. AI Provider Fallback, Startup MongoDB Indexes & Image History
# ---------------------------------------------------------------------------

def test_ai_provider_failover_switches_cleanly_without_quota_calls():
    called = []

    def fail_gemini(prompt, **kwargs):
        called.append("gemini")
        raise RuntimeError("429 quota exceeded")

    def ok_groq(prompt, **kwargs):
        called.append("groq")
        return '{"ok": true}'

    cfg = ProviderConfig(
        gemini_keys=("k1",),
        gemini_models=("gemini-2.5-flash",),
        groq_keys=("g1",),
        groq_models=("llama-3.1-8b-instant",),
        ollama_base_url="http://localhost:11434",
        ollama_models=(),
        grok_keys=(),
        grok_models=(),
        cooldown_seconds=60,
        retry_delay_seconds=0,
        max_retries_per_request=0,
    )
    manager = ProviderManager(
        config=cfg,
        sleep=lambda _s: None,
        discover_models=False,
        generators={
            "gemini": fail_gemini,
            "groq": ok_groq,
            "ollama": lambda *a, **kw: "",
            "grok": lambda *a, **kw: "",
        },
    )

    result = manager.generate_text("hello")

    assert result == '{"ok": true}'
    assert called == ["gemini", "groq"]


def test_init_db_indexes_safely_initializes_all_collections():
    from app.db import mongodb

    with patch.object(mongodb, "check_mongodb", return_value=True), \
         patch.object(mongodb, "proposal_collection") as mock_prop_coll, \
         patch.object(mongodb, "audit_collection") as mock_audit_coll, \
         patch("app.repositories.application_registry.ensure_application_indexes") as m1, \
         patch("app.repositories.shopify_connections.ensure_shopify_connection_indexes") as m2, \
         patch("app.repositories.store_profiles.ensure_store_profile_indexes") as m3, \
         patch("app.repositories.merchant_rules.ensure_merchant_rule_indexes") as m4, \
         patch("app.repositories.store_memory.ensure_store_memory_indexes") as m5, \
         patch("app.repositories.workflow_state.ensure_workflow_state_indexes") as m6, \
         patch("app.repositories.image_proposals.ensure_image_proposal_indexes") as m7, \
         patch("app.services.bulk_job_service._ensure_bulk_job_indexes") as m8:
        ok = mongodb.init_db_indexes()

    assert ok is True
    for fn in (m1, m2, m3, m4, m5, m6, m7, m8):
        fn.assert_called_once()
    assert mock_prop_coll.create_index.called
    assert mock_audit_coll.create_index.called


@pytest.mark.asyncio
async def test_image_prompt_persistence_preserves_previous_history():
    product = {
        "id": "gid://shopify/Product/888",
        "title": "Boston Fern Plant",
        "productType": "Plant",
        "vendor": "GreenRoot",
        "images": {"nodes": []},
    }
    stored_docs = {}

    class FakeColl:
        def find_one(self, q):
            return stored_docs.get((q["product_id"], q["store"]))

        def insert_one(self, doc):
            oid = ObjectId()
            stored_docs[(doc["product_id"], doc["store"])] = {"_id": oid, **doc}
            return Mock(inserted_id=oid)

        def update_one(self, q, upd):
            for k, v in stored_docs.items():
                if v["_id"] == q["_id"]:
                    stored_docs[k] = {"_id": v["_id"], **upd["$set"]}
            return Mock(modified_count=1)

    fake_coll = FakeColl()

    with patch("app.agent.workflows.image_workflow.generate_ai_image_prompt", side_effect=[
        {"prompt": "Prompt v1 studio botanical shot", "negative_prompt": "no text", "alt_text": "Boston Fern"},
        {"prompt": "Prompt v2 sunlit greenhouse shot", "negative_prompt": "no watermark", "alt_text": "Boston Fern"},
    ]):
        first = await create_dedicated_image_proposal(
            product["id"],
            shopify_client=None,
            proposal_collection=fake_coll,
            shop_domain="demo-shop.myshopify.com",
            task_id="t1",
            conversation_id="c1",
            product_data=product,
        )
        second = await create_dedicated_image_proposal(
            product["id"],
            shopify_client=None,
            proposal_collection=fake_coll,
            shop_domain="demo-shop.myshopify.com",
            task_id="t2",
            conversation_id="c1",
            product_data=product,
        )

    assert first["proposal_version"] == 1
    assert len(first["prompt_history"]) == 1
    assert second["proposal_version"] == 2
    assert len(second["prompt_history"]) == 2
    assert second["prompt_history"][0]["prompt"] == "Prompt v1 studio botanical shot"
    assert second["prompt_history"][1]["prompt"] == "Prompt v2 sunlit greenhouse shot"
