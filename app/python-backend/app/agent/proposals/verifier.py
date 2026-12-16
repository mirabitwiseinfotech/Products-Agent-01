"""
Proposal verifier module.

Responsibilities:
- Proposal validation, comparison, and pre-mutation verification.
- Read-back comparison of Shopify live fields against approved updates.
- Tag case-insensitive set comparisons.
- Read-only proposal update reconciliation (verify_proposal_update).
- Lifecycle status evaluation and action context validation.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId

from app.schemas.shopify_connection import normalize_shop_domain


def _normalize_comparable_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, str):
        import html as _html
        import re as _re
        text = _html.unescape(value)
        text = _re.sub(r"</?(?:p|li|ul|ol|br|div|h[1-6]|tr|td)\b[^>]*>", " ", text, flags=_re.I)
        text = _re.sub(r"<[^>]*>", "", text)
        return _re.sub(r"\s+", " ", text).strip()
    return value


def invalidate_audit_cache_for_product(saved_product: dict, resolved_store: str) -> None:
    """Refresh/invalidate cached catalog audit records after a verified Shopify product update."""
    import threading as _th
    if _th.current_thread().name != "audit-cache-refresh":
        # best-effort cache refresh runs in the background so approvals never wait on MongoDB
        _th.Thread(target=invalidate_audit_cache_for_product, args=(saved_product, resolved_store), name="audit-cache-refresh", daemon=True).start()
        return
    try:
        from app.agent.audit_summary import summarize_catalog_results
        from app.agent.auditor import audit_product
        from app.db.mongodb import audit_collection

        prod_id = saved_product.get("id")
        if not prod_id or audit_collection is None:
            return

        fresh_audit = audit_product(saved_product)
        # Refresh only the newest audit snapshot (each is ~200 KB; touching all of them overloads MongoDB).
        _latest = audit_collection.find_one({"store": resolved_store}, {"_id": 1}, sort=[("created_at", -1)])
        if _latest is not None:
            _now = datetime.now(timezone.utc)
            audit_collection.update_one(
                {"_id": _latest["_id"], "results.product_id": prod_id},
                {"$set": {"results.$[elem]": fresh_audit, "updated_at": _now}},
                array_filters=[{"elem.product_id": prod_id}],
            )
            _doc = audit_collection.find_one({"_id": _latest["_id"]})
            if _doc and (_doc.get("results") or []):
                audit_collection.update_one(
                    {"_id": _doc["_id"]},
                    {"$set": {**summarize_catalog_results(_doc["results"]), "stale": False, "updated_at": _now}},
                )
        return
        now = datetime.now(timezone.utc)
        audit_collection.update_many(
            {"store": resolved_store, "results.product_id": prod_id},
            {
                "$set": {
                    "results.$[elem]": fresh_audit,
                    "stale": True,
                    "invalidated_at": now,
                    "updated_at": now,
                }
            },
            array_filters=[{"elem.product_id": prod_id}],
        )
        if hasattr(audit_collection, "find"):
            for doc in list(audit_collection.find({"store": resolved_store, "results.product_id": prod_id})):
                results_list = doc.get("results") or []
                if results_list:
                    summary = summarize_catalog_results(results_list)
                    audit_collection.update_one(
                        {"_id": doc["_id"]},
                        {
                            "$set": {
                                **summary,
                                "stale": False,
                                "updated_at": now,
                            }
                        },
                    )
        audit_collection.update_many(
            {"store": resolved_store, "products.id": prod_id},
            {
                "$set": {
                    "products.$[elem]": fresh_audit,
                    "stale": True,
                    "updated_at": now,
                }
            },
            array_filters=[{"elem.id": prod_id}],
        )
    except Exception:
        pass


def _normalize_shopify_product_id(shopify_client: Any, product_id: str) -> str:
    normalize = getattr(shopify_client, "normalize_product_id", None)
    return normalize(product_id) if callable(normalize) else product_id


def _compare_approved_fields(product: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """Return a read-back result for every field in the approved payload."""
    seo = product.get("seo")
    seo = seo if isinstance(seo, dict) else {}
    comparisons: dict[str, Any] = {}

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

        if field == "media":
            media_item = expected if isinstance(expected, dict) else (expected[0] if isinstance(expected, list) and expected else {})
            exp_media_id = str(media_item.get("media_id") or media_item.get("shopify_media_id") or media_item.get("id") or "").strip()
            exp_alt = str(media_item.get("altText") or media_item.get("alt") or "").strip().casefold()
            exp_url = str(media_item.get("url") or media_item.get("originalSource") or "").strip()

            existing_imgs = []
            featured = product.get("featuredImage")
            if featured and isinstance(featured, dict):
                existing_imgs.append(featured)
            imgs_nodes = (product.get("images") or {}).get("nodes", [])
            if isinstance(imgs_nodes, list):
                existing_imgs.extend(imgs_nodes)
            media_nodes = (product.get("media") or {}).get("nodes", [])
            if isinstance(media_nodes, list):
                for m in media_nodes:
                    if isinstance(m, dict) and m.get("image"):
                        existing_imgs.append(m["image"])

            matched = False
            media_status = None
            is_processing = False
            failed_error = None

            if isinstance(media_nodes, list):
                for m in media_nodes:
                    if not isinstance(m, dict):
                        continue
                    m_id = str(m.get("id") or "").strip()
                    m_status = str(m.get("status") or "").upper()
                    m_img = m.get("image") or {}
                    m_alt = str(m.get("alt") or m_img.get("altText") or "").strip().casefold()
                    m_url = str(m_img.get("url") or "").strip()

                    is_candidate = (
                        (exp_media_id and m_id == exp_media_id)
                        or (exp_alt and m_alt == exp_alt)
                        or (exp_url and m_url and (exp_url in m_url or m_url in exp_url))
                        or (len(media_nodes) == 1)
                    )
                    if is_candidate:
                        if m_status == "READY" or (not m_status and bool(m_url)):
                            matched = True
                            media_status = "READY"
                            break
                        elif m_status in ("UPLOADED", "PROCESSING"):
                            is_processing = True
                            media_status = m_status
                        elif m_status == "FAILED":
                            media_status = "FAILED"
                            failed_error = m.get("error") or "Shopify media processing failed."
                            break

            if not matched and not is_processing and not failed_error:
                for img in existing_imgs:
                    if not isinstance(img, dict):
                        continue
                    act_alt = str(img.get("altText") or img.get("alt") or "").strip().casefold()
                    act_url = str(img.get("url") or "").strip()
                    if (exp_alt and act_alt == exp_alt) or (exp_url and act_url and (exp_url in act_url or act_url in exp_url)):
                        matched = True
                        media_status = "READY"
                        break

            if matched:
                status_str = "successful"
            elif is_processing:
                status_str = "processing"
            else:
                status_str = "failed"

            comparisons["media"] = {
                "status": status_str,
                "media_status": media_status,
                "expected": expected,
                "actual": existing_imgs[0] if existing_imgs else (media_nodes[0] if media_nodes else None),
            }
            if failed_error:
                comparisons["media"]["error"] = failed_error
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


def _comparison_failure_message(comparisons: dict[str, Any]) -> str | None:
    failed = []
    for field, result in comparisons.items():
        st = result.get("status")
        if st == "failed":
            if field == "media" and result.get("error"):
                failed.append(f"media ({result['error']})")
            else:
                failed.append(field)
        elif st == "processing":
            failed.append("media (still processing in Shopify)")
    if not failed:
        return None
    return "Shopify read-back did not match approved field(s): " + ", ".join(failed)


def _proposal_matches_shopify_product(
    product: dict[str, Any],
    updates: dict[str, Any],
) -> tuple[bool, str | None]:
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


def _resolve_proposal_store(shop_domain: Any, shopify_client: Any, settings: Any) -> str:
    if shop_domain and isinstance(shop_domain, str):
        try:
            return normalize_shop_domain(shop_domain)
        except ValueError:
            return str(shop_domain).strip().lower()
    shop = getattr(shopify_client, "shop_domain", None)
    if shop and isinstance(shop, str):
        try:
            return normalize_shop_domain(shop)
        except ValueError:
            return str(shop).strip().lower()
    return settings.SHOPIFY_STORE_DOMAIN


def _flatten_approved_fields(updates: dict[str, Any]) -> dict[str, Any]:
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


def proposal_lifecycle_status(proposal: dict[str, Any]) -> str:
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


def _is_task_associated_with_proposal(proposal: dict[str, Any], task_id: str | None) -> bool:
    if not task_id:
        return True
    task_id_str = str(task_id).strip()
    if not task_id_str or task_id_str in {"None", "null", "undefined", "all"}:
        return True
    prop_task_id = str(proposal.get("task_id") or "").strip()
    if prop_task_id and prop_task_id == task_id_str:
        return True
    prop_job_id = str(proposal.get("job_id") or "").strip()
    if prop_job_id and prop_job_id == task_id_str:
        return True

    # MongoDB task and bulk job verification
    try:
        from app.db.mongodb import database
        prop_id_str = str(proposal.get("_id") or proposal.get("proposal_id") or "").strip()

        # 1. Check agent_tasks collection
        task_query: dict[str, Any] = {"task_id": task_id_str}
        try:
            task_query = {"$or": [{"task_id": task_id_str}, {"_id": ObjectId(task_id_str)}, {"_id": task_id_str}]}
        except Exception:
            pass
        task_doc = database["agent_tasks"].find_one(task_query)
        if task_doc:
            task_store = task_doc.get("store") or task_doc.get("shop_domain")
            prop_store = proposal.get("store") or proposal.get("shop_domain")
            if task_store and prop_store and task_store != prop_store:
                return False

            res = task_doc.get("result") or {}
            if (
                res.get("current_proposal_id") == prop_id_str
                or res.get("proposal_id") == prop_id_str
                or prop_id_str in [str(p) for p in res.get("proposal_ids", [])]
                or any(isinstance(p, dict) and str(p.get("proposal_id") or p.get("_id")) == prop_id_str for p in res.get("proposals", []))
            ):
                return True
            if res.get("job_id") and (res.get("job_id") == prop_job_id or res.get("job_id") == prop_task_id):
                return True
            if res.get("superseded_by_task_id") == prop_task_id or task_doc.get("superseded_by") == prop_task_id:
                return True

        # 2. Check bulk_jobs collection
        job_query: dict[str, Any] = {"task_id": task_id_str}
        try:
            job_query = {"$or": [{"task_id": task_id_str}, {"_id": ObjectId(task_id_str)}, {"_id": task_id_str}, {"job_id": task_id_str}]}
        except Exception:
            pass
        job_doc = database["bulk_jobs"].find_one(job_query)
        if job_doc:
            job_store = job_doc.get("store") or job_doc.get("shop_domain")
            prop_store = proposal.get("store") or proposal.get("shop_domain")
            if job_store and prop_store and job_store != prop_store:
                return False
            if prop_id_str in [str(p) for p in job_doc.get("proposal_ids", [])]:
                return True
            if any(isinstance(p, dict) and str(p.get("proposal_id") or p.get("_id")) == prop_id_str for p in job_doc.get("proposals", [])):
                return True
    except Exception:
        pass

    return False


def _validate_proposal_action_context(
    proposal: dict[str, Any],
    proposal_id: str | ObjectId,
    *,
    task_id: str | None = None,
    product_id: str | None = None,
    proposal_version: int | None = None,
    approved_fields: dict[str, Any] | None = None,
) -> None:
    if task_id and not _is_task_associated_with_proposal(proposal, task_id):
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
    shop_domain: str | None = None,
) -> dict[str, Any]:
    """
    Reconcile an update whose result may be uncertain.
    This function only reads Shopify; it never retries a mutation.
    """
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

    reconcile_updates = dict(updates)
    comparisons = _compare_approved_fields(product, reconcile_updates)
    mismatch_reason = _comparison_failure_message(comparisons)
    matches = mismatch_reason is None
    verified_score = None
    previous_score = None
    if matches:
        try:
            from app.agent.proposals.score_stages import compute_previous_score, compute_verified_score
            verified_score = compute_verified_score(product, proposal)
            previous_score = compute_previous_score(proposal)
        except Exception:
            verified_score = None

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
                    "verified_score": verified_score,
                    "previous_score": previous_score,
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
        invalidate_audit_cache_for_product(product, resolved_store)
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
