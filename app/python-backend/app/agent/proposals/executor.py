"""
Proposal executor module.

Responsibilities:
- Explicit merchant proposal approval and rejection execution.
- Store scoping and tenant isolation.
- Allowed-field whitelist enforcement before GraphQL mutation execution.
- Pre-mutation state recording (update_started / mutation_in_progress).
- Execution of Shopify update_product_fields mutation.
- Read-back verification and status transitions (verified / verification_failed / verification_required).
- Proposal rejection handling without mutating Shopify.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId

from app.agent.proposals.builder import APPROVABLE_PRODUCT_FIELDS
from app.agent.proposals.verifier import (
    _compare_approved_fields,
    _flatten_approved_fields,
    _normalize_shopify_product_id,
    _proposal_matches_shopify_product,
    _resolve_proposal_store,
    _validate_proposal_action_context,
    invalidate_audit_cache_for_product,
    proposal_lifecycle_status,
    verify_proposal_update,
)


async def approve_description_proposal(
    proposal_id: str,
    *,
    shopify_client,
    proposal_collection,
    settings,
    task_id: str | None = None,
    product_id: str | None = None,
    proposal_version: int | None = None,
    approved_fields: dict | None = None,
    application_id: str | None = None,
    shop_domain: str | None = None,
    confirm_identity_change: bool = False,
) -> dict[str, Any]:
    try:
        object_id = ObjectId(proposal_id)
    except (InvalidId, TypeError):
        raise ValueError("Invalid proposal ID.")

    resolved_store = _resolve_proposal_store(shop_domain, shopify_client, settings)
    proposal_filter = {
        "_id": object_id,
        "store": resolved_store,
    }
    if application_id:
        proposal_filter["application_id"] = application_id
    proposal = proposal_collection.find_one(proposal_filter)
    if not proposal:
        raise ValueError("Proposal not found.")
    _validate_proposal_action_context(
        proposal,
        proposal_id,
        task_id=task_id,
        product_id=product_id,
        proposal_version=proposal_version,
        approved_fields=approved_fields,
    )
    # Return the saved result when this proposal is already verified.
    # Do not send another Shopify mutation.
    if (
        proposal.get("approval_status") == "approved"
        and proposal_lifecycle_status(proposal) == "verified"
    ):
        return {
            "message": "This proposal was already approved and verified.",
            "approval_status": "approved",
            "lifecycle_status": "verified",
            "verified": True,
            "idempotent": True,
            "product": proposal.get("updated_product"),
            "field_results": proposal.get("field_results", {}),
        }

    proposal_status = proposal.get("approval_status")
    lifecycle_status = proposal_lifecycle_status(proposal)
    if proposal_status in {"rejected", "declined"} or lifecycle_status in {"rejected", "declined"}:
        raise ValueError("This proposal has already been rejected and cannot be approved.")

    requires_sep = bool(
        proposal.get("requires_separate_approval")
        or (proposal.get("seo_metadata") or {}).get("requires_separate_approval")
    )
    if requires_sep and not confirm_identity_change:
        raise ValueError("This proposal modifies product identity/keywords and requires explicit confirmation.")

    claimed_from_status = proposal_status
    claimed_from_lifecycle = lifecycle_status
    if proposal_status == "pending" and lifecycle_status not in {"pending", "stale"}:
        raise ValueError(
            "Proposal lifecycle state conflicts with its pending status. "
            "Refresh the saved proposal before acting."
        )

    proposed_updates = proposal.get("proposed_updates") or {}
    product_id = proposal.get("product_id")
    approved_values = _flatten_approved_fields(proposed_updates)

    if proposal_status in {"pending", "stale"}:
        claim_filter = {
            **proposal_filter,
            "approval_status": proposal_status,
            "product_id": product_id,
            "proposed_updates": proposed_updates,
        }
        if "lifecycle_status" in proposal and proposal["lifecycle_status"] in {"pending", "stale"}:
            claim_filter["lifecycle_status"] = proposal["lifecycle_status"]
    elif proposal_status == "approved" and lifecycle_status == "approved":
        already_started_or_applied = any(
            proposal.get(key) is not None
            for key in (
                "shopify_update_started_at",
                "mutation_result",
                "mutation_response",
                "mutation_user_errors",
                "mutation_graphql_errors",
                "mutation_error",
                "mutation_errors",
                "mutation_completed_at",
                "mutation_fields",
                "approval_snapshot",
                "verification_result",
                "verification_error",
                "verification_required_at",
                "verified_at",
                "observed_product",
                "field_results",
            )
        )
        if (
            proposal.get("approved_product_id") != product_id
            or proposal.get("approved_fields") != approved_values
            or already_started_or_applied
        ):
            raise ValueError(
                "The saved proposal is not an approved, unapplied proposal. "
                "No Shopify mutation was sent."
            )
        claim_filter = {
            **proposal_filter,
            "approval_status": "approved",
            "lifecycle_status": "approved",
            "product_id": product_id,
            "proposed_updates": proposed_updates,
            "approved_product_id": product_id,
            "approved_fields": approved_values,
        }
    else:
        raise ValueError(
            f"Proposal cannot be approved from status '{lifecycle_status}'. "
            "No Shopify mutation was sent."
        )

    if "proposal_version" in proposal:
        claim_filter["proposal_version"] = proposal["proposal_version"]

    claim = proposal_collection.update_one(
        claim_filter,
        {
            "$set": {
                "approval_status": "approving",
                "lifecycle_status": "approved",
                "approval_started_at": datetime.now(timezone.utc),
                "approved_at": datetime.now(timezone.utc),
                "approved_product_id": proposal.get("product_id"),
                "approved_fields": _flatten_approved_fields(
                    proposal.get("proposed_updates") or {}
                ),
            }
        },
    )

    if claim.modified_count != 1:
        existing = proposal_collection.find_one(proposal_filter)
        if not existing:
            raise ValueError("Proposal not found.")
        existing_status = existing.get("approval_status")
        if (
            existing_status == "approved"
            and (
                existing.get("lifecycle_status") == "verified"
                or existing.get("verification_result") == "matched"
            )
        ):
            return {
                "message": "This proposal was already approved and verified.",
                "approval_status": "approved",
                "lifecycle_status": "verified",
                "verified": True,
                "idempotent": True,
                "product": existing.get("updated_product"),
                "field_results": existing.get("field_results", {}),
            }
        if existing_status in {
            "verification_required",
            "verification_failed",
        }:
            raise ValueError(
                f"Proposal is {existing.get('lifecycle_status') or existing_status}; "
                "use read-only verification if required. "
                "No Shopify mutation was sent."
            )
        if existing_status == "update_started":
            raise ValueError(
                "The Shopify mutation has started but its outcome is not "
                "recorded yet. Do not approve again; use the verification "
                "endpoint to perform a read-only reconciliation."
            )
        if existing_status == "approving":
            raise ValueError(
                "Proposal approval is already in progress. "
                "Wait for it to finish; do not submit another approval."
            )
        raise ValueError(
            f"Proposal cannot be approved from status "
            f"'{existing_status}'."
        )

    update_started = False
    mutation_result = None

    try:
        proposal = proposal_collection.find_one(proposal_filter)
        if not proposal:
            raise ValueError("Proposal not found.")

        product_id = proposal.get("product_id")
        proposed_updates = proposal.get("proposed_updates") or {}
        original_values = proposal.get("current_values") or {}

        if not product_id:
            raise ValueError(
                "The saved proposal has no product ID. "
                "No Shopify mutation was sent."
            )

        if not isinstance(proposed_updates, dict) or not proposed_updates:
            raise ValueError(
                "The saved proposal has no valid approved fields. "
                "No Shopify mutation was sent."
            )

        invalid_fields = set(proposed_updates) - APPROVABLE_PRODUCT_FIELDS
        if invalid_fields:
            raise ValueError(
                "Proposal contains fields that cannot be changed: "
                + ", ".join(sorted(invalid_fields))
            )

        seo_updates = proposed_updates.get("seo")
        if seo_updates is not None and (
            not isinstance(seo_updates, dict)
            or set(seo_updates) - {"title", "description"}
        ):
            raise ValueError("Proposal contains unsupported SEO fields.")

        current_product = await shopify_client.get_product_by_id(product_id)
        expected_product_gid = _normalize_shopify_product_id(
            shopify_client,
            product_id,
        )
        if current_product.get("id") != expected_product_gid:
            raise RuntimeError("Shopify product ID mismatch.")

        current_seo = current_product.get("seo") or {}
        current_values = {
            "title": current_product.get("title") or "",
            "descriptionHtml": current_product.get("descriptionHtml") or "",
            "productType": current_product.get("productType") or "",
            "tags": current_product.get("tags") or [],
            "seo_title": current_seo.get("title") or "",
            "seo_description": current_seo.get("description") or "",
        }

        stale_fields = []
        for field in proposed_updates:
            if field == "seo":
                for seo_field in proposed_updates["seo"]:
                    original_key = (
                        "seo_title" if seo_field == "title"
                        else "seo_description"
                    )
                    orig_val = original_values.get(original_key)
                    curr_val = current_values.get(original_key)
                    proposed_seo_val = proposed_updates["seo"].get(seo_field)
                    if (
                        orig_val is not None
                        and orig_val != ""
                        and curr_val != orig_val
                        and curr_val != proposed_seo_val
                    ):
                        stale_fields.append(original_key)
            elif field in current_values:
                original = original_values.get(field)
                current = current_values.get(field)
                if field == "tags":
                    original = sorted(str(x).casefold() for x in (original or []))
                    current = sorted(str(x).casefold() for x in (current or []))
                    proposed_tags = sorted(str(x).casefold() for x in (proposed_updates.get("tags") or []))
                    if original and current != original and current != proposed_tags:
                        stale_fields.append(field)
                else:
                    proposed_field_val = proposed_updates.get(field)
                    if (
                        original is not None
                        and original != ""
                        and current != original
                        and current != proposed_field_val
                    ):
                        stale_fields.append(field)

        if stale_fields:
            proposal_collection.update_one(
                {
                    **proposal_filter,
                    "approval_status": "approving",
                },
                {
                    "$set": {
                        "approval_status": "stale",
                        "lifecycle_status": "stale",
                        "stale_fields": stale_fields,
                        "stale_detected_at": datetime.now(timezone.utc),
                    }
                },
            )
            raise ValueError(
                "Product fields changed after proposal creation: "
                + ", ".join(stale_fields)
                + ". The saved proposal was not applied."
            )

        # Persist this state BEFORE making the network mutation. If the
        # request times out, we must assume Shopify may have applied it.
        started_filter = {
            **proposal_filter,
            "approval_status": "approving",
            "product_id": product_id,
            "proposed_updates": proposed_updates,
        }
        if "proposal_version" in proposal:
            started_filter["proposal_version"] = proposal["proposal_version"]
        started = proposal_collection.update_one(
            started_filter,
            {
                "$set": {
                    "approval_status": "update_started",
                    "lifecycle_status": "mutation_in_progress",
                    "shopify_update_started_at": datetime.now(timezone.utc),
                    "proposal_version": proposal.get("proposal_version", 1),
                    "mutation_fields": sorted(proposed_updates),
                    "approved_product_id": product_id,
                    "approved_fields": _flatten_approved_fields(proposed_updates),
                    "approval_snapshot": {
                        "proposal_id": str(proposal_id),
                        "product_id": product_id,
                        "proposal_version": proposal.get("proposal_version", 1),
                        "fields": proposed_updates,
                    },
                }
            },
        )
        if started.modified_count != 1:
            raise RuntimeError(
                "Could not safely mark the proposal before Shopify update. "
                "No Shopify mutation was sent."
            )

        update_started = True

        mutation_result = await shopify_client.update_product_fields(
            product_id=product_id,
            updates=proposed_updates,
            return_response=True,
        )
        mutation_product = mutation_result.get("product")
        mutation_response = mutation_result.get("response")
        mutation_user_errors = mutation_result.get("user_errors")
        mutation_graphql_errors = mutation_result.get("graphql_errors")
        mutation_saved = proposal_collection.update_one(
            {
                **proposal_filter,
                "approval_status": "update_started",
            },
            {
                "$set": {
                    "mutation_result": mutation_product,
                    "mutation_response": mutation_response,
                    "mutation_user_errors": mutation_user_errors,
                    "mutation_graphql_errors": mutation_graphql_errors,
                    "mutation_completed_at": datetime.now(timezone.utc),
                }
            },
        )
        if mutation_saved.modified_count != 1:
            raise RuntimeError(
                "Shopify returned a mutation response, but MongoDB could not "
                "persist it. The outcome will be reconciled without retrying."
            )

        # Never trust only the mutation response. Read the product again.
        saved_product = await shopify_client.get_product_by_id(product_id)
        if saved_product.get("id") != expected_product_gid:
            raise RuntimeError(
                "Shopify read-back did not return the exact proposal product."
            )
        matches, mismatch_reason = _proposal_matches_shopify_product(
            saved_product,
            proposed_updates,
        )

        if not matches and "media" in proposed_updates:
            for _ in range(3):
                await asyncio.sleep(1.0)
                saved_product = await shopify_client.get_product_by_id(product_id)
                matches, mismatch_reason = _proposal_matches_shopify_product(
                    saved_product,
                    proposed_updates,
                )
                if matches:
                    break

        if not matches:
            failure_saved = proposal_collection.update_one(
                {
                    **proposal_filter,
                    "approval_status": "update_started",
                },
                {
                    "$set": {
                        "approval_status": "verification_failed",
                        "lifecycle_status": "verification_failed",
                        "verification_error": mismatch_reason,
                        "observed_product": saved_product,
                        "verified_at": datetime.now(timezone.utc),
                        "verification_result": "mismatch",
                        "mutation_user_errors": mutation_user_errors,
                        "mutation_graphql_errors": mutation_graphql_errors,
                        "field_results": _compare_approved_fields(
                            saved_product,
                            proposed_updates,
                        ),
                    }
                },
            )
            comparisons = _compare_approved_fields(saved_product, proposed_updates)
            if failure_saved.modified_count != 1:
                raise RuntimeError(
                    "Shopify read-back found field mismatches, but MongoDB "
                    "could not persist the verification result."
                )
            return {
                "message": (
                    "Shopify mutation completed, but read-back verification "
                    f"failed: {mismatch_reason}"
                ),
                "approval_status": "verification_failed",
                "lifecycle_status": "verification_failed",
                "verified": False,
                "detail": mismatch_reason,
                "product": saved_product,
                "field_results": comparisons,
                "mutation_result": mutation_product,
                "mutation_response": mutation_response,
                "mutation_user_errors": mutation_user_errors,
                "mutation_graphql_errors": mutation_graphql_errors,
            }

        verified_score = None
        previous_score = None
        try:
            from app.agent.proposals.score_stages import compute_previous_score, compute_verified_score
            verified_score = compute_verified_score(saved_product, proposal)
            previous_score = compute_previous_score(proposal)
        except Exception:
            logging.getLogger("uvicorn.error").exception("Verified SEO score failed")

        saved = proposal_collection.update_one(
            {
                **proposal_filter,
                "approval_status": "update_started",
            },
            {
                "$set": {
                    "approval_status": "approved",
                    "lifecycle_status": "verified",
                    "updated_product": saved_product,
                    "verified_at": datetime.now(timezone.utc),
                    "verification_result": "matched",
                    "verified_score": verified_score,
                    "previous_score": previous_score,
                    "field_results": _compare_approved_fields(
                        saved_product,
                        proposed_updates,
                    ),
                    "approved_at": datetime.now(timezone.utc),
                    "proposal_version": proposal.get("proposal_version", 1),
                    "mutation_result": mutation_product,
                    "mutation_response": mutation_response,
                    "mutation_user_errors": mutation_user_errors,
                    "mutation_graphql_errors": mutation_graphql_errors,
                }
            },
        )

        if saved.modified_count != 1:
            raise RuntimeError(
                "Shopify values were verified, but MongoDB could not save "
                "the approval status. Use the proposal verification endpoint; "
                "do not approve or update it again."
            )

        # Invalidate/refresh cached audit records so that recent updates reflect immediately
        invalidate_audit_cache_for_product(saved_product, resolved_store)

        message = "Approved product fields updated and verified in Shopify."
        if mutation_user_errors or mutation_graphql_errors:
            message += (
                " Shopify also returned mutation errors; they were saved, "
                "and fresh read-back confirms every approved field."
            )
        return {
            "message": message,
            "approval_status": "approved",
            "lifecycle_status": "verified",
            "verified": True,
            "updated_fields": list(proposed_updates.keys()),
            "verified_score": verified_score,
            "previous_score": previous_score,
            "product": saved_product,
            "mutation_response": mutation_response,
            "mutation_user_errors": mutation_user_errors,
            "mutation_graphql_errors": mutation_graphql_errors,
            "field_results": _compare_approved_fields(
                saved_product,
                proposed_updates,
            ),
        }

    except Exception as exc:
        if update_started:
            # An exception after mutation begins has an uncertain outcome.
            # Do not reset to pending. A read-only reconciliation is required.
            proposal_collection.update_one(
                {
                    **proposal_filter,
                    "approval_status": "update_started",
                },
                {
                    "$set": {
                        "approval_status": "verification_required",
                        "lifecycle_status": "verification_required",
                        "verification_error": str(exc),
                        "verification_required_at": datetime.now(timezone.utc),
                        "mutation_error": str(exc),
                        "mutation_errors": getattr(exc, "user_errors", None),
                        "mutation_response": getattr(
                            exc,
                            "mutation_response",
                            None,
                        ),
                    }
                },
            )
            reconciliation = await verify_proposal_update(
                proposal_id,
                shopify_client=shopify_client,
                shop_domain=resolved_store,
                application_id=application_id,
                proposal_collection=proposal_collection,
                settings=settings,
            )
            reconciliation["mutation_error"] = str(exc)
            if reconciliation.get("verified") is True:
                reconciliation["message"] = (
                    "Shopify reported a mutation error, but read-back confirms "
                    "all approved fields are present. The proposal is verified."
                )
            else:
                reconciliation["message"] = (
                    "Shopify mutation outcome was reconciled without retrying. "
                    f"{reconciliation.get('message', str(exc))}"
                )
            return reconciliation
        else:
            # Only failures known to have occurred before the mutation
            # can safely return to pending. Stale proposals remain stale.
            proposal_collection.update_one(
                {
                    **proposal_filter,
                    "approval_status": "approving",
                },
                {
                    "$set": {
                        "approval_status": claimed_from_status,
                        "lifecycle_status": claimed_from_lifecycle,
                    },
                    "$unset": {
                        "approval_started_at": "",
                    },
                },
            )
        raise


def reject_description_proposal(
    proposal_id: str,
    *,
    proposal_collection,
    settings,
    task_id: str | None = None,
    product_id: str | None = None,
    proposal_version: int | None = None,
    approved_fields: dict | None = None,
    application_id: str | None = None,
    shop_domain: str | None = None,
    confirm_identity_change: bool = False,
) -> dict[str, Any]:
    try:
        object_id = ObjectId(proposal_id)
    except (InvalidId, TypeError):
        raise ValueError("Invalid proposal ID.")

    resolved_store = _resolve_proposal_store(shop_domain, None, settings)
    proposal_filter = {
        "_id": object_id,
        "store": resolved_store,
    }
    if application_id:
        proposal_filter["application_id"] = application_id
    proposal = proposal_collection.find_one(proposal_filter)
    if not proposal:
        raise ValueError("Proposal not found.")
    _validate_proposal_action_context(
        proposal,
        proposal_id,
        task_id=task_id,
        product_id=product_id,
        proposal_version=proposal_version,
        approved_fields=approved_fields,
    )
    if (
        proposal.get("approval_status") != "pending"
        or proposal_lifecycle_status(proposal) != "pending"
    ):
        raise ValueError(
            "Pending proposal not found. It may already be processed."
        )
    reject_filter = {
        **proposal_filter,
        "approval_status": "pending",
        "product_id": proposal.get("product_id"),
        "proposed_updates": proposal.get("proposed_updates"),
    }
    if "lifecycle_status" in proposal:
        reject_filter["lifecycle_status"] = "pending"
    if "proposal_version" in proposal:
        reject_filter["proposal_version"] = proposal["proposal_version"]
    result = proposal_collection.update_one(
        reject_filter,
        {
            "$set": {
                "approval_status": "rejected",
                "lifecycle_status": "rejected",
                "rejected_at": datetime.now(timezone.utc),
            }
        },
    )

    if result.modified_count != 1:
        raise ValueError(
            "Pending proposal not found. It may already be processed."
        )

    return {
        "message": "Description proposal rejected.",
        "approval_status": "rejected",
    }
