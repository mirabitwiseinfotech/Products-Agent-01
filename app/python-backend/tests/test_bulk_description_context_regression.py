"""
Regression tests for Bulk Description Context Preservation & Complete Proposal Generation.

Covers:
- Test A: Exact reproduction (Aloe Vera Plant, Patio Pink Rose Plant, gray rose vs older Orange Rose).
- Test B: Different previous single-product context overridden by latest missing-description filter.
- Test C: Missing / stale / incomplete filter result falls back to dynamic catalog retrieval (never unrelated context).
- Test D: Complete 3-product proposal generation, persistence, and product-to-proposal mapping.
- Test E: Partial failure during bulk description generation continues eligible products and reports accurate counts.
- Test F: Existing workflows (individual description, bulk SEO, image prompt, catalog audit, pending proposals, approval).
"""

import os
os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017/test_db"

from unittest.mock import AsyncMock, MagicMock, patch
from bson import ObjectId
import pytest

from app.agent.intent_router import classify_message, classify_product_intent, normalize_message
from app.agent.proposals.builder import create_shopify_facts_proposal
from app.agent.workflows import merchant_request
from app.agent.workflows.product_matcher import _latest_product_context_task, _task_has_product_context
from app.agent.workflows.product_selection import (
    referenced_selected_candidate,
    resolve_relevant_filter_candidates,
)
from app.agent.workflows.task_execution import execute_planned_task
from app.services.bulk_job_service import BulkJobService


def _make_fake_collection(store_list):
    collection = MagicMock()

    def _matches(doc, query):
        for k, v in query.items():
            if k == "$or":
                if not any(_matches(doc, sub) for sub in v):
                    return False
            elif isinstance(v, dict):
                if "$in" in v:
                    if doc.get(k) not in v["$in"]:
                        return False
                else:
                    return False
            else:
                if doc.get(k) != v:
                    return False
        return True

    def find_one(query, *args, **kwargs):
        for doc in store_list:
            if _matches(doc, query):
                return doc
        return None

    def insert_one(doc):
        oid = ObjectId()
        copy = dict(doc)
        copy["_id"] = oid
        store_list.append(copy)
        res = MagicMock()
        res.inserted_id = oid
        return res

    def update_one(query, update):
        for doc in store_list:
            if _matches(doc, query):
                if "$set" in update:
                    doc.update(update["$set"])
                return MagicMock(modified_count=1)
        return MagicMock(modified_count=0)

    def find(query, *args, **kwargs):
        rows = [doc for doc in store_list if _matches(doc, query)]
        cur = MagicMock()
        cur.sort.return_value = cur
        cur.limit.return_value = rows
        cur.__iter__.side_effect = lambda: iter(rows)
        return cur

    collection.find_one = MagicMock(side_effect=find_one)
    collection.insert_one = MagicMock(side_effect=insert_one)
    collection.update_one = MagicMock(side_effect=update_one)
    collection.find = MagicMock(side_effect=find)
    return collection


THREE_MISSING_DESC_PRODUCTS = [
    {
        "id": "gid://shopify/Product/1001",
        "product_id": "gid://shopify/Product/1001",
        "title": "Aloe Vera Plant",
        "product_title": "Aloe Vera Plant",
        "vendor": "GreenRoot",
        "productType": "Succulent",
        "descriptionHtml": "",
        "tags": ["succulent", "indoor"],
        "seo": {"title": "", "description": ""},
        "images": {"nodes": []},
    },
    {
        "id": "gid://shopify/Product/1002",
        "product_id": "gid://shopify/Product/1002",
        "title": "Patio Pink Rose Plant",
        "product_title": "Patio Pink Rose Plant",
        "vendor": "GreenRoot",
        "productType": "Flowering Plant",
        "descriptionHtml": "",
        "tags": ["rose", "patio"],
        "seo": {"title": "", "description": ""},
        "images": {"nodes": []},
    },
    {
        "id": "gid://shopify/Product/1003",
        "product_id": "gid://shopify/Product/1003",
        "title": "gray rose",
        "product_title": "gray rose",
        "vendor": "GreenRoot",
        "productType": "Flowering Plant",
        "descriptionHtml": "",
        "tags": ["rose", "outdoor"],
        "seo": {"title": "", "description": ""},
        "images": {"nodes": []},
    },
]

ORANGE_ROSE_PRODUCT = {
    "id": "gid://shopify/Product/9999",
    "product_id": "gid://shopify/Product/9999",
    "title": "Orange Rose",
    "product_title": "Orange Rose",
    "vendor": "GreenRoot",
    "productType": "Flowering Plant",
    "descriptionHtml": "<p>" + " ".join(["Vibrant orange rose plant for garden borders and bright beds."] * 8) + "</p>",
    "tags": ["rose", "orange", "garden"],
    "seo": {"title": "Orange Rose | GreenRoot", "description": "Vibrant orange rose plant for garden borders."},
    "images": {"nodes": [{"url": "https://cdn.shopify.com/orange-rose.jpg", "altText": "Orange Rose"}]},
}


def _missing_desc_filter_task():
    return {
        "_id": ObjectId(),
        "status": "completed",
        "plan": {"task_type": "catalog_issue_filter", "scope": "all_products"},
        "result": {
            "task_type": "catalog_issue_filter",
            "issue_filter": "missing_description",
            "filterField": "missing_description",
            "matching_count": 3,
            "scan_complete": True,
            "pagination_complete": True,
            "candidates": [
                {
                    "product_id": p["product_id"],
                    "product_title": p["product_title"],
                    "title": p["title"],
                }
                for p in THREE_MISSING_DESC_PRODUCTS
            ],
            "audit_results": [
                {
                    "product_id": p["product_id"],
                    "product_title": p["product_title"],
                    "title": p["title"],
                }
                for p in THREE_MISSING_DESC_PRODUCTS
            ],
        },
    }


def _older_single_product_task(product=None):
    prod = product or ORANGE_ROSE_PRODUCT
    return {
        "_id": ObjectId(),
        "status": "completed",
        "plan": {
            "task_type": "improve_catalog",
            "scope": "specific_product",
            "product_id": prod["id"],
            "context_product_title": prod["title"],
        },
        "result": {
            "task_type": "improve_catalog",
            "current_product_id": prod["id"],
            "product_id": prod["id"],
            "current_product_title": prod["title"],
            "product_title": prod["title"],
            "description_candidates": [
                {"product_id": prod["id"], "product_title": prod["title"]},
            ],
        },
    }


def _common_request_kwargs(tasks, *, created_tasks=None, proposal_coll=None, audit_tool_fn=None, create_proposal_fn=None):
    created = created_tasks if created_tasks is not None else []

    def _create_task(msg, plan, **kwargs):
        tid = str(ObjectId())
        created.append({"_id": tid, "message": msg, "plan": plan})
        return tid

    return dict(
        conversation_id=str(ObjectId()),
        application_id="app_test",
        shop_domain="test-store.myshopify.com",
        proposal_collection=proposal_coll,
        validate_conversation_fn=lambda cid: None,
        classify_message_fn=classify_message,
        save_message_fn=lambda *a, **kw: None,
        create_conversation_fn=lambda: str(ObjectId()),
        extract_product_limit_fn=lambda msg, default=5, maximum=20: 3 if "3" in msg else default,
        answer_catalog_suggestions_fn=AsyncMock(),
        is_selected_products_proposal_request_fn=lambda m: False,
        get_latest_task_fn=lambda cid: tasks[0] if tasks else None,
        get_conversation_tasks_fn=lambda cid, limit=100: tasks,
        get_proposal_status_fn=AsyncMock(),
        get_proposal_details_fn=lambda *a, **kw: {},
        selected_candidates_from_suggestion_task_fn=lambda t: [],
        start_selected_products_proposal_workflow_fn=AsyncMock(),
        get_active_task_fn=lambda cid: None,
        task_result_fn=lambda t: (t or {}).get("result") or {},
        handle_active_task_fn=AsyncMock(return_value=None),
        get_conversation_messages_fn=lambda cid, limit=10: [],
        understand_merchant_request_fn=AsyncMock(side_effect=AssertionError("Planner should not be called")),
        normalize_message_fn=normalize_message,
        create_task_fn=_create_task,
        supersede_stale_research_task_fn=lambda *a: None,
        update_task_fn=lambda *a, **kw: None,
        audit_catalog_tool_fn=audit_tool_fn or AsyncMock(return_value={"results": []}),
        prioritize_description_products_fn=lambda r: [],
        inspect_product_tool_fn=AsyncMock(),
        get_suggestions_tool_fn=AsyncMock(),
        search_products_by_name_fn=AsyncMock(side_effect=AssertionError("Product name search should not run for bulk filter")),
        transition_task_fn=lambda *a, **kw: True,
        create_shopify_facts_proposal_fn=create_proposal_fn or AsyncMock(),
    )


# ---------------------------------------------------------------------------
# Test A — Exact reproduction
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_exact_reproduction_preserves_three_missing_description_products():
    """
    1. Filter result contains Aloe Vera Plant, Patio Pink Rose Plant, gray rose.
    2. Older single-product context exists for Orange Rose.
    3. Ask "Improve descriptions for all 3 products with missing descriptions."
       (including with ChatInput's default scope='all_products' / target_fields=['descriptionHtml', 'seo']).
    4. Verify ONLY the 3 missing-description products are processed and Orange Rose is NEVER selected.
    """
    filter_task = _missing_desc_filter_task()
    older_orange_task = _older_single_product_task(ORANGE_ROSE_PRODUCT)
    older_multi_task = {
        "_id": ObjectId(),
        "status": "completed",
        "result": {
            "description_candidates": [
                {"product_id": "gid://shopify/Product/1", "product_title": "Item 1"},
                {"product_id": "gid://shopify/Product/2", "product_title": "Item 2"},
                {"product_id": ORANGE_ROSE_PRODUCT["id"], "product_title": "Orange Rose"},
            ]
        },
    }
    tasks = [filter_task, older_orange_task, older_multi_task]  # newest first

    assert _task_has_product_context(filter_task) is True
    assert _latest_product_context_task(tasks) is filter_task

    # "all 3 products" must NEVER be treated as ordinal 3rd product
    is_ref, chosen = referenced_selected_candidate(
        "Improve descriptions for all 3 products with missing descriptions.",
        older_multi_task["result"]["description_candidates"],
    )
    assert is_ref is False
    assert chosen is None

    processed_ids = []
    bulk_jobs = []
    proposals_db = []

    async def fake_create_proposal(pid, **kwargs):
        processed_ids.append(pid)
        prod = next(p for p in THREE_MISSING_DESC_PRODUCTS if p["id"] == pid)
        assert kwargs.get("improvement_type") == "description"
        assert kwargs.get("target_fields") == ["descriptionHtml"]
        return {
            "proposal_id": f"prop_{pid.split('/')[-1]}",
            "product_id": pid,
            "product_title": prod["title"],
            "improvement_type": "description",
            "target_fields": ["descriptionHtml"],
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "current_values": {"descriptionHtml": ""},
            "proposed_updates": {"descriptionHtml": f"<p>Verified description for {prod['title']}.</p>"},
            "before_and_after": {"descriptionHtml": {"before": "", "after": f"<p>Verified description for {prod['title']}.</p>"}},
        }

    with patch("app.services.bulk_job_service.bulk_job_collection", _make_fake_collection(bulk_jobs)), \
         patch("app.services.bulk_job_service.proposal_collection", _make_fake_collection(proposals_db)):
        res = await merchant_request.run_merchant_request(
            "Improve descriptions for all 3 products with missing descriptions.",
            scope="all_products",
            target_fields=["descriptionHtml", "seo"],
            **_common_request_kwargs(tasks, create_proposal_fn=fake_create_proposal),
        )

    assert processed_ids == [
        "gid://shopify/Product/1001",
        "gid://shopify/Product/1002",
        "gid://shopify/Product/1003",
    ]
    assert ORANGE_ROSE_PRODUCT["id"] not in processed_ids
    assert "Orange Rose" not in res["result"]["message"]
    assert res["status"] == "awaiting_proposal_approval"
    assert res["plan"]["improvement_type"] == "description"
    assert res["plan"]["target_fields"] == ["descriptionHtml"]
    assert res["result"]["proposals_prepared"] == 3
    assert len(res["result"]["proposals"]) == 3


# ---------------------------------------------------------------------------
# Test B — Different previous context
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_b_different_previous_context_overridden_by_latest_filter():
    """Previous single-product task for another product must be overridden by latest missing-description filter."""
    other_product = {
        "id": "gid://shopify/Product/7777",
        "title": "Hibiscus Plant",
    }
    tasks = [_missing_desc_filter_task(), _older_single_product_task(other_product)]
    processed_ids = []

    async def fake_create_proposal(pid, **kwargs):
        processed_ids.append(pid)
        prod = next(p for p in THREE_MISSING_DESC_PRODUCTS if p["id"] == pid)
        return {
            "proposal_id": f"prop_{pid.split('/')[-1]}",
            "product_id": pid,
            "product_title": prod["title"],
            "improvement_type": "description",
            "target_fields": ["descriptionHtml"],
            "approval_status": "pending",
            "proposed_updates": {"descriptionHtml": f"<p>Description for {prod['title']}.</p>"},
        }

    with patch("app.services.bulk_job_service.bulk_job_collection", _make_fake_collection([])), \
         patch("app.services.bulk_job_service.proposal_collection", _make_fake_collection([])):
        res = await merchant_request.run_merchant_request(
            "Improve descriptions for all 3 products with missing descriptions.",
            **_common_request_kwargs(tasks, create_proposal_fn=fake_create_proposal),
        )

    assert set(processed_ids) == {p["id"] for p in THREE_MISSING_DESC_PRODUCTS}
    assert other_product["id"] not in processed_ids
    assert res["result"]["proposals_prepared"] == 3


# ---------------------------------------------------------------------------
# Test C — No stale filter result -> dynamic retrieval
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_c_missing_or_stale_filter_retrieves_matching_products_dynamically():
    """When filter result is missing or incomplete/stale, dynamically audit live catalog instead of using Orange Rose."""
    stale_filter_task = {
        "_id": ObjectId(),
        "status": "partial",
        "plan": {"task_type": "catalog_issue_filter"},
        "result": {
            "task_type": "catalog_issue_filter",
            "issue_filter": "missing_description",
            "scan_complete": False,
            "candidates": [
                {"product_id": "gid://shopify/Product/1001", "product_title": "Aloe Vera Plant"}
            ],
        },
    }
    tasks_stale = [stale_filter_task, _older_single_product_task(ORANGE_ROSE_PRODUCT)]
    tasks_none = [_older_single_product_task(ORANGE_ROSE_PRODUCT)]

    live_audit_results = [
        {
            "product_id": p["id"],
            "title": p["title"],
            "has_description": False,
            "description_status": "missing",
            "description_missing": True,
            "issues": [{"field": "description", "issue": "Description is missing."}],
            "fields": [{"field": "description", "status": "issue", "value": {"text": "", "word_count": 0}, "issue": "Description is missing."}],
        }
        for p in THREE_MISSING_DESC_PRODUCTS
    ] + [
        {
            "product_id": ORANGE_ROSE_PRODUCT["id"],
            "title": ORANGE_ROSE_PRODUCT["title"],
            "has_description": True,
            "description_status": "ok",
            "description_missing": False,
            "issues": [],
            "fields": [{"field": "description", "status": "ok", "value": {"text": "Rich orange rose copy", "word_count": 73}}],
        }
    ]

    for case_tasks in (tasks_stale, tasks_none):
        processed_ids = []
        audit_spy = AsyncMock(return_value={"results": live_audit_results})

        async def fake_create_proposal(pid, **kwargs):
            processed_ids.append(pid)
            prod = next(p for p in THREE_MISSING_DESC_PRODUCTS if p["id"] == pid)
            return {
                "proposal_id": f"prop_{pid.split('/')[-1]}",
                "product_id": pid,
                "product_title": prod["title"],
                "improvement_type": "description",
                "target_fields": ["descriptionHtml"],
                "approval_status": "pending",
                "proposed_updates": {"descriptionHtml": f"<p>Dynamic description for {prod['title']}.</p>"},
            }

        with patch("app.services.bulk_job_service.bulk_job_collection", _make_fake_collection([])), \
             patch("app.services.bulk_job_service.proposal_collection", _make_fake_collection([])):
            res = await merchant_request.run_merchant_request(
                "Improve descriptions for all 3 products with missing descriptions.",
                **_common_request_kwargs(
                    case_tasks,
                    audit_tool_fn=audit_spy,
                    create_proposal_fn=fake_create_proposal,
                ),
            )

        audit_spy.assert_awaited_once()
        assert set(processed_ids) == {p["id"] for p in THREE_MISSING_DESC_PRODUCTS}
        assert ORANGE_ROSE_PRODUCT["id"] not in processed_ids
        assert res["result"]["proposals_prepared"] == 3


# ---------------------------------------------------------------------------
# Test D — Complete proposal generation & persistence
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_d_complete_proposal_generation_creates_three_separate_proposals():
    """Three matching products produce three separate product-specific description proposals persisted in DB."""
    proposals_db = []
    bulk_jobs_db = []
    prop_coll = _make_fake_collection(proposals_db)
    job_coll = _make_fake_collection(bulk_jobs_db)

    mock_client = AsyncMock()
    mock_client.shop_domain = "test-store.myshopify.com"
    mock_client.get_product_by_id.side_effect = lambda pid: next(
        p for p in THREE_MISSING_DESC_PRODUCTS if p["id"] == pid
    )

    mock_settings = MagicMock()
    mock_settings.SHOPIFY_STORE_DOMAIN = "test-store.myshopify.com"

    async def fake_prepare(product, **kwargs):
        title = product["title"]
        return {
            "product_id": product["id"],
            "product_title": title,
            "improvement_type": "description",
            "target_fields": ["descriptionHtml"],
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "current_values": {"descriptionHtml": ""},
            "proposed_updates": {
                "descriptionHtml": f"<p>{title} by {product['vendor']} — {product['productType']} for indoor or garden display.</p>"
            },
            "before_and_after": {
                "descriptionHtml": {
                    "before": "",
                    "after": f"<p>{title} by {product['vendor']} — {product['productType']} for indoor or garden display.</p>",
                }
            },
            "field_reasons": {"descriptionHtml": f"Drafted specifically for {title}."},
            "missing_information": [],
            "explanations": [f"Prepared product-specific copy for {title}."],
        }

    async def bound_creator(pid, **kwargs):
        return await create_shopify_facts_proposal(
            pid,
            shopify_client=mock_client,
            proposal_collection=prop_coll,
            settings=mock_settings,
            prepare_description_proposal=fake_prepare,
            **kwargs,
        )

    tasks = [_missing_desc_filter_task()]
    with patch("app.services.bulk_job_service.bulk_job_collection", job_coll), \
         patch("app.services.bulk_job_service.proposal_collection", prop_coll):
        res = await merchant_request.run_merchant_request(
            "Improve descriptions for all 3 products with missing descriptions.",
            **_common_request_kwargs(tasks, create_proposal_fn=bound_creator),
        )

    assert len(proposals_db) == 3
    assert {doc["product_id"] for doc in proposals_db} == {p["id"] for p in THREE_MISSING_DESC_PRODUCTS}
    assert len({doc["proposed_updates"]["descriptionHtml"] for doc in proposals_db}) == 3
    for doc in proposals_db:
        assert doc["product_title"] in doc["proposed_updates"]["descriptionHtml"]
        assert doc["approval_status"] == "pending"

    returned_proposals = res["result"]["proposals"]
    assert len(returned_proposals) == 3
    assert [p["product_title"] for p in returned_proposals] == [
        "Aloe Vera Plant",
        "Patio Pink Rose Plant",
        "gray rose",
    ]
    assert res["result"]["approval_required"] is True
    assert res["result"]["shopify_updated"] is False


# ---------------------------------------------------------------------------
# Test E — Partial failure
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_e_partial_failure_continues_eligible_products_and_reports_counts():
    """If one product fails generation, the other eligible products continue and counts/reasons are reported."""
    tasks = [_missing_desc_filter_task()]

    async def flaky_creator(pid, **kwargs):
        if pid == "gid://shopify/Product/1002":
            raise RuntimeError("AI provider timeout for Patio Pink Rose Plant")
        prod = next(p for p in THREE_MISSING_DESC_PRODUCTS if p["id"] == pid)
        return {
            "proposal_id": f"prop_{pid.split('/')[-1]}",
            "product_id": pid,
            "product_title": prod["title"],
            "improvement_type": "description",
            "target_fields": ["descriptionHtml"],
            "approval_status": "pending",
            "proposed_updates": {"descriptionHtml": f"<p>Verified description for {prod['title']}.</p>"},
        }

    with patch("app.services.bulk_job_service.bulk_job_collection", _make_fake_collection([])), \
         patch("app.services.bulk_job_service.proposal_collection", _make_fake_collection([])):
        res = await merchant_request.run_merchant_request(
            "Improve descriptions for all 3 products with missing descriptions.",
            **_common_request_kwargs(tasks, create_proposal_fn=flaky_creator),
        )

    result = res["result"]
    assert result["products_requested"] == 3
    assert result["products_inspected"] == 3
    assert result["proposals_prepared"] == 2
    assert result["products_failed"] == 1
    assert res["status"] == "awaiting_proposal_approval"

    msg = result["message"]
    assert "3 requested products" in msg
    assert "Proposals created: 2" in msg
    assert "Failed: 1" in msg
    assert "Patio Pink Rose Plant" in msg
    assert "AI provider timeout" in msg


# ---------------------------------------------------------------------------
# Test F — Existing workflows remain unaffected
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_f_existing_workflows_remain_intact():
    """Verify individual description, bulk SEO, image prompt, catalog audit, pending proposals, and approval."""
    # 1. Intent classification for existing workflows
    assert classify_message("Improve description for Aloe Vera Plant") == "product_request"
    assert classify_product_intent("Improve description for Aloe Vera Plant")["target_fields"] == ["descriptionHtml"]
    assert classify_message("Improve SEO for all products with SEO issues") == "catalog_improvement"
    assert classify_product_intent("Improve SEO for all products with SEO issues")["target_fields"] == ["seo"]
    assert classify_message("Improve image for Aloe Vera Plant") == "product_request"
    assert classify_product_intent("Improve image for Aloe Vera Plant")["improvement_type"] == "image"
    assert classify_message("Audit my catalog.") == "catalog_audit"
    assert classify_message("Show my pending proposals.") == "pending_proposals_question"

    # 2. Bulk SEO filter preservation
    seo_filter_task = {
        "_id": ObjectId(),
        "status": "completed",
        "plan": {"task_type": "catalog_issue_filter"},
        "result": {
            "task_type": "catalog_issue_filter",
            "issue_filter": "seo",
            "scan_complete": True,
            "candidates": [
                {"product_id": "gid://shopify/Product/2001", "product_title": "Rose Bush"}
            ],
        },
    }
    matched_task, matched_cands = resolve_relevant_filter_candidates(
        "Improve SEO for all products with SEO issues.",
        [seo_filter_task],
        improvement_type="seo",
    )
    assert matched_task is seo_filter_task
    assert len(matched_cands) == 1
    assert matched_cands[0]["product_id"] == "gid://shopify/Product/2001"

    # 3. Bulk approval still applies eligible pending description proposals safely
    proposals_db = [
        {
            "_id": ObjectId(),
            "product_id": p["id"],
            "product_title": p["title"],
            "store": "test-store.myshopify.com",
            "task_id": "task_approve_3",
            "approval_status": "pending",
            "proposed_updates": {"descriptionHtml": f"<p>Approved copy for {p['title']}.</p>"},
        }
        for p in THREE_MISSING_DESC_PRODUCTS
    ]
    prop_coll = _make_fake_collection(proposals_db)
    mock_approve = AsyncMock(return_value={"verified": True, "approval_status": "approved", "idempotent": False})

    with patch("app.services.bulk_job_service.proposal_collection", prop_coll):
        bulk_res = await BulkJobService.bulk_approve_eligible(
            task_id="task_approve_3",
            shop_domain="test-store.myshopify.com",
            shopify_client=MagicMock(),
            approve_fn=mock_approve,
        )

    assert bulk_res["approved_count"] == 3
    assert bulk_res["failed_count"] == 0
    assert mock_approve.await_count == 3
