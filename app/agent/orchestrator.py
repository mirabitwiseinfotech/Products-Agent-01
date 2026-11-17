import re

from app.agent.planner import understand_merchant_request

from app.agent.tools import (
    audit_catalog_tool,
    inspect_product_tool,
    get_suggestions_tool,
)

from app.agent.prioritizer import (
    prioritize_description_products,
)

from app.agent.task_manager import (
    create_task,
    update_task,
    transition_task,
    save_message,
    create_conversation,
    get_conversation_messages,
    validate_conversation,
    get_active_task,
    get_task,
    get_latest_task,
    get_conversation_tasks,
)

from app.agent.confirmation import (
    confirm_merchant_task,
    process_next_product,
)

from app.agent.intent_router import classify_message, extract_product_limit

from app.agent.service import (
    approve_description_proposal,
    approve_description_proposal_bound,
    create_shopify_facts_proposal,
    create_shopify_facts_proposal_for_task,
    get_proposal_details,
    get_proposal_status,
    reject_description_proposal,
    reject_description_proposal_bound,
    search_products_by_name,
    verify_proposal_update,
    verify_proposal_update_bound,
)
from app.agent.workflows.decisions import (
    is_approve as _is_approve,
    is_no as _is_no,
    is_reject as _is_reject,
    is_retry_research as _is_retry_research,
    is_yes as _is_yes,
    normalize_message as _normalize_message,
    update_proposal_decision as _update_proposal_decision,
)
from app.agent.workflows.product_selection import (
    is_selected_products_proposal_request as _is_selected_products_proposal_request,
    selected_candidates_from_suggestion_task as _selected_candidates_from_suggestion_task,
)
from app.agent.workflows.catalog_suggestions import (
    answer_catalog_suggestions as _answer_catalog_suggestions_impl,
    start_selected_products_proposal_workflow as _start_selected_products_proposal_workflow_impl,
)
from app.agent.workflows.proposal_approval import (
    handle_pending_proposal as _handle_pending_proposal,
)
from app.agent.workflows.evidence_response import (
    format_stored_evidence_response,
)
from app.agent.workflows.active_task import (
    handle_active_task as _handle_active_task_impl,
)
from app.agent.workflows.merchant_request import (
    run_merchant_request as _run_merchant_request_impl,
)


def _is_new_catalog_request(message: str) -> bool:
    """True when a message clearly starts fresh catalog-level work."""
    intent = classify_message(message)
    if intent in {"catalog_audit", "catalog_suggestions"}:
        return True
    value = _normalize_message(message)
    if re.search(
        r"\b(improve|optimize|fix|suggest|prepare|inspect|check|find|compare)\b",
        value,
    ):
        return True
    return bool(
        re.search(r"\b(improve|optimize|fix|find|identify)\b", value)
        and re.search(r"\b(my )?(shopify )?(catalog|all products|products)\b", value)
    )
def _scope_repository_function(function, application_id):
    """Return an application-scoped repository callback."""
    if application_id is None:
        return function

    def scoped(*args, **kwargs):
        kwargs["application_id"] = application_id
        return function(*args, **kwargs)

    return scoped

def _task_result(task: dict) -> dict:
    result = task.get("result") or {}

    if not isinstance(result, dict):
        return {}

    return result

def _save_response(
    task_id: str,
    conversation_id: str,
    message: str,
    status: str,
    result: dict,
    *,
    application_id: str | None = None,
):
    scoped_save_message = _scope_repository_function(
        save_message, application_id
    )

    scoped_save_message(
        task_id,
        "agent",
        message,
        conversation_id=conversation_id,
    )

    return {
        "task_id": task_id,
        "conversation_id": conversation_id,
        "status": status,
        "result": {
            **result,
            "message": message,
        },
    }

def _supersede_stale_research_task(
    conversation_id: str,
    new_task_id: str,
    application_id: str | None = None,
):
    """Retire stale conversational workflows without deleting their history."""

    scoped_get_active_task = _scope_repository_function(
        get_active_task, application_id
    )
    scoped_transition_task = _scope_repository_function(
        transition_task, application_id
    )

    previous = scoped_get_active_task(conversation_id)

    if not previous or previous.get("status") not in {
        "research_failed",
        "awaiting_confirmation",
        "awaiting_research_permission",
        "awaiting_product_selection",
        "awaiting_proposal_approval",
        "awaiting_next_product",
    }:
        return

    previous_status = previous.get("status")
    previous_result = _task_result(previous)

    scoped_transition_task(
        task_id=str(previous.get("_id")),
        expected_status=previous_status,
        new_status="superseded",
        result={
            **previous_result,
            "previous_status": previous_status,
            "superseded_by_task_id": new_task_id,
            "message": (
                "This task remains in conversation history and was superseded "
                "by a newer merchant request. Any saved proposal remains in "
                "MongoDB and no Shopify mutation was performed by superseding it."
            ),
        },
    )

async def _start_selected_products_proposal_workflow(
    message: str,
    conversation_id: str,
    source_task: dict,
    candidates: list,
    application_id: str | None = None,
):
    scoped = lambda function: _scope_repository_function(
        function, application_id
    )

    return await _start_selected_products_proposal_workflow_impl(
        message,
        conversation_id,
        source_task,
        candidates,
        create_task_fn=scoped(create_task),
        update_task_fn=scoped(update_task),
        save_message_fn=scoped(save_message),
        supersede_fn=lambda conversation_id, new_task_id: (
            _supersede_stale_research_task(
                conversation_id,
                new_task_id,
                application_id=application_id,
            )
        ),
    )
async def _answer_catalog_suggestions(
    message: str,
    conversation_id: str,
    requested_limit: int | None = None,
    application_id: str | None = None,
):
    scoped = lambda function: _scope_repository_function(
        function, application_id
    )

    return await _answer_catalog_suggestions_impl(
        message,
        conversation_id,
        requested_limit,
        create_task_fn=scoped(create_task),
        update_task_fn=scoped(update_task),
        save_message_fn=scoped(save_message),
        supersede_fn=lambda conversation_id, new_task_id: (
            _supersede_stale_research_task(
                conversation_id,
                new_task_id,
                application_id=application_id,
            )
        ),
        audit_catalog_fn=audit_catalog_tool,
        get_suggestions_fn=get_suggestions_tool,
    )

async def _approve_proposal_action(proposal_id: str, **action_context):
    if action_context:
        return await approve_description_proposal_bound(
            proposal_id,
            **action_context,
        )
    return await approve_description_proposal(proposal_id)


def _reject_proposal_action(proposal_id: str, **action_context):
    if action_context:
        return reject_description_proposal_bound(
            proposal_id,
            **action_context,
        )
    return reject_description_proposal(proposal_id)


async def _verify_proposal_action(proposal_id: str, **action_context):
    if action_context:
        return await verify_proposal_update_bound(
            proposal_id,
            **action_context,
        )
    return await verify_proposal_update(proposal_id)

async def _handle_active_task(
    message: str,
    conversation_id: str,
    active_task: dict,
    application_id: str | None = None,
):
    scoped = lambda function: _scope_repository_function(
        function, application_id
    )

    return await _handle_active_task_impl(
        message,
        conversation_id,
        active_task,
        classify_message_fn=classify_message,
        task_result_fn=_task_result,
        save_response_fn=lambda *args, **kwargs: _save_response(
            *args,
            **kwargs,
            application_id=application_id,
        ),
        get_task_fn=scoped(get_task),
        confirm_fn=lambda **kwargs: confirm_merchant_task(
            **kwargs,
            application_id=application_id,
        ),
        transition_fn=scoped(transition_task),
        is_new_catalog_request_fn=_is_new_catalog_request,
        is_retry_research_fn=_is_retry_research,
        is_approve_fn=_is_approve,
        is_yes_fn=_is_yes,
        is_no_fn=_is_no,
        is_reject_fn=_is_reject,
        approve_proposal_fn=_approve_proposal_action,
        reject_proposal_fn=_reject_proposal_action,
        verify_proposal_fn=_verify_proposal_action,
        update_decision_fn=_update_proposal_decision,
        pending_proposal_fn=_handle_pending_proposal,
        normalize_message_fn=_normalize_message,
        process_next_product_fn=lambda task_id: process_next_product(
            task_id,
            application_id=application_id,
        ),
        format_evidence_response_fn=format_stored_evidence_response,
    )
async def run_merchant_agent(
    message: str,
    conversation_id: str | None = None,
    application_id: str | None = None,
):
    scoped = lambda function: _scope_repository_function(
        function, application_id
    )

    return await _run_merchant_request_impl(
        message,
        conversation_id,
        validate_conversation_fn=scoped(validate_conversation),
        classify_message_fn=classify_message,
        save_message_fn=scoped(save_message),
        create_conversation_fn=scoped(create_conversation),
        extract_product_limit_fn=extract_product_limit,
        answer_catalog_suggestions_fn=lambda *args, **kwargs: (
            _answer_catalog_suggestions(
                *args,
                **kwargs,
                application_id=application_id,
            )
        ),
        is_selected_products_proposal_request_fn=_is_selected_products_proposal_request,
        get_latest_task_fn=scoped(get_latest_task),
        get_conversation_tasks_fn=scoped(get_conversation_tasks),
        selected_candidates_from_suggestion_task_fn=_selected_candidates_from_suggestion_task,
        start_selected_products_proposal_workflow_fn=lambda *args, **kwargs: (
            _start_selected_products_proposal_workflow(
                *args,
                **kwargs,
                application_id=application_id,
            )
        ),
        get_active_task_fn=scoped(get_active_task),
        task_result_fn=_task_result,
        handle_active_task_fn=lambda *args, **kwargs: _handle_active_task(
            *args,
            **kwargs,
            application_id=application_id,
        ),
        get_conversation_messages_fn=scoped(get_conversation_messages),
        understand_merchant_request_fn=understand_merchant_request,
        normalize_message_fn=_normalize_message,
        create_task_fn=scoped(create_task),
        supersede_stale_research_task_fn=lambda conversation_id, new_task_id: (
            _supersede_stale_research_task(
                conversation_id,
                new_task_id,
                application_id=application_id,
            )
        ),
        update_task_fn=scoped(update_task),
        audit_catalog_tool_fn=audit_catalog_tool,
        prioritize_description_products_fn=prioritize_description_products,
        inspect_product_tool_fn=inspect_product_tool,
        get_suggestions_tool_fn=get_suggestions_tool,
        search_products_by_name_fn=search_products_by_name,
        transition_task_fn=scoped(transition_task),
        create_shopify_facts_proposal_fn=create_shopify_facts_proposal_for_task,
        get_proposal_status_fn=get_proposal_status,
        get_proposal_details_fn=get_proposal_details,
    )