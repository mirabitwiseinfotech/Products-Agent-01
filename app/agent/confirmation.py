
from app.agent.task_manager import (
    get_task,
    transition_task,
    save_message,
)
from app.agent.service import create_description_proposal
from app.agent.workflows.candidates import get_candidates as _get_candidates
from app.agent.workflows.next_product import (
    process_next_product as _process_next_product,
)
import re


def _safe_failure_detail(exc: Exception) -> str:
    """Return a useful error detail without exposing common credentials."""
    detail = str(exc).strip() or type(exc).__name__
    detail = re.sub(
        r"(?i)(api[_ -]?key|access[_ -]?token|password|authorization)(\s*[:=]\s*)[^\s,;]+",
        r"\1\2[redacted]",
        detail,
    )
    detail = re.sub(
        r"\b(?:shpat|shpca|shpss|shpua|AIza)[A-Za-z0-9_-]{10,}\b",
        "[redacted]",
        detail,
    )
    return detail[:400]


async def confirm_merchant_task(
    task_id: str,
    approved: bool,
    application_id: str | None = None,
):
    """
    Start or decline the research stage for a catalog improvement task.

    Merchant permission here authorizes research and proposal preparation
    only. It never authorizes a Shopify product update.
    """

    task = get_task(task_id, application_id=application_id)

    if not task:
        raise ValueError("Agent task not found.")

    if task.get("plan", {}).get("task_type") != "improve_catalog":
        raise ValueError(
            "This task does not support catalog improvement confirmation."
        )

    permission_status = task.get("status")
    if permission_status not in {
        "awaiting_confirmation",
        "awaiting_research_permission",
    }:
        raise ValueError(
            "This task is not waiting for merchant confirmation. "
            "It may already have been processed."
        )

    conversation_id = task.get("conversation_id")

    if not approved:
        result = {
            "message": (
                "Research was declined. No product changes were made."
            ),
            "shopify_updated": False,
            "approval_required": True,
        }

        # Only one request can claim the pending confirmation.
        claimed_task = transition_task(
            task_id=task_id,
            expected_status=permission_status,
            new_status="declined",
            result=result,
            application_id=application_id,
        )

        if not claimed_task:
            raise ValueError(
                "This task has already been processed by another request."
            )

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": "declined",
            "result": result,
        }

    candidates = _get_candidates(task)

    if not candidates:
        result = {
            "message": (
                "There are no valid product candidates to research. "
                "No Shopify changes were made."
            ),
            "proposals": [],
            "failures": [],
            "shopify_updated": False,
            "approval_required": True,
        }

        claimed_task = transition_task(
            task_id=task_id,
            expected_status=permission_status,
            new_status="completed",
            result=result,
            application_id=application_id,
        )

        if not claimed_task:
            raise ValueError(
                "This task has already been processed by another request."
            )

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": "completed",
            "result": result,
        }

    # Atomically claim the task before starting any research.
    # A second request cannot start the same task at the same time.
    claimed_task = transition_task(
        task_id=task_id,
        expected_status=permission_status,
        new_status="research_in_progress",
        result={
            "message": "Research permission received.",
            "description_candidates": candidates,
            "current_candidate_index": 0,
            "proposals": [],
            "failures": [],
            "shopify_updated": False,
            "approval_required": True,
        },
        application_id=application_id,
    )

    if not claimed_task:
        raise ValueError(
            "This task has already been claimed by another request. "
            "Please refresh the conversation."
        )

    # IMPORTANT:
    # Only the first candidate is processed.
    # The remaining candidates are saved for later merchant requests.
    candidate = candidates[0]
    product_id = candidate.get("product_id")

    try:
        proposal = await create_description_proposal(product_id)

        proposal_summary = {
            "proposal_id": proposal.get("proposal_id"),
            "product_id": proposal.get("product_id"),
            "product_title": proposal.get("product_title"),
            "approval_status": proposal.get("approval_status"),
            "research_status": proposal.get("research_status"),
            "evidence_status": proposal.get("evidence_status"),
            "current_values": proposal.get("current_values", {}),
            "proposed_updates": proposal.get("proposed_updates", {}),
            "evidence": proposal.get("evidence", {}),
            "research": proposal.get("research", {}),
            "missing_information": proposal.get("missing_information", []),
            "explanations": proposal.get("explanations", []),
            "field_reasons": proposal.get("field_reasons", {}),
            "audit": proposal.get("audit", {}),
        }

        result = {
            "message": (
                "I prepared a proposal for one product. "
                "Please review it before deciding whether to approve it. "
                "I have not updated Shopify."
            ),
            "description_candidates": candidates,
            "current_candidate_index": 0,
            "current_product_id": product_id,
            "current_product_title": proposal.get("product_title") or candidate.get("product_title"),
            "current_proposal_id": proposal.get("proposal_id"),
            "proposals": [proposal_summary],
            "failures": [],
            "next_action": "merchant_review_and_individual_proposal_approval",
            "research_implemented": True,
            "shopify_updated": False,
            "approval_required": True,
            "remaining_products": len(candidates) - 1,
        }

        saved_task = transition_task(
            task_id=task_id,
            expected_status="research_in_progress",
            new_status="awaiting_proposal_approval",
            result=result,
            application_id=application_id,
        )
        if not saved_task:
            raise RuntimeError(
                "The proposal was prepared, but the task state changed before it could be saved. "
                "No Shopify changes were made."
            )

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": "awaiting_proposal_approval",
            "result": result,
        }

    except Exception as exc:
        research = getattr(exc, "research", {}) or {}
        evidence = getattr(exc, "evidence", {}) or {}
        product_title = (
            getattr(exc, "product_title", None)
            or candidate.get("product_title")
            or "Selected product"
        )
        missing_information = (
            evidence.get("missing_information", [])
            if isinstance(evidence, dict)
            else []
        )
        if not missing_information:
            missing_information = [
                "Research did not produce enough validated, product-specific evidence to prepare a safe description proposal."
            ]
        result = {
            "message": (
                f"I could not prepare a safe proposal for {product_title}. "
                f"Reason: {_safe_failure_detail(exc)} "
                "I have retained the research results and evidence assessment where available. "
                "No Shopify changes were made."
            ),
            "description_candidates": candidates,
            "current_candidate_index": 0,
            "current_product_id": product_id,
            "current_product_title": product_title,
            "research": research,
            "evidence": evidence,
            "missing_information": missing_information,
            "proposals": [],
            "failures": [
                {
                    "product_id": product_id,
                    "product_title": product_title,
                    "message": _safe_failure_detail(exc),
                    "error_type": type(exc).__name__,
                    "research_status": research.get("research_status") if isinstance(research, dict) else None,
                    "evidence_status": evidence.get("validation_status") if isinstance(evidence, dict) else None,
                    "research": research,
                    "evidence": evidence,
                    "missing_information": missing_information,
                }
            ],
            "next_action": "review_evidence_or_retry_research",
            "shopify_updated": False,
            "approval_required": True,
        }

        transition_task(
            task_id=task_id,
            expected_status="research_in_progress",
            new_status="research_failed",
            result=result,
            application_id=application_id,
        )

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": "research_failed",
            "result": result,
        }


async def process_next_product(
    task_id: str,
    application_id: str | None = None,
):
    return await _process_next_product(
        task_id,
        get_task_fn=lambda task_id: get_task(
            task_id,
            application_id=application_id,
        ),
        transition_task_fn=lambda **kwargs: transition_task(
            **kwargs,
            application_id=application_id,
        ),
        save_message_fn=lambda *args, **kwargs: save_message(
            *args,
            **kwargs,
            application_id=application_id,
        ),
        create_description_proposal_fn=create_description_proposal,
        safe_failure_detail_fn=_safe_failure_detail,
        get_candidates_fn=_get_candidates,
    )

