"""Process the next product in an approved or rejected workflow."""

async def process_next_product(
    task_id: str,
    *,
    get_task_fn,
    transition_task_fn,
    save_message_fn,
    create_description_proposal_fn,
    safe_failure_detail_fn,
    get_candidates_fn,
):
    """
    Process exactly one next product after the previous proposal
    has been approved or rejected.
    """

    task = get_task_fn(task_id)

    if not task:
        raise ValueError("Agent task not found.")

    if task.get("status") != "awaiting_next_product":
        raise ValueError(
            "This task is not waiting for the next product decision."
        )

    result = task.get("result") or {}
    candidates = get_candidates_fn(task)

    current_index = result.get("current_candidate_index", 0)

    if not isinstance(current_index, int):
        raise ValueError("Invalid candidate index.")

    next_index = current_index + 1

    if next_index >= len(candidates):
        completed_result = {
            **result,
            "message": (
                "All products in this research workflow have been "
                "processed. No additional products remain."
            ),
            "next_action": "none",
            "remaining_products": 0,
        }

        completed_task = transition_task_fn(
            task_id=task_id,
            expected_status="awaiting_next_product",
            new_status="completed",
            result=completed_result,
        )

        if not completed_task:
            raise ValueError(
                "The workflow was already updated by another request."
            )

        save_message_fn(
            task_id,
            "agent",
            completed_result["message"],
            conversation_id=task.get("conversation_id"),
        )

        return {
            "task_id": task_id,
            "conversation_id": task.get("conversation_id"),
            "status": "completed",
            "result": completed_result,
        }

    candidate = candidates[next_index]
    product_id = candidate.get("product_id")

    claimed_result = {
        **result,
        "message": "Starting research for the next product.",
        "current_candidate_index": next_index,
        "current_product_id": product_id,
        "current_product_title": candidate.get("product_title"),
        "current_proposal_id": None,
        "next_action": "research_next_product",
        "remaining_products": len(candidates) - next_index,
        "shopify_updated": result.get("shopify_updated", False),
    }

    claimed_task = transition_task_fn(
        task_id=task_id,
        expected_status="awaiting_next_product",
        new_status="research_in_progress",
        result=claimed_result,
    )

    if not claimed_task:
        raise ValueError(
            "The next product has already been claimed. "
            "Please refresh the conversation."
        )

    try:
        proposal = await create_description_proposal_fn(product_id)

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

        previous_proposals = result.get("proposals", [])

        updated_proposals = previous_proposals + [proposal_summary]

        new_result = {
            **claimed_result,
            "message": (
                "I prepared a proposal for the next product. "
                "Please review it before deciding whether to approve it. "
                "I have not updated Shopify."
            ),
            "current_proposal_id": proposal.get("proposal_id"),
            "proposals": updated_proposals,
            "next_action": (
                "merchant_review_and_individual_proposal_approval"
            ),
            "shopify_updated": False,
            "approval_required": True,
            "remaining_products": len(candidates) - next_index - 1,
        }

        updated_task = transition_task_fn(
            task_id=task_id,
            expected_status="research_in_progress",
            new_status="awaiting_proposal_approval",
            result=new_result,
        )

        if not updated_task:
            raise ValueError(
                "The research result could not be saved to the task."
            )

        save_message_fn(
            task_id,
            "agent",
            new_result["message"],
            conversation_id=task.get("conversation_id"),
        )

        return {
            "task_id": task_id,
            "conversation_id": task.get("conversation_id"),
            "status": "awaiting_proposal_approval",
            "result": new_result,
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
        ) or ["Research did not produce enough validated, product-specific evidence to prepare a safe proposal."]
        failed_result = {
            **claimed_result,
            "current_product_title": product_title,
            "research": research,
            "evidence": evidence,
            "missing_information": missing_information,
            "message": (
                f"I could not prepare a safe proposal for {product_title}. "
                f"Reason: {safe_failure_detail_fn(exc)} "
                "The available research and evidence assessment have been retained. "
                "No Shopify changes were made."
            ),
            "failures": result.get("failures", []) + [
                {
                    "product_id": product_id,
                    "product_title": product_title,
                    "message": safe_failure_detail_fn(exc),
                    "error_type": type(exc).__name__,
                    "research_status": research.get("research_status") if isinstance(research, dict) else None,
                    "evidence_status": evidence.get("validation_status") if isinstance(evidence, dict) else None,
                    "research": research,
                    "evidence": evidence,
                    "missing_information": missing_information,
                }
            ],
            "next_action": "review_evidence_or_retry_research",
            "approval_required": True,
        }

        failed_task = transition_task_fn(
            task_id=task_id,
            expected_status="research_in_progress",
            new_status="research_failed",
            result=failed_result,
        )

        if failed_task:
            save_message_fn(
                task_id,
                "agent",
                failed_result["message"],
                conversation_id=task.get("conversation_id"),
            )

        return {
            "task_id": task_id,
            "conversation_id": task.get("conversation_id"),
            "status": "research_failed",
            "result": failed_result,
        }
