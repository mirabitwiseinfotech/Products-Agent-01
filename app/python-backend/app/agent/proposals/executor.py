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
        proposal_filter["application_id"] = {"$in": [application_id, None]}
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

        mutation_updates = dict(proposed_updates)
        if isinstance(mutation_updates.get("seo"), dict):
            seo_payload = dict(mutation_updates["seo"])
            if "title" not in seo_payload:
                seo_payload["title"] = current_seo.get("title") or ""
            if "description" not in seo_payload:
                seo_payload["description"] = current_seo.get("description") or ""
            mutation_updates["seo"] = seo_payload

        mutation_result = await shopify_client.update_product_fields(
            product_id=product_id,
            updates=mutation_updates,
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

        now_dt = datetime.now(timezone.utc)
        is_below_threshold = bool(
            isinstance(verified_score, dict)
            and verified_score.get("is_weak")
        )
        final_app_status = "applied_below_threshold" if is_below_threshold else "approved"
        final_life_status = "applied_below_threshold" if is_below_threshold else "verified"
        failing_rubric_items = list((verified_score or {}).get("issues") or []) if is_below_threshold else []
        scored_at = (verified_score or {}).get("scored_at") or now_dt.isoformat()
        weak_seo_flag = bool((verified_score or {}).get("is_weak")) if isinstance(verified_score, dict) else None

        saved = proposal_collection.update_one(
            {
                **proposal_filter,
                "approval_status": "update_started",
            },
            {
                "$set": {
                    "approval_status": final_app_status,
                    "lifecycle_status": final_life_status,
                    "updated_product": saved_product,
                    "verified_at": now_dt,
                    "verification_result": "matched",
                    "verified_score": verified_score,
                    "previous_score": previous_score,
                    "seo_score": (verified_score or {}).get("score"),
                    "seo_scored_at": scored_at,
                    **({"weak_seo": weak_seo_flag} if weak_seo_flag is not None else {}),
                    "failing_rubric_items": failing_rubric_items,
                    "field_results": _compare_approved_fields(
                        saved_product,
                        proposed_updates,
                    ),
                    "approved_at": now_dt,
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

        # Save score, date, and weak flag on the product record if stored in MongoDB
        if isinstance(verified_score, dict) and saved_product.get("id"):
            try:
                from app.db.mongodb import database
                database["products"].update_one(
                    {"id": saved_product["id"], **({"store": resolved_store} if resolved_store else {})},
                    {
                        "$set": {
                            "seo_score": verified_score.get("score"),
                            "seo_scored_at": scored_at,
                            "weak_seo": weak_seo_flag,
                        }
                    },
                )
            except Exception:
                pass

        # Invalidate/refresh cached audit records so that recent updates reflect immediately
        invalidate_audit_cache_for_product(saved_product, resolved_store)
        try:
            from app.dashboard.router import service as dashboard_service
            if resolved_store:
                dashboard_service.invalidate(resolved_store)
        except Exception:
            pass

        message = (
            "Approved product fields updated and verified in Shopify (score still below 80)."
            if is_below_threshold
            else "Approved product fields updated and verified in Shopify."
        )
        if mutation_user_errors or mutation_graphql_errors:
            message += (
                " Shopify also returned mutation errors; they were saved, "
                "and fresh read-back confirms every approved field."
            )
        return {
            "message": message,
            "approval_status": final_app_status,
            "lifecycle_status": final_life_status,
            "verified": True,
            "failing_rubric_items": failing_rubric_items,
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
        proposal_filter["application_id"] = {"$in": [application_id, None]}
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


async def apply_and_verify_proposal(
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
    """Shared apply-and-verify path for both Chat 'Approve All Eligible' and Sidebar 'Approve All & Push'."""
    try:
        object_id = ObjectId(proposal_id)
    except (InvalidId, TypeError):
        raise ValueError("Invalid proposal ID.")

    resolved_store = _resolve_proposal_store(shop_domain, shopify_client, settings)
    proposal_filter: dict[str, Any] = {"_id": object_id, "store": resolved_store}
    if application_id:
        proposal_filter["application_id"] = {"$in": [application_id, None]}
    proposal = proposal_collection.find_one(proposal_filter)
    if not proposal:
        raise ValueError("Proposal not found.")

    proposed_updates = proposal.get("proposed_updates") or {}
    gen_img = proposal.get("generated_image")
    has_img = isinstance(gen_img, dict) and bool(gen_img.get("image_id"))
    cat_prop = proposal.get("category_proposal")
    has_cat = isinstance(cat_prop, dict) and bool(cat_prop.get("proposal_id"))
    alt_props = proposal.get("alt_text_proposals") or []
    has_alt = any(isinstance(a, dict) and bool(a.get("proposal_id")) for a in alt_props)

    if not proposed_updates and (has_img or has_cat or has_alt):
        _validate_proposal_action_context(
            proposal,
            proposal_id,
            task_id=task_id,
            product_id=product_id,
            proposal_version=proposal_version,
            approved_fields=approved_fields,
        )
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
                "image_only": has_img and not (has_cat or has_alt),
                **({"generated_image": gen_img} if has_img else {}),
            }

        from app.agent.proposals.image_apply import apply_generated_image_for_proposal
        from app.agent.unified_extras import apply_extras_for_proposal_id, summarize_extras

        _img_apply = None
        _img_ok = True
        if has_img:
            _img_apply = await apply_generated_image_for_proposal(
                proposal_id,
                shopify_client=shopify_client,
                shop_domain=resolved_store,
                application_id=application_id,
            )
            _img_ok = isinstance(_img_apply, dict) and _img_apply.get("shopify_uploaded") is True

        _extras = None
        _cat_ok = True
        _alt_ok = True
        if has_cat or has_alt:
            try:
                _extras = await apply_extras_for_proposal_id(
                    proposal_id,
                    client=shopify_client,
                    store=resolved_store,
                    application_id=application_id,
                )
                _cat_ok = (not has_cat) or bool(((_extras or {}).get("category") or {}).get("verified") is True)
                _alt_list = (_extras or {}).get("alt_text") or []
                _alt_ok = (not has_alt) or (bool(_alt_list) and all(a.get("verified") is True for a in _alt_list))
            except Exception as exc:
                _extras = (
                    {"category": {"status": "failed", "verified": False, "message": str(exc)}}
                    if has_cat
                    else {"alt_text": [{"status": "failed", "verified": False, "message": str(exc)}]}
                )
                _cat_ok = not has_cat
                _alt_ok = not has_alt

        _all_ok = _img_ok and _cat_ok and _alt_ok
        _warnings: list[str] = []
        if not _img_ok:
            _warnings.append(
                (_img_apply.get("upload_error") if isinstance(_img_apply, dict) else None)
                or "Image upload to Shopify failed."
            )
        if not _cat_ok:
            _warnings.append(((_extras or {}).get("category") or {}).get("message") or "Category update could not be verified on Shopify.")
        if not _alt_ok:
            _alt_errs = [a.get("message") for a in ((_extras or {}).get("alt_text") or []) if not a.get("verified") and a.get("message")]
            _warnings.append(" ".join(_alt_errs) if _alt_errs else "Alt text update could not be verified on Shopify.")

        _set_doc: dict[str, Any] = {}
        if _extras:
            _set_doc["extras_result"] = _extras
        if _all_ok:
            _set_doc.update({
                "approval_status": "approved",
                "lifecycle_status": "verified",
                "status": "verified",
                "verified_at": datetime.now(timezone.utc),
            })
        if _set_doc:
            proposal_collection.update_one({"_id": object_id}, {"$set": _set_doc})

        _parts: list[str] = []
        if has_img:
            _parts.append("Image: verified on Shopify." if _img_ok else f"Image: verification failed ({_warnings[0]}).")
        if _extras:
            _extras_summary = summarize_extras(_extras)
            if _extras_summary:
                _parts.append(_extras_summary)

        return {
            "message": "\n".join(_parts) or "Changes processed.",
            "approval_status": "approved" if _all_ok else "pending",
            "lifecycle_status": "verified" if _all_ok else "pending",
            "verified": _all_ok,
            "image_only": has_img and not (has_cat or has_alt),
            **({"generated_image": _img_apply} if isinstance(_img_apply, dict) else ({ "generated_image": gen_img } if has_img else {})),
            **({"image_result": _img_apply} if isinstance(_img_apply, dict) else {}),
            **({"extras_result": _extras} if _extras else {}),
            **({"extras_warning": " ".join(_warnings)} if _warnings else {}),
            **({"error": " ".join(_warnings)} if _warnings else {}),
        }

    # Text / combined proposal: if it also carries a generated_image and "media" in proposed_updates,
    # apply/re-check via image_apply first so we never duplicate uploads and verifier gets media_id/URL.
    if has_img and isinstance(proposed_updates, dict) and "media" in proposed_updates:
        from app.agent.proposals.image_apply import apply_generated_image_for_proposal
        _img_pre = await apply_generated_image_for_proposal(
            proposal_id,
            shopify_client=shopify_client,
            shop_domain=resolved_store,
            application_id=application_id,
        )
        if isinstance(_img_pre, dict) and _img_pre.get("shopify_uploaded") is True:
            _media_upd = dict(proposed_updates["media"]) if isinstance(proposed_updates["media"], dict) else {}
            if _img_pre.get("shopify_media_id"):
                _media_upd["shopify_media_id"] = _img_pre["shopify_media_id"]
            if _img_pre.get("shopify_image_url"):
                _media_upd["url"] = _img_pre["shopify_image_url"]
            proposed_updates = {**proposed_updates, "media": _media_upd}
            proposal_collection.update_one({"_id": object_id}, {"$set": {"proposed_updates": proposed_updates}})
            if approved_fields is not None and isinstance(approved_fields, dict) and "media" in approved_fields:
                approved_fields = {**approved_fields, "media": _media_upd}

    return await approve_description_proposal(
        proposal_id,
        shopify_client=shopify_client,
        proposal_collection=proposal_collection,
        settings=settings,
        task_id=task_id,
        product_id=product_id,
        proposal_version=proposal_version,
        approved_fields=approved_fields,
        application_id=application_id,
        shop_domain=shop_domain,
        confirm_identity_change=confirm_identity_change,
    )
