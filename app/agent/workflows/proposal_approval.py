"""Merchant approval and rejection handling for one product proposal."""

from app.agent.workflows.shopify_change_response import (
    format_verified_shopify_changes,
)


async def handle_pending_proposal(
    message: str,
    conversation_id: str,
    active_task: dict,
    *,
    approve_fn,
    reject_fn,
    verify_fn,
    transition_fn,
    get_task_fn,
    save_response_fn,
    task_result_fn,
    is_approve_fn,
    is_reject_fn,
    update_decision_fn,
):
    task_id = str(active_task.get("_id"))
    task_status = active_task.get("status")
    task_result = task_result_fn(active_task)

    # 4. Merchant approves or rejects one proposal
    # --------------------------------------------------

    if task_status == "awaiting_proposal_approval":

        proposal_id = task_result.get("current_proposal_id")

        if not proposal_id:
            return save_response_fn(
                task_id,
                conversation_id,
                (
                    "I could not find the pending proposal for this task. "
                    "I have not made any Shopify changes. Please check "
                    "the task before continuing."
                ),
                task_status,
                task_result,
            )

        # The MongoDB proposal is authoritative for product, version, and
        # fields. Bind by task only; copied task summaries may be stale.
        action_context = {"task_id": task_id}

        # ----------------------------------------------
        # 4A. Explicit proposal approval
        # ----------------------------------------------

        if is_approve_fn(message):

            try:
                approval_result = await approve_fn(
                    proposal_id,
                    **action_context,
                )
            except Exception as approval_error:
                # If the Shopify mutation may have started, reconcile by
                # reading Shopify. Never retry a possibly completed write.
                try:
                    approval_result = await verify_fn(
                        proposal_id,
                        **action_context,
                    )
                except ValueError:
                    # The service confirmed that no verification state exists
                    # (for example, validation failed before a Shopify write).
                    return save_response_fn(
                        task_id,
                        conversation_id,
                        (
                            "I could not approve this proposal: "
                            f"{approval_error} "
                            "No automatic retry was performed. Review the proposal status before trying again."
                        ),
                        task_status,
                        task_result,
                    )
                except Exception as verification_error:
                    verification_result = {
                        **update_decision_fn(
                            task_result,
                            proposal_id,
                            "verification_required",
                        ),
                        "approval_error_type": type(approval_error).__name__,
                        "approval_error": str(approval_error),
                        "verification_error_type": type(verification_error).__name__,
                        "verification_error": str(verification_error),
                        "next_action": "manual_update_verification",
                        "shopify_updated": False,
                    }
                    transition_fn(
                        task_id=task_id,
                        expected_status="awaiting_proposal_approval",
                        new_status="verification_required",
                        result=verification_result,
                    )
                    current_task = get_task_fn(task_id) or active_task
                    return save_response_fn(
                        task_id,
                        conversation_id,
                        (
                            "The Shopify update result is uncertain and could not be verified. "
                            "I will not retry it. Please review the product and task status before taking further action."
                        ),
                        current_task.get("status", "verification_required"),
                        task_result_fn(current_task),
                    )

                if (
                    approval_result.get("approval_status") != "approved"
                    or approval_result.get("verified") is not True
                ):
                    verification_task_result = {
                        **update_decision_fn(
                            task_result,
                            proposal_id,
                            approval_result.get("lifecycle_status")
                            or approval_result.get(
                                "approval_status",
                                "verification_required",
                            ),
                        ),
                        "approval_result": approval_result,
                        "next_action": "manual_update_verification",
                        "shopify_updated": False,
                    }
                    failed = (
                        approval_result.get("lifecycle_status")
                        or approval_result.get("approval_status")
                    ) == "verification_failed"
                    verification_task_result["next_action"] = (
                        "create_new_proposal"
                        if failed
                        else "manual_update_verification"
                    )
                    transition_fn(
                        task_id=task_id,
                        expected_status="awaiting_proposal_approval",
                        new_status=(
                            "verification_failed"
                            if failed
                            else "verification_required"
                        ),
                        result=verification_task_result,
                    )
                    current_task = get_task_fn(task_id) or active_task
                    return save_response_fn(
                        task_id,
                        conversation_id,
                        approval_result.get(
                            "message",
                            "The Shopify update could not be verified. I will not retry it automatically.",
                        ),
                        current_task.get(
                            "status",
                            "verification_failed" if failed else "verification_required",
                        ),
                        task_result_fn(current_task),
                    )

            if not isinstance(approval_result, dict):
                approval_result = {
                    "message": str(approval_result),
                }

            approval_status = approval_result.get("approval_status")

            # An uncertain Shopify update must be verified.
            # Never retry it automatically.
            if approval_status in {
                "verification_required",
                "verification_failed",
                "update_started",
            }:
                verification_result = {
                    **update_decision_fn(
                        task_result,
                        proposal_id,
                        approval_result.get("lifecycle_status")
                        or approval_status,
                    ),
                    "approval_result": approval_result,
                    "shopify_updated": False,
                    "next_action": "verify_current_proposal",
                }

                failed = (
                    approval_result.get("lifecycle_status")
                    or approval_status
                ) == "verification_failed"
                verification_result["next_action"] = (
                    "create_new_proposal"
                    if failed
                    else "verify_current_proposal"
                )
                transition_fn(
                    task_id=task_id,
                    expected_status="awaiting_proposal_approval",
                    new_status=(
                        "verification_failed"
                        if failed
                        else "verification_required"
                    ),
                    result=verification_result,
                )

                current_task = get_task_fn(task_id) or active_task

                return save_response_fn(
                    task_id,
                    conversation_id,
                    approval_result.get(
                        "message",
                        (
                            "The Shopify update requires verification. "
                            "I will not retry it automatically."
                        ),
                    ),
                    current_task.get(
                        "status",
                        "verification_failed" if failed else "verification_required",
                    ),
                    task_result_fn(current_task),
                )

            # Advance only when the service confirms approval
            # and successful Shopify verification.
            if (
                approval_status != "approved"
                or approval_result.get("verified") is not True
            ):
                return save_response_fn(
                    task_id,
                    conversation_id,
                    approval_result.get(
                        "message",
                        (
                            "The proposal was not confirmed as successfully "
                            "applied. The workflow has not advanced."
                        ),
                    ),
                    task_status,
                    task_result,
                )

            updated_result = {
                **update_decision_fn(
                    task_result,
                    proposal_id,
                    "approved",
                ),
                "approval_result": approval_result,
                "shopify_updated": True,
                "next_action": "merchant_decides_next_product",
            }

            claimed = transition_fn(
                task_id=task_id,
                expected_status="awaiting_proposal_approval",
                new_status="awaiting_next_product",
                result=updated_result,
            )

            if not claimed:
                current_task = get_task_fn(task_id) or active_task

                return save_response_fn(
                    task_id,
                    conversation_id,
                    (
                        "Shopify confirmed the proposal update, but the "
                        "workflow state changed concurrently. Please "
                        "refresh before continuing."
                    ),
                    current_task.get("status", "unknown"),
                    task_result_fn(current_task),
                )

            verified_message = format_verified_shopify_changes(
                approval_result,
                updated_result,
                proposal_id,
            )
            return save_response_fn(
                task_id,
                conversation_id,
                verified_message,
                "awaiting_next_product",
                updated_result,
            )

        # ----------------------------------------------
        # 4B. Explicit proposal rejection
        # ----------------------------------------------

        if is_reject_fn(message):

            rejection_result = reject_fn(
                proposal_id,
                **action_context,
            )

            if not isinstance(rejection_result, dict):
                rejection_result = {
                    "message": str(rejection_result),
                }

            rejection_status = rejection_result.get("approval_status")

            # Do not advance unless rejection is confirmed.
            if rejection_status != "rejected":
                return save_response_fn(
                    task_id,
                    conversation_id,
                    rejection_result.get(
                        "message",
                        (
                            "The rejection could not be confirmed. "
                            "The workflow has not advanced."
                        ),
                    ),
                    task_status,
                    task_result,
                )

            updated_result = {
                **update_decision_fn(
                    task_result,
                    proposal_id,
                    "rejected",
                ),
                "rejection_result": rejection_result,
                "shopify_updated": False,
                "next_action": "merchant_decides_next_product",
            }

            claimed = transition_fn(
                task_id=task_id,
                expected_status="awaiting_proposal_approval",
                new_status="awaiting_next_product",
                result=updated_result,
            )

            if not claimed:
                current_task = get_task_fn(task_id) or active_task

                return save_response_fn(
                    task_id,
                    conversation_id,
                    (
                        "The proposal rejection was processed, but the "
                        "workflow state changed concurrently. Please "
                        "refresh before continuing."
                    ),
                    current_task.get("status", "unknown"),
                    task_result_fn(current_task),
                )

            return save_response_fn(
                task_id,
                conversation_id,
                rejection_result.get(
                    "message",
                    (
                        "The proposal was rejected. No Shopify changes "
                        "were made. Would you like me to research "
                        "the next product?"
                    ),
                ),
                "awaiting_next_product",
                updated_result,
            )

        # ----------------------------------------------
        # 4C. Ask merchant for a clear decision
        # ----------------------------------------------

        return save_response_fn(
            task_id,
            conversation_id,
            (
                "I have one product proposal waiting for your decision. "
                "Reply Approve to apply it to Shopify, or Reject to discard it."
            ),
            task_status,
            task_result,
        )

    # --------------------------------------------------
