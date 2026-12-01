"""Verification for Product All-Issues report integration in chat workflow."""

import pytest
from unittest.mock import AsyncMock

from app.agent.workflows.task_execution import execute_planned_task
from app.integrations.merchant_context import StoreContext
from app.agent.audit import audit_product_issues
import app.agent.gemini_fix as gemini_fix

SAMPLE_PRODUCT = {
    "id": "gid://shopify/Product/5001",
    "title": "Pinkflower Plant",
    "descriptionHtml": "",  # missing
    "vendor": "Flora",
    "productType": "",
    "tags": [],
    "seo": {"title": "", "description": ""},
    "images": {"nodes": []},
    "featuredImage": None,
    "variants": {"nodes": [{"id": "v1", "price": "15.00"}]},
}


@pytest.mark.asyncio
async def test_inspect_product_returns_dedicated_report_structure(monkeypatch):
    """When inspecting a product, the result must contain dedicated report fields."""
    async def fake_gemini(prompt):
        return '[{"field": "Description", "current_problem": "Missing", "recommended_improvement": "Add plant description."}]'

    monkeypatch.setattr(gemini_fix, "generate_gemini_text", fake_gemini)

    mock_inspect = AsyncMock(return_value={
        "product": SAMPLE_PRODUCT,
        "readiness": {"title": "Pinkflower Plant", "readiness_score": 30, "issues": []},
    })

    plan = {
        "task_type": "inspect_product",
        "product_id": "gid://shopify/Product/5001",
        "scope": "specific_product",
    }

    updated_result = None

    def fake_update_task(task_id, status, result=None):
        nonlocal updated_result
        if result:
            updated_result = result

    await execute_planned_task(
        message="Inspect all issues for pinkflower plant",
        conversation_id="conv-test-123",
        plan=plan,
        task_id="task-123",
        update_task_fn=fake_update_task,
        audit_catalog_tool_fn=AsyncMock(),
        prioritize_description_products_fn=lambda x: x,
        extract_product_limit_fn=lambda x, **kw: 5,
        inspect_product_tool_fn=mock_inspect,
        get_suggestions_tool_fn=AsyncMock(),
        save_message_fn=lambda *a, **kw: None,
    )

    assert updated_result is not None
    assert updated_result.get("report_type") == "individual_report"
    assert updated_result.get("product_title") == "Pinkflower Plant"
    assert "audit" in updated_result
    assert "report_markdown" in updated_result
    assert updated_result["audit"]["fields"]["description"]["status"] == "Missing"
    assert updated_result["audit"]["fields"]["images"]["status"] == "Missing"
    assert updated_result["total_inspected"] == 1
    assert updated_result["total_incomplete"] == 1
    assert len(updated_result["recommendations"]) > 0


@pytest.mark.asyncio
async def test_run_merchant_request_individual_report_intent(monkeypatch):
    """Verify 'Inspect all issues for pinkflower plant' triggers dedicated individual report."""
    from app.agent.workflows.merchant_request import run_merchant_request
    from app.agent.intent_router import classify_message

    async def fake_gemini(prompt):
        return '[{"field": "Description", "current_problem": "Missing", "recommended_improvement": "Add plant description."}]'

    monkeypatch.setattr(gemini_fix, "generate_gemini_text", fake_gemini)

    mock_inspect = AsyncMock(return_value={
        "product": SAMPLE_PRODUCT,
        "readiness": {"title": "Pinkflower Plant", "readiness_score": 30, "issues": []},
    })
    mock_search = AsyncMock(return_value=[{
        "product_id": "gid://shopify/Product/5001",
        "product_title": "Pinkflower Plant",
        "product": SAMPLE_PRODUCT,
    }])

    saved_messages = []
    def fake_save_message(task_id, role, content, conversation_id=None, data=None, **kw):
        saved_messages.append({"role": role, "content": content, "data": data})

    res = await run_merchant_request(
        message="Inspect all issues for pinkflower plant",
        conversation_id="conv-ind-test",
        validate_conversation_fn=lambda cid: True,
        classify_message_fn=classify_message,
        save_message_fn=fake_save_message,
        create_conversation_fn=lambda: "conv-ind-test",
        extract_product_limit_fn=lambda msg, **kw: 5,
        answer_catalog_suggestions_fn=AsyncMock(),
        is_selected_products_proposal_request_fn=lambda msg: False,
        get_latest_task_fn=lambda cid: None,
        get_conversation_tasks_fn=lambda cid, **kw: [],
        get_proposal_status_fn=AsyncMock(),
        get_proposal_details_fn=AsyncMock(),
        selected_candidates_from_suggestion_task_fn=lambda t: [],
        start_selected_products_proposal_workflow_fn=AsyncMock(),
        get_active_task_fn=lambda cid: None,
        task_result_fn=lambda t: {},
        handle_active_task_fn=AsyncMock(),
        get_conversation_messages_fn=lambda cid, **kw: [],
        understand_merchant_request_fn=AsyncMock(),
        normalize_message_fn=lambda msg: msg.lower(),
        create_task_fn=lambda msg, plan, **kw: "task-ind-1",
        supersede_stale_research_task_fn=lambda cid, tid: None,
        update_task_fn=lambda *a, **kw: None,
        audit_catalog_tool_fn=AsyncMock(),
        prioritize_description_products_fn=lambda x: x,
        inspect_product_tool_fn=mock_inspect,
        get_suggestions_tool_fn=AsyncMock(),
        search_products_by_name_fn=mock_search,
        transition_task_fn=lambda *a, **kw: None,
        create_shopify_facts_proposal_fn=AsyncMock(),
    )

    assert res["status"] == "completed"
    assert res["result"]["report_type"] == "individual_report"
    assert res["result"]["product_title"] == "Pinkflower Plant"
    assert res["result"]["audit"]["fields"]["description"]["status"] == "Missing"
    assert "report_markdown" in res["result"]
    assert len(saved_messages) >= 2


@pytest.mark.asyncio
async def test_run_merchant_request_bulk_report_intent(monkeypatch):
    """Verify 'Generate Bulk Issue Report' triggers dedicated bulk report."""
    from app.agent.workflows.merchant_request import run_merchant_request
    from app.agent.intent_router import classify_message

    async def fake_gemini(prompt):
        return '[{"product": "Pinkflower Plant", "field": "Description", "current_problem": "Missing", "recommended_improvement": "Add description."}]'

    monkeypatch.setattr(gemini_fix, "generate_gemini_text", fake_gemini)

    mock_inspect = AsyncMock(return_value={
        "product": SAMPLE_PRODUCT,
        "readiness": {"title": "Pinkflower Plant", "readiness_score": 30, "issues": []},
    })

    saved_messages = []
    def fake_save_message(task_id, role, content, conversation_id=None, data=None, **kw):
        saved_messages.append({"role": role, "content": content, "data": data})

    res = await run_merchant_request(
        message="Generate Bulk Issue Report",
        conversation_id="conv-bulk-test",
        product_ids=["gid://shopify/Product/5001"],
        validate_conversation_fn=lambda cid: True,
        classify_message_fn=classify_message,
        save_message_fn=fake_save_message,
        create_conversation_fn=lambda: "conv-bulk-test",
        extract_product_limit_fn=lambda msg, **kw: 5,
        answer_catalog_suggestions_fn=AsyncMock(),
        is_selected_products_proposal_request_fn=lambda msg: False,
        get_latest_task_fn=lambda cid: None,
        get_conversation_tasks_fn=lambda cid, **kw: [],
        get_proposal_status_fn=AsyncMock(),
        get_proposal_details_fn=AsyncMock(),
        selected_candidates_from_suggestion_task_fn=lambda t: [],
        start_selected_products_proposal_workflow_fn=AsyncMock(),
        get_active_task_fn=lambda cid: None,
        task_result_fn=lambda t: {},
        handle_active_task_fn=AsyncMock(),
        get_conversation_messages_fn=lambda cid, **kw: [],
        understand_merchant_request_fn=AsyncMock(),
        normalize_message_fn=lambda msg: msg.lower(),
        create_task_fn=lambda msg, plan, **kw: "task-bulk-1",
        supersede_stale_research_task_fn=lambda cid, tid: None,
        update_task_fn=lambda *a, **kw: None,
        audit_catalog_tool_fn=AsyncMock(return_value={"candidates": [{"product_id": "gid://shopify/Product/5001"}]}),
        prioritize_description_products_fn=lambda x: x,
        inspect_product_tool_fn=mock_inspect,
        get_suggestions_tool_fn=AsyncMock(),
        search_products_by_name_fn=AsyncMock(),
        transition_task_fn=lambda *a, **kw: None,
        create_shopify_facts_proposal_fn=AsyncMock(),
    )

    assert res["status"] == "completed"
    assert res["result"]["report_type"] == "bulk_report"
    assert res["result"]["total_inspected"] == 1
    assert "average_readiness_score" in res["result"]
    assert "report_markdown" in res["result"]
    assert len(saved_messages) >= 2
