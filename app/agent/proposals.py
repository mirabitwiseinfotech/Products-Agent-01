"""Proposal creation, individual approval, rejection, and verification."""

from bson import ObjectId
from bson.errors import InvalidId
from datetime import datetime, timezone

from app.agent.auditor import audit_product


APPROVABLE_PRODUCT_FIELDS = frozenset({
    "title",
    "descriptionHtml",
    "productType",
    "tags",
    "seo",
})


class ProposalPreparationError(Exception):
    """Proposal error carrying the research/evidence already collected."""

    def __init__(self, message, *, research=None, evidence=None, product_title=None):
        super().__init__(message)
        self.research = research if isinstance(research, dict) else {}
        self.evidence = evidence if isinstance(evidence, dict) else {}
        self.product_title = product_title


async def create_description_proposal(
    product_id: str,
    *,
    shopify_client,
    proposal_collection,
    settings,
    build_verified_product_facts,
    research_product,
    validate_research_evidence,
    prepare_description_proposal,
    application_id: str | None = None,
):
    """
    Research the exact Shopify product, validate available evidence,
    then prepare a proposal using only Shopify facts and accepted evidence.
    A research fallback is allowed, but it cannot contribute externally
    verified claims because the evidence validator rejects source-free reports.
    """
    product = await shopify_client.get_product_by_id(product_id)
    product_facts = build_verified_product_facts(product)

    research = {}
    evidence = {}
    try:
        research = await research_product(product_facts)
    except Exception as exc:
        research = {
            "research_status": "failed",
            "error_type": type(exc).__name__,
        }
        evidence = {
            "validation_status": "unavailable",
            "product_identity_match": False,
            "verified_facts": [],
            "uncertain_facts": [],
            "missing_information": [
                "External research was unavailable; use existing Shopify facts or provide more product details."
            ],
            "conflicts": [],
        }
    else:
        if not isinstance(research, dict):
            research = {
                "research_status": "invalid_response",
                "error_type": "InvalidResearchResponse",
            }
        try:
            evidence = await validate_research_evidence(
                product_facts=product_facts,
                research=research,
            )
        except Exception as exc:
            evidence = {
                "validation_status": "unavailable",
                "product_identity_match": False,
                "verified_facts": [],
                "uncertain_facts": [],
                "missing_information": [
                    "Research evidence could not be validated; no external claims will be used."
                ],
                "conflicts": [],
                "validation_error_type": type(exc).__name__,
            }
        if not isinstance(evidence, dict):
            evidence = {
                "validation_status": "unavailable",
                "product_identity_match": False,
                "verified_facts": [],
                "uncertain_facts": [],
                "missing_information": [
                    "Research returned an invalid evidence assessment; no external claims will be used."
                ],
                "conflicts": [],
            }

    try:
        proposal = await prepare_description_proposal(
            product,
            evidence=evidence,
        )

        proposal["research"] = research
        proposal["evidence"] = evidence
        proposal["research_status"] = research.get(
            "research_status",
            "failed" if research.get("error_type") else "completed",
        )
        proposal["evidence_status"] = evidence.get("validation_status")

        saved_proposal = {
            **proposal,
            "store": settings.SHOPIFY_STORE_DOMAIN,
            "application_id": application_id,
            "product_id": product["id"],
            "approval_status": "pending",
            "lifecycle_status": "pending",
            "proposal_version": 1,
        }
        result = proposal_collection.insert_one(saved_proposal)
        proposal["proposal_id"] = str(result.inserted_id)
        return proposal

    except Exception as exc:
        # Do not lose useful research/evidence when a safe proposal cannot be
        # created (for example, when no claims pass evidence validation).
        raise ProposalPreparationError(
            str(exc),
            research=research,
            evidence=evidence,
            product_title=product.get("title"),
        ) from exc


async def create_shopify_facts_proposal(
    product_id: str,
    *,
    shopify_client,
    proposal_collection,
    settings,
    prepare_description_proposal,
    task_id: str | None = None,
    conversation_id: str | None = None,
    application_id: str | None = None,
):
    """Prepare safe metadata-only changes without invoking external research."""
    product = await shopify_client.get_product_by_id(product_id)
    audit = audit_product(product)
    evidence = {
        "validation_status": "shopify_data_only",
        "product_identity_match": True,
        "verified_facts": [],
        "uncertain_facts": [],
        "missing_information": [],
        "conflicts": [],
    }

    try:
        proposal = await prepare_description_proposal(
            product,
            evidence=evidence,
        )
    except ValueError as exc:
        seo = product.get("seo") or {}
        return {
            "product_id": product["id"],
            "product_title": product.get("title"),
            "approval_status": "needs_information",
            "current_values": {
                "title": product.get("title") or "",
                "descriptionHtml": product.get("descriptionHtml") or "",
                "productType": product.get("productType") or "",
                "tags": product.get("tags") or [],
                "seo_title": seo.get("title") or "",
                "seo_description": seo.get("description") or "",
            },
            "proposed_updates": {},
            "missing_information": [str(exc)],
            "explanations": [
                "No external research was performed. No unsupported Shopify facts were generated."
            ],
            "research_status": "not_requested",
            "evidence_status": "shopify_data_only",
            "evidence": evidence,
            "audit": audit,
        }

    proposal["research"] = {"research_status": "not_requested", "sources": []}
    proposal["audit"] = audit
    proposal["research_status"] = "not_requested"
    proposal["evidence_status"] = "shopify_data_only"
    proposal["evidence"] = {**evidence, **proposal.get("evidence", {})}
    proposal["evidence"]["validation_status"] = "shopify_data_only"
    proposal["store"] = settings.SHOPIFY_STORE_DOMAIN
    proposal["application_id"] = application_id
    proposal["product_id"] = product["id"]
    proposal["approval_status"] = "pending"
    proposal["lifecycle_status"] = "pending"
    proposal["proposal_version"] = 1
    proposal["task_id"] = task_id
    proposal["conversation_id"] = conversation_id
    result = proposal_collection.insert_one(proposal)
    proposal["proposal_id"] = str(result.inserted_id)
    return proposal



def _normalize_comparable_value(value):
    if value is None:
        return ""
    return value


def _normalize_shopify_product_id(shopify_client, product_id):
    normalize = getattr(shopify_client, "normalize_product_id", None)
    return normalize(product_id) if callable(normalize) else product_id


def _compare_approved_fields(product: dict, updates: dict):
    """Return a read-back result for every field in the approved payload."""
    seo = product.get("seo")
    seo = seo if isinstance(seo, dict) else {}
    comparisons = {}

    for field, expected in updates.items():
        if field == "seo":
            seo_updates = expected if isinstance(expected, dict) else {}
            for seo_field, expected_value in seo_updates.items():
                key = f"seo.{seo_field}"
                actual_value = seo.get(seo_field)
                matched = (
                    _normalize_comparable_value(actual_value)
                    == _normalize_comparable_value(expected_value)
                )
                comparisons[key] = {
                    "status": "successful" if matched else "failed",
                    "expected": expected_value,
                    "actual": actual_value,
                }
            continue

        actual_value = product.get(field)
        if field == "tags":
            expected_normalized = sorted(
                str(tag).strip().casefold() for tag in (expected or [])
            )
            actual_normalized = sorted(
                str(tag).strip().casefold() for tag in (actual_value or [])
            )
            matched = expected_normalized == actual_normalized
        else:
            matched = (
                _normalize_comparable_value(actual_value)
                == _normalize_comparable_value(expected)
            )
        comparisons[field] = {
            "status": "successful" if matched else "failed",
            "expected": expected,
            "actual": actual_value,
        }

    return comparisons


def _comparison_failure_message(comparisons):
    failed = [
        field for field, result in comparisons.items()
        if result.get("status") == "failed"
    ]
    if not failed:
        return None
    return "Shopify read-back did not match approved field(s): " + ", ".join(failed)



def _proposal_matches_shopify_product(product: dict, updates: dict):
    """
    Compare only fields included in the approved proposal.
    Tags are compared as case-insensitive sets because Shopify may
    return tags in a different order.
    """
    if not isinstance(updates, dict) or not updates:
        return False, "Approved proposal contains no fields."
    comparisons = _compare_approved_fields(product, updates)
    failure = _comparison_failure_message(comparisons)
    return failure is None, failure



async def verify_proposal_update(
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
):
    """
    Reconcile an update whose result may be uncertain.
    This function only reads Shopify; it never retries a mutation.
    """
    try:
        object_id = ObjectId(proposal_id)
    except (InvalidId, TypeError):
        raise ValueError("Invalid proposal ID.")

    proposal_filter = {
        "_id": object_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
        "application_id": application_id,
    }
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

    status = proposal.get("approval_status")
    lifecycle_status = proposal_lifecycle_status(proposal)
    if lifecycle_status == "verified" and status == "approved":
        return {
            "message": "This proposal was already approved and verified.",
            "approval_status": "approved",
            "lifecycle_status": "verified",
            "verified": True,
            "idempotent": True,
            "product": proposal.get("updated_product"),
            "field_results": proposal.get("field_results", {}),
        }

    if not (
        (status == "update_started" and lifecycle_status == "mutation_in_progress")
        or (
            status == "verification_required"
            and lifecycle_status == "verification_required"
        )
    ):
        raise ValueError(
            f"Proposal cannot be reconciled from status "
            f"'{lifecycle_status}'."
        )

    product_id = proposal.get("product_id")
    updates = proposal.get("proposed_updates") or {}
    if not product_id or not updates:
        raise ValueError("Proposal is missing its product ID or approved fields.")
    snapshot = proposal.get("approval_snapshot")
    if snapshot and (
        snapshot.get("proposal_id") != str(proposal_id)
        or snapshot.get("product_id") != product_id
        or snapshot.get("proposal_version")
        != proposal.get("proposal_version", 1)
        or snapshot.get("fields") != updates
    ):
        reason = (
            "The proposal identity, version, product ID, or approved fields "
            "changed after the Shopify mutation began."
        )
        field_results = {
            key: {"status": "unverified", "expected": value}
            for key, value in _flatten_approved_fields(updates).items()
        }
        proposal_collection.update_one(
            {**proposal_filter, "approval_status": status},
            {"$set": {
                "approval_status": "verification_required",
                "lifecycle_status": "verification_required",
                "verification_result": "unverified",
                "verification_error": reason,
                "field_results": field_results,
                "verification_attempted_at": datetime.now(timezone.utc),
            }},
        )
        return {
            "message": reason,
            "approval_status": "verification_required",
            "lifecycle_status": "verification_required",
            "verified": False,
            "field_results": field_results,
        }

    try:
        product = await shopify_client.get_product_by_id(product_id)
    except Exception as exc:
        field_results = {
            key: {"status": "unverified", "expected": value}
            for key, value in _flatten_approved_fields(updates).items()
        }
        proposal_collection.update_one(
            {**proposal_filter, "approval_status": status},
            {"$set": {
                "approval_status": "verification_required",
                "lifecycle_status": "verification_required",
                "verification_result": "unverified",
                "verification_error": str(exc),
                "field_results": field_results,
                "verification_attempted_at": datetime.now(timezone.utc),
            }},
        )
        return {
            "message": f"Shopify read-back failed; no mutation was retried: {exc}",
            "approval_status": "verification_required",
            "lifecycle_status": "verification_required",
            "verified": False,
            "field_results": field_results,
        }

    expected_product_gid = _normalize_shopify_product_id(
        shopify_client,
        product_id,
    )
    if not isinstance(product, dict) or product.get("id") != expected_product_gid:
        reason = "Shopify read-back did not return the exact proposal product."
        field_results = {
            key: {"status": "unverified", "expected": value}
            for key, value in _flatten_approved_fields(updates).items()
        }
        proposal_collection.update_one(
            {**proposal_filter, "approval_status": status},
            {"$set": {
                "approval_status": "verification_required",
                "lifecycle_status": "verification_required",
                "verification_result": "unverified",
                "verification_error": reason,
                "field_results": field_results,
                "verification_attempted_at": datetime.now(timezone.utc),
            }},
        )
        return {
            "message": reason,
            "approval_status": "verification_required",
            "lifecycle_status": "verification_required",
            "verified": False,
            "field_results": field_results,
        }

    comparisons = _compare_approved_fields(product, updates)
    mismatch_reason = _comparison_failure_message(comparisons)
    matches = mismatch_reason is None

    if matches:
        saved = proposal_collection.update_one(
            {
                **proposal_filter,
                "approval_status": status,
            },
            {
                "$set": {
                    "approval_status": "approved",
                    "lifecycle_status": "verified",
                    "updated_product": product,
                    "verified_at": datetime.now(timezone.utc),
                    "verification_result": "matched",
                    "field_results": comparisons,
                }
            },
        )
        if saved.modified_count != 1:
            return {
                "message": (
                    "Shopify values match, but the verified approval state "
                    "could not be persisted. Reconcile again; no mutation "
                    "will be retried."
                ),
                "approval_status": "verification_required",
                "verified": False,
                "field_results": comparisons,
                "product": product,
            }
        return {
            "message": "Shopify values match the approved proposal. Update verified.",
            "approval_status": "approved",
            "lifecycle_status": "verified",
            "verified": True,
            "product": product,
            "field_results": comparisons,
        }

    saved = proposal_collection.update_one(
        {
            **proposal_filter,
            "approval_status": status,
        },
        {
            "$set": {
                "approval_status": "verification_failed",
                "lifecycle_status": "verification_failed",
                "verification_result": "mismatch",
                "verification_error": mismatch_reason,
                "observed_product": product,
                "verified_at": datetime.now(timezone.utc),
                "field_results": comparisons,
            }
        },
    )
    if saved.modified_count != 1:
        return {
            "message": (
                "Shopify values do not match the approved proposal, but the "
                "verification failure could not be persisted. No mutation "
                "was retried."
            ),
            "approval_status": "verification_required",
            "lifecycle_status": "verification_required",
            "verified": False,
            "detail": mismatch_reason,
            "product": product,
            "field_results": comparisons,
        }

    return {
        "message": (
            "Shopify values do not fully match the approved proposal. "
            "No automatic retry was performed. Review the saved mutation "
            "response and field-by-field read-back before taking further action."
        ),
        "approval_status": "verification_failed",
        "lifecycle_status": "verification_failed",
        "verified": False,
        "detail": mismatch_reason,
        "product": product,
        "field_results": comparisons,
    }


def _flatten_approved_fields(updates):
    flattened = {}
    for field, value in updates.items():
        if field == "seo" and isinstance(value, dict):
            flattened.update({
                f"seo.{seo_field}": seo_value
                for seo_field, seo_value in value.items()
            })
        else:
            flattened[field] = value
    return flattened


def proposal_lifecycle_status(proposal):
    lifecycle_status = proposal.get("lifecycle_status")
    if lifecycle_status:
        return lifecycle_status
    status = proposal.get("approval_status", "unknown")
    if status == "approved" and proposal.get("verification_result") == "matched":
        return "verified"
    if status == "update_started":
        return "mutation_in_progress"
    if status == "approving":
        return "approved"
    return status


def _validate_proposal_action_context(
    proposal,
    proposal_id,
    *,
    task_id=None,
    product_id=None,
    proposal_version=None,
    approved_fields=None,
):
    if task_id and proposal.get("task_id") and proposal["task_id"] != task_id:
        raise ValueError("Proposal task does not match this action.")
    if product_id and proposal.get("product_id") != product_id:
        raise ValueError("Proposal product does not match this action.")
    if (
        proposal_version is not None
        and proposal.get("proposal_version", 1) != proposal_version
    ):
        raise ValueError("Proposal version changed; refresh before acting.")
    if approved_fields is not None and (
        proposal.get("proposed_updates") or {}
    ) != approved_fields:
        raise ValueError("Approved fields changed; refresh before acting.")
    if str(proposal.get("_id")) != str(proposal_id):
        raise ValueError("Proposal ID does not match this action.")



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
):
    try:
        object_id = ObjectId(proposal_id)
    except (InvalidId, TypeError):
        raise ValueError("Invalid proposal ID.")

    proposal_filter = {
        "_id": object_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
        "application_id": application_id,
    }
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
    claimed_from_status = proposal_status
    claimed_from_lifecycle = lifecycle_status
    if proposal_status == "pending" and lifecycle_status != "pending":
        raise ValueError(
            "Proposal lifecycle state conflicts with its pending status. "
            "Refresh the saved proposal before acting."
        )

    proposed_updates = proposal.get("proposed_updates") or {}
    product_id = proposal.get("product_id")
    approved_values = _flatten_approved_fields(proposed_updates)

    if proposal_status == "pending":
        claim_filter = {
            **proposal_filter,
            "approval_status": "pending",
            "product_id": product_id,
            "proposed_updates": proposed_updates,
        }
        if "lifecycle_status" in proposal:
            claim_filter["lifecycle_status"] = "pending"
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
                    if current_values[original_key] != original_values.get(original_key, ""):
                        stale_fields.append(original_key)
            elif field in current_values:
                original = original_values.get(field)
                current = current_values[field]
                if field == "tags":
                    original = sorted(str(x).casefold() for x in (original or []))
                    current = sorted(str(x).casefold() for x in (current or []))
                if current != original:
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
):
    try:
        object_id = ObjectId(proposal_id)
    except (InvalidId, TypeError):
        raise ValueError("Invalid proposal ID.")

    proposal_filter = {
        "_id": object_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
        "application_id": application_id,
    }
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


