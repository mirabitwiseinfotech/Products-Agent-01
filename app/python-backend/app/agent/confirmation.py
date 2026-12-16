from app.agent.recommender import prepare_description_proposal
from app.core.config import settings
from app.db.mongodb import proposal_collection
from app.agent.task_manager import (
    get_task,
    transition_task,
    save_message,
)
from app.agent.service import (
    create_description_proposal,
    approve_description_proposal,
    reject_description_proposal_bound,
)
from app.agent.workflows.candidates import get_candidates as _get_candidates
from app.agent.workflows.next_product import (
    process_next_product as _process_next_product,
)
from app.shopify.client_factory import get_shopify_client_for_store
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
    shop_domain: str | None = None,
    shopify_client=None,
    proposal_id: str | None = None,
    proposal_ids: list[str] | None = None,
    proposal_version: int | None = None,
    confirm_identity_change: bool = False,
):
    """
    Start or decline the research stage for a catalog improvement task.

    Merchant permission here authorizes research and proposal preparation
    only. It never authorizes a Shopify product update.
    Strictly verifies store ownership to prevent cross-store task confirmation.
    """

    from bson import ObjectId
    from app.db.mongodb import database
    prop_coll = database["description_proposals"]
    task_coll = database["agent_tasks"]

    # Normalize empty or string-null task_id and proposal_id
    if isinstance(task_id, str) and task_id.strip() in {"", "null", "undefined"}:
        task_id = None
    if isinstance(proposal_id, str) and proposal_id.strip() in {"", "null", "undefined"}:
        proposal_id = None

    clean_proposal_ids = [str(pid).strip() for pid in (proposal_ids or []) if str(pid).strip()]
    if clean_proposal_ids and not proposal_id:
        proposal_id = "all"

    prop_doc = None
    if proposal_id and proposal_id != "all" and ObjectId.is_valid(proposal_id):
        prop_doc = prop_coll.find_one({"_id": ObjectId(proposal_id)})
        if not prop_doc:
            raise ValueError("Proposal not found.")
        # Validate store and application isolation
        active_store = shop_domain or (getattr(shopify_client, "shop_domain", None) if shopify_client else None)
        if active_store and prop_doc.get("store"):
            from app.schemas.shopify_connection import normalize_shop_domain
            try:
                if normalize_shop_domain(active_store) != normalize_shop_domain(prop_doc["store"]):
                    raise ValueError("Proposal does not belong to the active store.")
            except ValueError as ve:
                if str(ve) == "Proposal does not belong to the active store.":
                    raise
        if application_id and prop_doc.get("application_id"):
            if str(prop_doc["application_id"]) != str(application_id):
                raise ValueError("Proposal does not belong to the active application.")

    task = None
    if task_id and task_id != "all":
        task = get_task(
            task_id,
            application_id=application_id,
            shop_domain=shop_domain,
        )

    # Attempt 1: Resolve task from proposal doc
    if not task and prop_doc and prop_doc.get("task_id"):
        task = get_task(str(prop_doc["task_id"]), application_id=application_id, shop_domain=shop_domain)
        if task:
            task_id = str(task.get("_id") or prop_doc["task_id"])

    # Attempt 2: Check if task_id itself is a proposal_id
    if not task and not prop_doc and task_id and task_id != "all" and ObjectId.is_valid(task_id):
        maybe_prop = prop_coll.find_one({"_id": ObjectId(task_id)})
        if maybe_prop:
            prop_doc = maybe_prop
            if not proposal_id or proposal_id == "all":
                proposal_id = task_id
            if prop_doc.get("task_id"):
                resolved_task_id = str(prop_doc["task_id"])
                task = get_task(resolved_task_id, application_id=application_id, shop_domain=shop_domain)
                if task:
                    task_id = resolved_task_id

    # Attempt 3: Check if task contains proposal_id in proposals list
    if not task and proposal_id and proposal_id != "all":
        task_match = task_coll.find_one({
            "$or": [
                {"result.proposals.proposal_id": proposal_id},
                {"result.current_proposal_id": proposal_id},
                {"result.proposal_ids": proposal_id},
            ]
        })
        if task_match:
            task_id = str(task_match["_id"])
            task = get_task(task_id, application_id=application_id, shop_domain=shop_domain) or task_match

    # Direct proposal approval when task is absent but proposal is safely resolved
    if not task and prop_doc:
        target_proposal_id = str(prop_doc["_id"])
        conversation_id = prop_doc.get("conversation_id")
        task_store = prop_doc.get("store") or shop_domain

        client = shopify_client
        if client is None and application_id and task_store:
            try:
                client = get_shopify_client_for_store(application_id, task_store)
            except Exception:
                client = None

        if not approved:
            try:
                reject_description_proposal_bound(
                    target_proposal_id,
                    shop_domain=task_store,
                    application_id=application_id,
                )
            except Exception:
                pass
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "declined",
                "result": {
                    "message": "Proposal was declined. No Shopify changes were made.",
                    "proposal_id": target_proposal_id,
                    "proposal_status": "declined",
                    "shopify_updated": False,
                    "approval_required": False,
                },
            }
        else:
            _prop_updates = prop_doc.get("proposed_updates") or {}
            _gen_img = prop_doc.get("generated_image")
            _has_pending_img = isinstance(_gen_img, dict) and bool(_gen_img.get("image_id")) and _gen_img.get("shopify_uploaded") is False
            _has_pending_cat = isinstance(prop_doc.get("category_proposal"), dict) and bool(prop_doc["category_proposal"].get("proposal_id"))
            _has_pending_alt = any(isinstance(a, dict) and bool(a.get("proposal_id")) for a in (prop_doc.get("alt_text_proposals") or []))

            if not _prop_updates and (_has_pending_img or _has_pending_cat or _has_pending_alt):
                _img_apply = None
                _img_ok = True
                if _has_pending_img:
                    from app.agent.proposals.image_apply import apply_generated_image_for_proposal
                    _img_apply = await apply_generated_image_for_proposal(
                        target_proposal_id, shopify_client=client, shop_domain=task_store
                    )
                    _img_ok = isinstance(_img_apply, dict) and _img_apply.get("shopify_uploaded") is True

                _extras = None
                _extras_text = ""
                _cat_ok = True
                _alt_ok = True
                if _has_pending_cat or _has_pending_alt:
                    from app.agent.unified_extras import apply_extras_for_proposal_id, summarize_extras
                    _extras = await apply_extras_for_proposal_id(
                        target_proposal_id, client=client, store=task_store, application_id=application_id
                    )
                    if _extras:
                        _extras_text = summarize_extras(_extras)
                    _cat_ok = (not _has_pending_cat) or bool(((_extras or {}).get("category") or {}).get("verified") is True)
                    _alt_list = (_extras or {}).get("alt_text") or []
                    _alt_ok = (not _has_pending_alt) or (bool(_alt_list) and all(a.get("verified") is True for a in _alt_list))

                _all_ok = _img_ok and _cat_ok and _alt_ok
                _err_parts = []
                if not _img_ok:
                    _err_parts.append((_img_apply.get("upload_error") if isinstance(_img_apply, dict) else None) or "Image upload to Shopify failed.")
                if not _cat_ok:
                    _err_parts.append(((_extras or {}).get("category") or {}).get("message") or "Category update could not be verified on Shopify.")
                if not _alt_ok:
                    _alt_errs = [a.get("message") for a in ((_extras or {}).get("alt_text") or []) if not a.get("verified") and a.get("message")]
                    _err_parts.append(" ".join(_alt_errs) if _alt_errs else "Alt text update could not be verified on Shopify.")

                _set_doc = {}
                if _extras:
                    _set_doc["extras_result"] = _extras
                if _all_ok:
                    _set_doc.update({"approval_status": "approved", "lifecycle_status": "verified", "status": "verified"})
                if _set_doc:
                    prop_coll.update_one({"_id": prop_doc["_id"]}, {"$set": _set_doc})

                product_title = prop_doc.get("product_title") or "Product"
                _msg_lines = []
                if _has_pending_img:
                    _msg_lines.append(
                        f"Generated image for {product_title} has been uploaded and verified on Shopify."
                        if _img_ok
                        else f"Image upload for {product_title} failed: {_err_parts[0]}"
                    )
                if _extras_text:
                    _msg_lines.append(_extras_text)
                return {
                    "task_id": None,
                    "conversation_id": conversation_id,
                    "status": "completed" if _all_ok else "awaiting_proposal_approval",
                    "result": {
                        "message": "\n\n".join(_msg_lines) or "Changes processed.",
                        "proposal_id": target_proposal_id,
                        "proposal_status": "approved" if _all_ok else "pending",
                        "verified": _all_ok,
                        "shopify_updated": _all_ok,
                        "approval_required": not _all_ok,
                        **({"image_result": _img_apply} if isinstance(_img_apply, dict) else {}),
                        **({"extras_result": _extras} if _extras else {}),
                        **({"extras_warning": " ".join(_err_parts)} if _err_parts else {}),
                    },
                }

            approval_result = await approve_description_proposal(
                target_proposal_id,
                shopify_client=client,
                shop_domain=task_store,
                application_id=application_id,
                confirm_identity_change=confirm_identity_change,
            )
            try:
                from app.agent.proposals.image_apply import apply_generated_image_for_proposal
                _img_apply = await apply_generated_image_for_proposal(
                    target_proposal_id, shopify_client=client, shop_domain=task_store
                )
                if isinstance(_img_apply, dict) and isinstance(approval_result, dict):
                    approval_result = {**approval_result, "image_result": _img_apply}
            except Exception:
                pass
            try:
                from app.agent.proposals.companions import apply_companions
                _comp = await apply_companions(target_proposal_id, client=client, store=task_store, application_id=application_id)
                if _comp and isinstance(approval_result, dict):
                    approval_result = {**approval_result, **_comp}
            except Exception:
                pass

            # Unified Fix All: same approval also applies the linked category and alt text
            _extras_text = ""
            try:
                from app.agent.unified_extras import apply_extras_for_proposal_id, summarize_extras
                _extras = await apply_extras_for_proposal_id(
                    target_proposal_id, client=client, store=task_store, application_id=application_id
                )
                if _extras and isinstance(approval_result, dict):
                    approval_result = {**approval_result, "extras_result": _extras}
                    _extras_text = summarize_extras(_extras)
            except Exception:
                pass

            product_title = approval_result.get("product_title") or prop_doc.get("product_title") or "Product"
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "completed",
                "result": {
                    "message": (
                        f"Proposal for {product_title} has been approved and applied to Shopify. "
                        "The changes were verified on live Shopify."
                        + (f"\n\n{_extras_text}" if _extras_text else "")
                    ),
                    "proposal_id": target_proposal_id,
                    "proposal_status": "approved",
                    "approval_result": approval_result,
                    "shopify_updated": True,
                    "approval_required": False,
                },
            }

    if not task and proposal_id == "all" and clean_proposal_ids:
        from app.services.bulk_job_service import BulkJobService
        resolved_store = shop_domain or settings.SHOPIFY_STORE_DOMAIN
        client = shopify_client
        if client is None and application_id and resolved_store:
            try:
                client = get_shopify_client_for_store(application_id, resolved_store)
            except Exception:
                client = None
        if approved:
            bulk_res = await BulkJobService.bulk_approve_eligible(
                task_id=task_id,
                proposal_ids=clean_proposal_ids,
                shopify_client=client,
                shop_domain=resolved_store,
                application_id=application_id,
            )
            approved_count = bulk_res.get("approved_count", 0)
            failed_count = bulk_res.get("failed_count", 0)
            return {
                "task_id": task_id,
                "conversation_id": None,
                "status": "completed" if approved_count > 0 and failed_count == 0 else "awaiting_proposal_approval",
                "result": {
                    "message": (
                        f"Bulk approval completed: {approved_count} verified on Shopify"
                        + (f", {failed_count} failed or remain pending." if failed_count else ".")
                    ),
                    "bulk_approval_result": bulk_res,
                    "shopify_updated": approved_count > 0,
                    "approval_required": failed_count > 0,
                },
            }
        bulk_rej = BulkJobService.bulk_reject_all(
            task_id=task_id,
            proposal_ids=clean_proposal_ids,
            shop_domain=resolved_store,
            application_id=application_id,
        )
        return {
            "task_id": task_id,
            "conversation_id": None,
            "status": "completed",
            "result": {
                "message": f"Declined all {bulk_rej.get('rejected_count', 0)} proposals. No Shopify changes were made.",
                "bulk_rejection_result": bulk_rej,
                "shopify_updated": False,
                "approval_required": False,
            },
        }

    if not task:
        raise ValueError("Agent task not found.")

    task_plan = task.get("plan") or {}
    task_type = task_plan.get("task_type") or "improve_catalog"
    if task_type not in {"improve_catalog", "product_request", "catalog_improvement", "inspect_product", "new_proposal", "actual_image_generation", "image_generation"}:
        raise ValueError(
            f"This task (type: '{task_type}') does not support confirmation."
        )

    permission_status = task.get("status")
    # If a specific proposal (or explicit proposal_ids for bulk approval) is targeted, allow action even if task was superseded/completed
    is_specific_proposal_action = bool(proposal_id and proposal_id != "all") or bool(
        approved and proposal_id == "all" and clean_proposal_ids
    )
    if not is_specific_proposal_action and permission_status not in {
        "awaiting_confirmation",
        "awaiting_research_permission",
        "awaiting_proposal_approval",
        "awaiting_approval",
    }:
        raise ValueError(
            f"This task is not waiting for merchant confirmation (status: '{permission_status}'). "
            "It may already have been processed."
        )

    conversation_id = task.get("conversation_id")
    task_store = task.get("store") or shop_domain

    # Resolve store-specific Shopify client
    client = shopify_client
    if client is None and application_id and task_store:
        try:
            client = get_shopify_client_for_store(application_id, task_store)
        except Exception:
            client = None

    # Handle inline proposal approval / rejection when task is awaiting proposal approval or specific proposal targeted
    if is_specific_proposal_action or permission_status in {"awaiting_proposal_approval", "awaiting_approval"}:
        task_res = task.get("result") or {}
        target_proposal_id = proposal_id or task_res.get("current_proposal_id")
        if not target_proposal_id:
            proposals = task_res.get("proposals") or []
            if proposals and isinstance(proposals[0], dict):
                target_proposal_id = proposals[0].get("proposal_id")

        # ----------------------------------------------------
        # Handle "all" bulk approval or bulk rejection
        # ----------------------------------------------------
        if target_proposal_id == "all" or proposal_id == "all":
            from app.services.bulk_job_service import BulkJobService
            if approved:
                bulk_res = await BulkJobService.bulk_approve_eligible(
                    task_id=task_id,
                    proposal_ids=clean_proposal_ids or None,
                    shopify_client=client,
                    shop_domain=task_store,
                    application_id=application_id,
                )
                approved_count = bulk_res.get("approved_count", 0)
                failed_count = bulk_res.get("failed_count", 0)
                applied_count = bulk_res.get("applied_count", approved_count)
                already_applied = bulk_res.get("already_applied_count", 0)
                total_reviewed = bulk_res.get("total_reviewed", approved_count + failed_count)
                total_eligible = bulk_res.get("total_eligible", approved_count + failed_count)
                verified_count = bulk_res.get("verified_count", approved_count)
                skipped_count = bulk_res.get("skipped_count", 0)
                remaining_pending = int(bulk_res.get("remaining_pending") or 0)

                approved_items = {
                    str(a.get("proposal_id")): a
                    for a in (bulk_res.get("approved_proposals") or bulk_res.get("approved") or [])
                    if a.get("status") == "approved"
                }
                approved_ids = set(approved_items.keys())
                failed_items = {str(f.get("proposal_id")): f for f in (bulk_res.get("failed_proposals") or bulk_res.get("failed") or [])}
                image_results = bulk_res.get("image_results") or []
                image_by_id = {str(r.get("proposal_id")): r for r in image_results if r.get("proposal_id")}

                updated_proposals = []
                for prop in task_res.get("proposals", []):
                    if isinstance(prop, dict):
                        p_id = str(prop.get("proposal_id") or prop.get("_id") or "")
                        img_res = image_by_id.get(p_id)
                        if p_id in approved_ids:
                            a_item = approved_items.get(p_id) or {}
                            next_prop = {
                                **prop,
                                "approval_status": "approved",
                                "lifecycle_status": "verified",
                                "status": "verified",
                                "verified": True,
                                "partial_failure": False,
                                "failed_fields": [],
                                **({"field_statuses": a_item["field_statuses"]} if a_item.get("field_statuses") else {}),
                                **({"updated_product": a_item["updated_product"]} if a_item.get("updated_product") else {}),
                                **({"field_results": a_item["field_results"]} if a_item.get("field_results") else {}),
                                **({"verified_score": a_item["verified_score"]} if a_item.get("verified_score") else {}),
                                **({"previous_score": a_item["previous_score"]} if a_item.get("previous_score") else {}),
                                **({"extras_result": a_item["extras_result"]} if a_item.get("extras_result") else {}),
                            }
                            if img_res and isinstance(img_res.get("generated_image"), dict):
                                next_prop["generated_image"] = img_res["generated_image"]
                                if img_res.get("shopify_uploaded") is True:
                                    next_prop.pop("generated_image_error", None)
                                elif img_res.get("error"):
                                    next_prop["generated_image_error"] = img_res["error"]
                            updated_proposals.append(next_prop)
                        elif p_id in failed_items:
                            f_item = failed_items[p_id]
                            if f_item.get("image_only") or f_item.get("approval_status") == "pending":
                                updated_proposals.append({
                                    **prop,
                                    "approval_status": "pending",
                                    "lifecycle_status": "pending",
                                    "status": "pending",
                                    "verified": False,
                                    **({"generated_image": f_item.get("generated_image") or prop.get("generated_image")} if (f_item.get("generated_image") or prop.get("generated_image")) else {}),
                                    **({"generated_image_error": f_item.get("error", "Image upload to Shopify failed.")} if f_item.get("image_only") else {"error": f_item.get("error", "Shopify update failed.")}),
                                    **({"extras_result": f_item["extras_result"]} if f_item.get("extras_result") else {}),
                                })
                            else:
                                fail_st = f_item.get("approval_status") or "failed"
                                updated_proposals.append({
                                    **prop,
                                    "approval_status": fail_st,
                                    "lifecycle_status": fail_st,
                                    "status": fail_st,
                                    "verified": False,
                                    "partial_failure": bool(f_item.get("partial_failure")),
                                    **({"failed_fields": f_item["failed_fields"]} if f_item.get("failed_fields") else {}),
                                    **({"field_statuses": f_item["field_statuses"]} if f_item.get("field_statuses") else {}),
                                    **({"generated_image": f_item["generated_image"]} if f_item.get("generated_image") else {}),
                                    **({"extras_result": f_item["extras_result"]} if f_item.get("extras_result") else {}),
                                    **({"updated_product": f_item["updated_product"]} if f_item.get("updated_product") else {}),
                                    **({"field_results": f_item["field_results"]} if f_item.get("field_results") else {}),
                                    "error": f_item.get("error", "Shopify update failed"),
                                })
                        else:
                            updated_proposals.append(prop)

                # Apply companion category/alt-text for proposals that were just approved and verified
                _img_client = client
                if _img_client is None and application_id and task_store:
                    try:
                        _img_client = get_shopify_client_for_store(application_id, task_store)
                    except Exception:
                        _img_client = None
                try:
                    from app.agent.proposals.companions import apply_companions
                    for _i, _p in enumerate(updated_proposals):
                        if not isinstance(_p, dict) or str(_p.get("status")) != "verified":
                            continue
                        _pid = str(_p.get("proposal_id") or _p.get("_id") or "")
                        if not _pid:
                            continue
                        try:
                            _comp = await apply_companions(_pid, client=_img_client, store=task_store, application_id=application_id)
                            if _comp:
                                updated_proposals[_i] = {**updated_proposals[_i], **_comp}
                        except Exception:
                            pass
                except Exception:
                    pass

                # Check if there are remaining products in the ongoing batch job
                remaining_products = task_res.get("remaining_products", 0)

                # Check if this bulk approval was strictly for descriptions
                approved_proposals_list = bulk_res.get("approved_proposals") or bulk_res.get("approved") or []
                successful_titles = [
                    a.get("product_title") or "Product"
                    for a in approved_proposals_list
                    if a.get("status") == "approved" and not a.get("image_only")
                ]
                is_description_only = task_res.get("improvement_type") == "description" or task_res.get("target_fields") == ["descriptionHtml"]

                if is_description_only and failed_count == 0 and len(successful_titles) > 0 and remaining_pending == 0:
                    lines = [
                        f"All {len(successful_titles)} product descriptions have been successfully updated and verified in Shopify.",
                        "",
                        f"Proposals reviewed: {total_reviewed} | Verified: {verified_count}",
                        "",
                        "Updated products:",
                    ]
                    for idx, title in enumerate(successful_titles, start=1):
                        lines.append(f"{idx}. {title}")
                    lines.append("")
                    lines.append("Only product descriptions were changed.")
                elif applied_count == 0 and failed_count > 0:
                    lines = [
                        "Bulk approval failed. No Shopify products were updated.",
                        "",
                        f"Proposals reviewed: {total_reviewed}",
                        f"Eligible for update: {total_eligible}",
                        "Successfully applied to Shopify: 0",
                        f"Failed updates: {failed_count}",
                    ]
                    all_failed = bulk_res.get("failed_proposals") or bulk_res.get("failed") or []
                    if all_failed:
                        lines.append("")
                        lines.append("Failed updates:")
                        for f in all_failed:
                            prod_t = f.get("product_title", "Product")
                            err_m = f.get("error", "Unknown error")
                            lines.append(f"  • {prod_t}: {err_m}")
                    lines.append("")
                    lines.append("No modifications were made to your live Shopify catalog.")
                elif applied_count > 0 and failed_count > 0:
                    lines = [
                        "Bulk approval partially completed.",
                        "",
                        f"Proposals reviewed: {total_reviewed}",
                        f"Eligible for update: {total_eligible}",
                        f"Successfully applied to Shopify: {applied_count}",
                        f"Verified on live catalog: {verified_count}",
                        f"Failed updates: {failed_count}",
                    ]
                    if successful_titles:
                        lines.append("")
                        lines.append("Updated products:")
                        for idx, title in enumerate(successful_titles, start=1):
                            lines.append(f"{idx}. {title}")
                    text_failed2 = [f for f in (bulk_res.get("failed_proposals") or bulk_res.get("failed") or []) if not f.get("image_only")]
                    if text_failed2:
                        lines.append("")
                        lines.append("Failed updates:")
                        for f in text_failed2:
                            prod_t = f.get("product_title", "Product")
                            err_m = f.get("error", "Unknown error")
                            lines.append(f"  • {prod_t}: {err_m}")
                    lines.append("")
                    lines.append("No unapproved changes were made.")
                elif applied_count == 0 and failed_count == 0 and already_applied == 0:
                    lines = [
                        "No proposals were eligible for Shopify application (0 approved).",
                        "",
                        f"Proposals reviewed: {total_reviewed}",
                        f"Eligible for update: {total_eligible}",
                        "Successfully applied to Shopify: 0",
                    ]
                    if skipped_count > 0:
                        lines.append(f"Skipped (read-only / prompts): {skipped_count}")
                    lines.append("")
                    lines.append("No modifications were made to your live Shopify catalog.")
                else:
                    lines = [
                        "Bulk approval completed.",
                        "",
                        f"Proposals reviewed: {total_reviewed}",
                        f"Eligible for update: {total_eligible}",
                        f"Successfully applied to Shopify: {applied_count}",
                        f"Verified on live catalog: {verified_count}",
                    ]
                    if skipped_count > 0:
                        lines.append(f"Skipped (read-only / prompts): {skipped_count}")
                    if already_applied > 0:
                        lines.append(f"Already applied (up to date): {already_applied}")
                    if successful_titles:
                        lines.append("")
                        lines.append("Updated products:")
                        for idx, title in enumerate(successful_titles, start=1):
                            lines.append(f"{idx}. {title}")
                    lines.append("")
                    lines.append("No unapproved changes were made.")

                if image_results:
                    img_applied = [r for r in image_results if r.get("shopify_uploaded") is True]
                    img_failed = [r for r in image_results if not r.get("shopify_uploaded")]
                    if img_applied:
                        lines.append("")
                        lines.append("Images applied to Shopify:")
                        for idx, r in enumerate(img_applied, start=1):
                            lines.append(f"{idx}. {r.get('product_title', 'Product')}")
                    if img_failed:
                        lines.append("")
                        lines.append("Image uploads failed:")
                        for r in img_failed:
                            lines.append(f"  • {r.get('product_title', 'Product')}: {r.get('error', 'Image upload failed')}")

                if remaining_pending > 0:
                    lines.append("")
                    lines.append(f"{applied_count + already_applied} pushed in this step, {remaining_pending} still pending. Continuing with the next 10.")

                try:
                    sync_map = {
                        str(p.get("proposal_id") or p.get("_id")): {
                            "approval_status": p.get("approval_status"),
                            **({"verified": p["verified"]} if "verified" in p else {}),
                            **({"partial_failure": p["partial_failure"]} if "partial_failure" in p else {}),
                            **({"failed_fields": p["failed_fields"]} if "failed_fields" in p else {}),
                            **({"field_statuses": p["field_statuses"]} if "field_statuses" in p else {}),
                        }
                        for p in updated_proposals
                        if isinstance(p, dict) and (p.get("proposal_id") or p.get("_id"))
                    }
                    BulkJobService.sync_proposal_statuses(
                        task_id=task_id,
                        job_id=task_res.get("job_id"),
                        updates_by_proposal_id=sync_map,
                    )
                except Exception:
                    pass

                _batch_gate = None
                _progress_counts = None
                if task_res.get("job_id") or task_res.get("batches"):
                    try:
                        from bson import ObjectId as _BsonOid
                        from app.db.mongodb import database as _db
                        _job_doc = None
                        if task_res.get("job_id") and _BsonOid.is_valid(str(task_res["job_id"])):
                            _job_doc = _db["bulk_jobs"].find_one({"_id": _BsonOid(str(task_res["job_id"]))})
                        if not _job_doc:
                            _job_doc = _db["bulk_jobs"].find_one({"task_id": task_id})
                        if _job_doc:
                            _batch_gate = BulkJobService.compute_batch_gate_state(_job_doc, updated_proposals)
                            _progress_counts = BulkJobService.compute_progress_counts(_job_doc, updated_proposals)
                    except Exception:
                        _batch_gate = None

                if _batch_gate and _batch_gate.get("batch_state") in {"applied_and_verified", "completed"} and _batch_gate.get("can_advance_to_next_batch") and remaining_products > 0:
                    lines.append("")
                    lines.append(f"Batch {_batch_gate.get('batch_number', 1)} applied and verified ({remaining_products} products remaining). Click Continue to next 10 products when ready.")
                elif _batch_gate and not _batch_gate.get("can_advance_to_next_batch") and _batch_gate.get("gate_reason") and remaining_products > 0:
                    lines.append("")
                    lines.append(_batch_gate["gate_reason"])

                msg = "\n".join(lines)

                has_more_pending = any(
                    isinstance(p, dict)
                    and p.get("approval_status") == "pending"
                    and (
                        (not p.get("is_read_only") and p.get("improvement_type") != "image" and bool(p.get("proposed_updates")))
                        or (isinstance(p.get("generated_image"), dict) and bool(p["generated_image"].get("image_id")) and p["generated_image"].get("shopify_uploaded") is False)
                    )
                    for p in updated_proposals
                ) or (remaining_products > 0) or (remaining_pending > 0)

                result = {
                    **task_res,
                    "message": msg,
                    "bulk_approval_result": bulk_res,
                    "shopify_updated": applied_count > 0 or already_applied > 0,
                    "approval_required": has_more_pending,
                    "proposals": updated_proposals,
                    **({"batch_gate": _batch_gate} if _batch_gate else {}),
                    **({"progress_counts": _progress_counts} if _progress_counts else {}),
                }
                new_status = "awaiting_proposal_approval" if has_more_pending else ("failed" if failed_count > 0 and approved_count == 0 else "completed")
            else:
                bulk_res = BulkJobService.bulk_reject_all(
                    task_id=task_id,
                    proposal_ids=clean_proposal_ids or None,
                    shop_domain=task_store,
                    application_id=application_id,
                )
                updated_proposals = []
                rejected_sync_map = {}
                target_id_set = {str(x) for x in (clean_proposal_ids or [])}
                for prop in task_res.get("proposals", []):
                    if isinstance(prop, dict):
                        p_id = str(prop.get("proposal_id") or prop.get("_id") or "")
                        cur_status = str(prop.get("approval_status") or "").lower()
                        should_reject = (p_id in target_id_set) if target_id_set else (cur_status == "pending")
                        if should_reject and cur_status == "pending":
                            rejected_sync_map[p_id] = {"approval_status": "declined"}
                            updated_proposals.append({
                                **prop,
                                "approval_status": "declined",
                                "lifecycle_status": "declined",
                                "status": "declined",
                            })
                        else:
                            updated_proposals.append(prop)

                try:
                    if rejected_sync_map:
                        BulkJobService.sync_proposal_statuses(
                            task_id=task_id,
                            job_id=task_res.get("job_id"),
                            updates_by_proposal_id=rejected_sync_map,
                        )
                except Exception:
                    pass

                result = {
                    **task_res,
                    "message": f"Declined all {bulk_res.get('rejected_count', 0)} proposals. No Shopify changes were made.",
                    "bulk_rejection_result": bulk_res,
                    "shopify_updated": False,
                    "approval_required": False,
                    "proposals": updated_proposals,
                }
                new_status = "declined"

            try:
                from app.repositories.workflow_state import message_collection
                conv_id = task.get("conversation_id")
                if conv_id and task_id:
                    review_msg = message_collection.find_one(
                        {"conversation_id": conv_id, "task_id": task_id, "role": "agent", "data.proposals.0": {"$exists": True}},
                        sort=[("created_at", 1)],
                    )
                    if review_msg:
                        existing_data = review_msg.get("data") or {}
                        message_collection.update_one(
                            {"_id": review_msg["_id"]},
                            {"$set": {"data": {**existing_data, "proposals": result.get("proposals", [])}}},
                        )
            except Exception:
                pass

            claimed_task = transition_task(
                task_id=task_id,
                expected_status=permission_status,
                new_status=new_status,
                result=result,
                application_id=application_id,
                shop_domain=task_store,
            )
            if not claimed_task:
                from app.repositories.workflow_state import update_task
                update_task(
                    task_id=task_id,
                    status=new_status,
                    result=result,
                    application_id=application_id,
                    shop_domain=task_store,
                )

            return {
                "task_id": task_id,
                "conversation_id": conversation_id,
                "status": new_status,
                "result": result,
            }

        if not target_proposal_id:
            raise ValueError(
                "Could not find a pending proposal ID associated with this task."
            )

        if not approved:
            try:
                reject_description_proposal_bound(
                    target_proposal_id,
                    shop_domain=task_store,
                    application_id=application_id,
                    task_id=task_id,
                )
            except Exception:
                pass

            updated_proposals = []
            if "proposals" in task_res and isinstance(task_res["proposals"], list):
                for prop in task_res["proposals"]:
                    if isinstance(prop, dict) and prop.get("proposal_id") == target_proposal_id:
                        updated_proposals.append({
                            **prop,
                            "approval_status": "declined",
                            "lifecycle_status": "declined",
                            "status": "declined",
                        })
                    else:
                        updated_proposals.append(prop)

            has_more_pending = any(
                isinstance(p, dict) and p.get("approval_status") == "pending"
                for p in updated_proposals
            )

            result = {
                **task_res,
                "message": "Proposal was declined. No Shopify changes were made.",
                "proposal_id": target_proposal_id,
                "proposal_status": "declined",
                "shopify_updated": False,
                "approval_required": has_more_pending,
            }
            if updated_proposals:
                result["proposals"] = updated_proposals
            if task_res.get("job_id") or task_res.get("batches"):
                try:
                    from bson import ObjectId as _BsonOid
                    from app.db.mongodb import database as _db
                    from app.services.bulk_job_service import BulkJobService
                    BulkJobService.sync_proposal_statuses(
                        task_id=task_id,
                        job_id=task_res.get("job_id"),
                        updates_by_proposal_id={str(target_proposal_id): {"approval_status": "declined", "verified": False}},
                    )
                    _job_doc = None
                    if task_res.get("job_id") and _BsonOid.is_valid(str(task_res["job_id"])):
                        _job_doc = _db["bulk_jobs"].find_one({"_id": _BsonOid(str(task_res["job_id"]))})
                    if not _job_doc:
                        _job_doc = _db["bulk_jobs"].find_one({"task_id": task_id})
                    if _job_doc:
                        result["batch_gate"] = BulkJobService.compute_batch_gate_state(_job_doc, updated_proposals)
                        result["progress_counts"] = BulkJobService.compute_progress_counts(_job_doc, updated_proposals)
                except Exception:
                    pass

            new_status = "awaiting_proposal_approval" if has_more_pending else "declined"
            claimed_task = transition_task(
                task_id=task_id,
                expected_status=permission_status,
                new_status=new_status,
                result=result,
                application_id=application_id,
                shop_domain=task_store,
            )

            if not claimed_task:
                if is_specific_proposal_action:
                    from app.repositories.workflow_state import update_task
                    update_task(
                        task_id=task_id,
                        status=new_status,
                        result=result,
                        application_id=application_id,
                        shop_domain=task_store,
                    )
                else:
                    raise ValueError(
                        "This task has already been processed by another request."
                    )

            return {
                "task_id": task_id,
                "conversation_id": conversation_id,
                "status": new_status,
                "result": result,
            }

        # Merchant approved the proposal -> apply and verify with live Shopify
        _single_doc = prop_doc
        if _single_doc is None and ObjectId.is_valid(str(target_proposal_id)):
            _single_doc = prop_coll.find_one({"_id": ObjectId(str(target_proposal_id))})
        _single_updates = (_single_doc or {}).get("proposed_updates") or {}
        _single_gen_img = (_single_doc or {}).get("generated_image")
        _single_has_img = isinstance(_single_gen_img, dict) and bool(_single_gen_img.get("image_id")) and _single_gen_img.get("shopify_uploaded") is False
        _single_has_cat = isinstance((_single_doc or {}).get("category_proposal"), dict) and bool(_single_doc["category_proposal"].get("proposal_id"))
        _single_has_alt = any(isinstance(a, dict) and bool(a.get("proposal_id")) for a in ((_single_doc or {}).get("alt_text_proposals") or []))

        if isinstance(_single_doc, dict) and not _single_updates and (_single_has_img or _single_has_cat or _single_has_alt):
            _img_apply = None
            _img_ok = True
            if _single_has_img:
                from app.agent.proposals.image_apply import apply_generated_image_for_proposal
                _img_apply = await apply_generated_image_for_proposal(
                    target_proposal_id, shopify_client=client, shop_domain=task_store
                )
                _img_ok = isinstance(_img_apply, dict) and _img_apply.get("shopify_uploaded") is True

            _extras = None
            _extras_text = ""
            _cat_ok = True
            _alt_ok = True
            if _single_has_cat or _single_has_alt:
                from app.agent.unified_extras import apply_extras_for_proposal_id, summarize_extras
                _extras = await apply_extras_for_proposal_id(
                    target_proposal_id, client=client, store=task_store, application_id=application_id
                )
                if _extras:
                    _extras_text = summarize_extras(_extras)
                _cat_ok = (not _single_has_cat) or bool(((_extras or {}).get("category") or {}).get("verified") is True)
                _alt_list = (_extras or {}).get("alt_text") or []
                _alt_ok = (not _single_has_alt) or (bool(_alt_list) and all(a.get("verified") is True for a in _alt_list))

            _all_ok = _img_ok and _cat_ok and _alt_ok
            _err_parts = []
            if not _img_ok:
                _err_parts.append((_img_apply.get("upload_error") if isinstance(_img_apply, dict) else None) or "Image upload to Shopify failed.")
            if not _cat_ok:
                _err_parts.append(((_extras or {}).get("category") or {}).get("message") or "Category update could not be verified on Shopify.")
            if not _alt_ok:
                _alt_errs = [a.get("message") for a in ((_extras or {}).get("alt_text") or []) if not a.get("verified") and a.get("message")]
                _err_parts.append(" ".join(_alt_errs) if _alt_errs else "Alt text update could not be verified on Shopify.")

            _set_doc = {}
            if _extras:
                _set_doc["extras_result"] = _extras
            if _all_ok:
                _set_doc.update({"approval_status": "approved", "lifecycle_status": "verified", "status": "verified"})
            if _set_doc:
                prop_coll.update_one({"_id": _single_doc["_id"]}, {"$set": _set_doc})

            product_title = _single_doc.get("product_title") or task_res.get("current_product_title") or "Product"
            updated_proposals = []
            if "proposals" in task_res and isinstance(task_res["proposals"], list):
                for prop in task_res["proposals"]:
                    if isinstance(prop, dict) and str(prop.get("proposal_id") or prop.get("_id") or "") == str(target_proposal_id):
                        updated_proposals.append({
                            **prop,
                            "generated_image": _img_apply if isinstance(_img_apply, dict) and _img_apply.get("image_id") else prop.get("generated_image"),
                            "generated_image_error": (_img_apply.get("upload_error") if isinstance(_img_apply, dict) and not _img_ok else None),
                            "approval_status": "approved" if _all_ok else "pending",
                            "lifecycle_status": "verified" if _all_ok else "pending",
                            "status": "verified" if _all_ok else "pending",
                            "verified": _all_ok,
                            **({"extras_result": _extras} if _extras else {}),
                        })
                    else:
                        updated_proposals.append(prop)
            has_more_pending = any(
                isinstance(p, dict) and p.get("approval_status") == "pending"
                for p in updated_proposals
            )
            _msg_lines = []
            if _single_has_img:
                _msg_lines.append(
                    f"Generated image for {product_title} has been uploaded and verified on Shopify."
                    if _img_ok
                    else f"Image upload for {product_title} failed: {_err_parts[0]}"
                )
            if _extras_text:
                _msg_lines.append(_extras_text)
            result = {
                **task_res,
                "message": "\n\n".join(_msg_lines) or "Changes processed.",
                "proposal_id": target_proposal_id,
                "proposal_status": "approved" if _all_ok else "pending",
                "verified": _all_ok,
                "shopify_updated": _all_ok,
                "approval_required": has_more_pending or not _all_ok,
                **({"image_result": _img_apply} if isinstance(_img_apply, dict) else {}),
                **({"extras_result": _extras} if _extras else {}),
                **({"extras_warning": " ".join(_err_parts)} if _err_parts else {}),
            }
            if updated_proposals:
                result["proposals"] = updated_proposals
            if task_res.get("job_id") or task_res.get("batches"):
                try:
                    from bson import ObjectId as _BsonOid
                    from app.db.mongodb import database as _db
                    from app.services.bulk_job_service import BulkJobService
                    BulkJobService.sync_proposal_statuses(
                        task_id=task_id,
                        job_id=task_res.get("job_id"),
                        updates_by_proposal_id={str(target_proposal_id): {"approval_status": "declined", "verified": False}},
                    )
                    _job_doc = None
                    if task_res.get("job_id") and _BsonOid.is_valid(str(task_res["job_id"])):
                        _job_doc = _db["bulk_jobs"].find_one({"_id": _BsonOid(str(task_res["job_id"]))})
                    if not _job_doc:
                        _job_doc = _db["bulk_jobs"].find_one({"task_id": task_id})
                    if _job_doc:
                        result["batch_gate"] = BulkJobService.compute_batch_gate_state(_job_doc, updated_proposals)
                        result["progress_counts"] = BulkJobService.compute_progress_counts(_job_doc, updated_proposals)
                except Exception:
                    pass
            new_status = "awaiting_proposal_approval" if (has_more_pending or not _all_ok) else "completed"
            transition_task(
                task_id=task_id,
                expected_status=permission_status,
                new_status=new_status,
                result=result,
                application_id=application_id,
                shop_domain=task_store,
            )
            return {
                "task_id": task_id,
                "conversation_id": conversation_id,
                "status": new_status,
                "result": result,
            }

        approval_result = await approve_description_proposal(
            target_proposal_id,
            shopify_client=client,
            shop_domain=task_store,
            application_id=application_id,
            proposal_version=proposal_version,
            confirm_identity_change=confirm_identity_change,
        )

        _img_apply = None
        try:
            from app.agent.proposals.image_apply import apply_generated_image_for_proposal
            _img_apply = await apply_generated_image_for_proposal(
                target_proposal_id, shopify_client=client, shop_domain=task_store
            )
        except Exception:
            _img_apply = None
        _comp = {}
        try:
            from app.agent.proposals.companions import apply_companions
            _comp = await apply_companions(target_proposal_id, client=client, store=task_store, application_id=application_id) or {}
        except Exception:
            _comp = {}

        # Unified Fix All: same approval also applies the linked category and alt text
        _extras = None
        _extras_text = ""
        try:
            from app.agent.unified_extras import apply_extras_for_proposal_id, summarize_extras
            _extras = await apply_extras_for_proposal_id(
                target_proposal_id, client=client, store=task_store, application_id=application_id
            )
            if _extras:
                _extras_text = summarize_extras(_extras)
        except Exception:
            _extras = None

        product_title = (
            task_res.get("current_product_title")
            or approval_result.get("product_title")
            or "Product"
        )

        updated_proposals = []
        if "proposals" in task_res and isinstance(task_res["proposals"], list):
            for prop in task_res["proposals"]:
                if isinstance(prop, dict) and prop.get("proposal_id") == target_proposal_id:
                    updated_proposals.append({
                        **prop,
                        "generated_image": _img_apply if isinstance(_img_apply, dict) and _img_apply.get("image_id") else prop.get("generated_image"),
                        "generated_image_error": (_img_apply.get("upload_error") if isinstance(_img_apply, dict) and _img_apply.get("image_id") else prop.get("generated_image_error")),
                        **_comp,
                        "approval_status": "approved",
                        "lifecycle_status": "verified",
                        "status": "verified",
                        "verified": True,
                        **({"updated_product": approval_result["product"]} if approval_result.get("product") else {}),
                        **({"field_results": approval_result["field_results"]} if approval_result.get("field_results") else {}),
                        **({"verified_score": approval_result["verified_score"]} if approval_result.get("verified_score") else {}),
                        **({"previous_score": approval_result["previous_score"]} if approval_result.get("previous_score") else {}),
                        **({"extras_result": _extras} if _extras else {}),
                    })
                else:
                    updated_proposals.append(prop)

        has_more_pending = any(
            isinstance(p, dict) and p.get("approval_status") == "pending"
            for p in updated_proposals
        )

        result = {
            **task_res,
            "message": (
                f"Proposal for {product_title} has been approved and applied to Shopify. "
                "The changes were verified on live Shopify."
                + (f"\n\n{_extras_text}" if _extras_text else "")
            ),
            "proposal_id": target_proposal_id,
            "proposal_status": "approved",
            "approval_result": approval_result,
            "shopify_updated": True,
            "approval_required": has_more_pending,
        }
        if updated_proposals:
            result["proposals"] = updated_proposals
        if task_res.get("job_id") or task_res.get("batches"):
            try:
                from bson import ObjectId as _BsonOid
                from app.db.mongodb import database as _db
                from app.services.bulk_job_service import BulkJobService
                BulkJobService.sync_proposal_statuses(
                    task_id=task_id,
                    job_id=task_res.get("job_id"),
                    updates_by_proposal_id={str(target_proposal_id): {"approval_status": "approved", "verified": True}},
                )
                _job_doc = None
                if task_res.get("job_id") and _BsonOid.is_valid(str(task_res["job_id"])):
                    _job_doc = _db["bulk_jobs"].find_one({"_id": _BsonOid(str(task_res["job_id"]))})
                if not _job_doc:
                    _job_doc = _db["bulk_jobs"].find_one({"task_id": task_id})
                if _job_doc:
                    result["batch_gate"] = BulkJobService.compute_batch_gate_state(_job_doc, updated_proposals)
                    result["progress_counts"] = BulkJobService.compute_progress_counts(_job_doc, updated_proposals)
            except Exception:
                pass
            if conversation_id:
                try:
                    from app.repositories.workflow_state import message_collection
                    _review_msg = message_collection.find_one(
                        {"conversation_id": conversation_id, "task_id": task_id, "role": "agent", "data.proposals.0": {"$exists": True}},
                        sort=[("created_at", 1)],
                    )
                    if _review_msg:
                        message_collection.update_one(
                            {"_id": _review_msg["_id"]},
                            {"$set": {
                                "data.proposals": updated_proposals,
                                **({"data.batch_gate": result["batch_gate"]} if result.get("batch_gate") else {}),
                                **({"data.progress_counts": result["progress_counts"]} if result.get("progress_counts") else {}),
                            }},
                        )
                except Exception:
                    pass

        new_status = "awaiting_proposal_approval" if has_more_pending else "completed"
        claimed_task = transition_task(
            task_id=task_id,
            expected_status=permission_status,
            new_status=new_status,
            result=result,
            application_id=application_id,
            shop_domain=task_store,
        )








        if not claimed_task:
            if is_specific_proposal_action:
                from app.repositories.workflow_state import update_task
                update_task(
                    task_id=task_id,
                    status=new_status,
                    result=result,
                    application_id=application_id,
                    shop_domain=task_store,
                )
            else:
                raise ValueError(
                    "This task has already been processed by another request."
                )

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": new_status,
            "result": result,
        }

    if not approved:
        result = {
            "message": (
                "Research was declined. No product changes were made."
            ),
            "shopify_updated": False,
            "approval_required": True,
        }

        claimed_task = transition_task(
            task_id=task_id,
            expected_status=permission_status,
            new_status="declined",
            result=result,
            application_id=application_id,
            shop_domain=task_store,
        )

        if not claimed_task:
            if is_specific_proposal_action:
                from app.repositories.workflow_state import update_task
                update_task(
                    task_id=task_id,
                    status=new_status,
                    result=result,
                    application_id=application_id,
                    shop_domain=task_store,
                )
            else:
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

        new_status = "completed"
        claimed_task = transition_task(
            task_id=task_id,
            expected_status=permission_status,
            new_status=new_status,
            result=result,
            application_id=application_id,
            shop_domain=task_store,
        )

        if not claimed_task:
            if is_specific_proposal_action:
                from app.repositories.workflow_state import update_task
                update_task(
                    task_id=task_id,
                    status=new_status,
                    result=result,
                    application_id=application_id,
                    shop_domain=task_store,
                )
            else:
                raise ValueError(
                    "This task has already been processed by another request."
                )

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": "completed",
            "result": result,
        }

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
        shop_domain=task_store,
    )

    if not claimed_task:
        raise ValueError(
            "This task has already been claimed by another request. "
            "Please refresh the conversation."
        )

    candidate = candidates[0]
    product_id = candidate.get("product_id")

    task_plan = task.get("plan") or {}
    improvement_type = task_plan.get("improvement_type")
    target_fields = task_plan.get("target_fields")
    merchant_message = task.get("merchant_message")

    try:
        proposal = await create_description_proposal(
            product_id,
            application_id=application_id,
            shopify_client=client,
            shop_domain=task_store,
            improvement_type=improvement_type,
            target_fields=target_fields,
            message=merchant_message,
            **({"seo_mode": task_plan.get("seo_mode")} if task_plan.get("seo_mode") else {}),
        )

        # Companion proposals (category, alt text): created only for the combined Fix All request.
        _companions = {}
        try:
            from app.agent.proposals.companions import prepare_companions
            _companions = await prepare_companions(
                proposal,
                product_id=product_id,
                client=client,
                store=task_store,
                application_id=application_id,
                improvement_type=improvement_type,
                target_fields=target_fields,
            )
        except Exception:
            _companions = {}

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
            "seo_metadata": proposal.get("seo_metadata", {}),
            "keyword_research": proposal.get("keyword_research", {}),
            "audit": proposal.get("audit", {}),
            "companion_proposals": _companions,
        }

        has_updates = bool(proposal.get("proposed_updates"))
        is_needs_info = proposal.get("approval_status") == "needs_information" or not has_updates
        task_status = "awaiting_information" if is_needs_info else "awaiting_proposal_approval"
        task_message = (
            f"I prepared a proposal for one product using verified Shopify facts. "
            "Please review it before deciding whether to approve it. "
            "I have not updated Shopify."
            if not is_needs_info
            else (
                f"I inspected {proposal.get('product_title') or candidate.get('product_title')}. "
                + " ".join(proposal.get("missing_information", []))
                + " Please provide the missing product facts so I can prepare an accurate proposal."
            )
        )

        result = {
            "message": task_message,
            "description_candidates": candidates,
            "current_candidate_index": 0,
            "current_product_id": product_id,
            "current_product_title": proposal.get("product_title") or candidate.get("product_title"),
            "current_proposal_id": None if is_needs_info else proposal.get("proposal_id"),
            "proposals": [] if is_needs_info else [proposal_summary],
            "failures": [],
            "next_action": "merchant_review_and_individual_proposal_approval" if not is_needs_info else "merchant_provide_information_or_retry",
            "research_implemented": True,
            "shopify_updated": False,
            "approval_required": not is_needs_info,
            "remaining_products": len(candidates) - 1,
        }

        transition_task(
            task_id=task_id,
            expected_status="research_in_progress",
            new_status=task_status,
            result=result,
            application_id=application_id,
            shop_domain=task_store,
        )

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": task_status,
            "result": result,
        }

    except Exception as exc:
        # Fall back to verified Shopify facts before declaring research_failed
        try:
            from app.agent.proposals.builder import create_shopify_facts_proposal
            fallback_prop = await create_shopify_facts_proposal(
                product_id,
                shopify_client=client,
                proposal_collection=proposal_collection,
                settings=settings,
                prepare_description_proposal=prepare_description_proposal,
                task_id=task_id,
                conversation_id=conversation_id,
                application_id=application_id,
                shop_domain=task_store,
                improvement_type=improvement_type,
                target_fields=target_fields,
                message=merchant_message,
                **({"seo_mode": task_plan.get("seo_mode")} if task_plan.get("seo_mode") else {}),
            )
            fallback_summary = {
                "proposal_id": fallback_prop.get("proposal_id"),
                "product_id": fallback_prop.get("product_id"),
                "product_title": fallback_prop.get("product_title"),
                "approval_status": fallback_prop.get("approval_status"),
                "research_status": "failed",
                "evidence_status": "shopify_data_only",
                "current_values": fallback_prop.get("current_values", {}),
                "proposed_updates": fallback_prop.get("proposed_updates", {}),
                "evidence": fallback_prop.get("evidence", {}),
                "research": {"research_status": "failed"},
                "missing_information": fallback_prop.get("missing_information", []) or [
                    "External research failed or produced low evidence. A safe proposal was drafted using verified Shopify product data only."
                ],
                "explanations": fallback_prop.get("explanations", []),
                "field_reasons": fallback_prop.get("field_reasons", {}),
                "seo_metadata": fallback_prop.get("seo_metadata", {}),
                "keyword_research": fallback_prop.get("keyword_research", {}),
                "audit": fallback_prop.get("audit", {}),
            }
            res_status = "awaiting_proposal_approval" if fallback_prop.get("approval_status") == "pending" else "awaiting_information"
            fallback_result = {
                "message": (
                    f"External research was unavailable. I drafted a safe proposal for {fallback_prop.get('product_title') or candidate.get('product_title')} "
                    "using verified Shopify facts instead. No Shopify changes were made."
                ),
                "description_candidates": candidates,
                "current_candidate_index": 0,
                "current_product_id": product_id,
                "current_product_title": fallback_prop.get("product_title") or candidate.get("product_title"),
                "current_proposal_id": fallback_prop.get("proposal_id"),
                "proposals": [fallback_summary],
                "failures": [],
                "next_action": "merchant_review_and_individual_proposal_approval",
                "research_implemented": False,
                "shopify_updated": False,
                "approval_required": True,
                "remaining_products": len(candidates) - 1,
            }
            transition_task(
                task_id=task_id,
                expected_status="research_in_progress",
                new_status=res_status,
                result=fallback_result,
                application_id=application_id,
                shop_domain=task_store,
            )
            return {
                "task_id": task_id,
                "conversation_id": conversation_id,
                "status": res_status,
                "result": fallback_result,
            }
        except Exception:
            pass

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
            shop_domain=task_store,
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
    shop_domain: str | None = None,
    shopify_client=None,
):
    task = get_task(task_id, application_id=application_id, shop_domain=shop_domain) or {}
    task_plan = task.get("plan") or {}

    def _create_proposal(product_id, **kwargs):
        return create_description_proposal(
            product_id,
            application_id=application_id,
            shopify_client=shopify_client,
            shop_domain=shop_domain,
            improvement_type=kwargs.get("improvement_type") or task_plan.get("improvement_type"),
            target_fields=kwargs.get("target_fields") or task_plan.get("target_fields"),
            message=kwargs.get("message") or task.get("merchant_message"),
            **({"seo_mode": task_plan.get("seo_mode")} if task_plan.get("seo_mode") else {}),
        )

    return await _process_next_product(
        task_id,
        get_task_fn=lambda task_id: get_task(
            task_id,
            application_id=application_id,
            shop_domain=shop_domain,
        ),
        transition_task_fn=lambda **kwargs: transition_task(
            **kwargs,
            application_id=application_id,
            shop_domain=shop_domain,
        ),
        save_message_fn=lambda *args, **kwargs: save_message(
            *args,
            **kwargs,
            application_id=application_id,
            shop_domain=shop_domain,
        ),
        create_description_proposal_fn=_create_proposal,
        safe_failure_detail_fn=_safe_failure_detail,
        get_candidates_fn=_get_candidates,
    )
