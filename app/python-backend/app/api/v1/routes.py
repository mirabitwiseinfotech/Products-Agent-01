from typing import Any
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, Header, HTTPException, Query

from app.integrations.connection_manager import require_connection
from app.integrations.merchant_context import StoreContext, require_store_context

from app.agent.service import (
    run_product_audit,
    get_product_readiness,
    get_product_suggestions,
    create_description_proposal,
    approve_description_proposal,
    approve_description_proposal_bound,
    get_proposal_record,
    reject_description_proposal,
    reject_description_proposal_bound,
    verify_proposal_update,
    verify_proposal_update_bound,
    shopify_client,
)
from app.agent.proposals.verifier import _is_task_associated_with_proposal

from app.agent.task_manager import task_collection, transition_task
from app.core.config import settings
from app.db.mongodb import check_mongodb
from app.agent.orchestrator import run_merchant_agent
from app.schemas.agent import ChatRequest, ProposalActionRequest, ProposalRequest


router = APIRouter(
    prefix="/agent",
    tags=["Commerce Readiness Agent"],
)


def _validate_proposal_action(proposal_id: str, request, context: StoreContext | None = None):
    if request is None:
        return {}
    shop_domain = getattr(context, "shop_domain", None) if context else None
    app_id = getattr(context, "application_id", None) if context else None
    proposal = get_proposal_record(proposal_id, shop_domain=shop_domain, application_id=app_id)
    if proposal.get("product_id") != request.product_id:
        raise ValueError("Proposal product does not match this action.")
    if proposal.get("proposal_version", 1) != request.proposal_version:
        raise ValueError("Proposal version changed; refresh before acting.")
    if proposal.get("proposed_updates") != request.approved_fields:
        raise ValueError("Approved fields changed; refresh before acting.")
    task_id_val = request.task_id or proposal.get("task_id")
    if request.task_id and not _is_task_associated_with_proposal(proposal, request.task_id):
        raise ValueError("Proposal task does not match this action.")

    if task_id_val and str(task_id_val).strip() not in {"null", "undefined", "all"}:
        proposal_store = proposal.get("store") or (shop_domain or settings.SHOPIFY_STORE_DOMAIN)
        task_query: dict[str, Any] = {
            "store": proposal_store,
        }
        if app_id:
            task_query["application_id"] = app_id
        try:
            task_query["$or"] = [
                {"_id": ObjectId(task_id_val)},
                {"_id": str(task_id_val)},
                {"task_id": str(task_id_val)},
            ]
        except (InvalidId, TypeError):
            task_query["$or"] = [
                {"_id": str(task_id_val)},
                {"task_id": str(task_id_val)},
            ]
        task = task_collection.find_one(task_query)
        if not task:
            from app.db.mongodb import database
            job = database["bulk_jobs"].find_one({"$or": [{"task_id": str(task_id_val)}, {"_id": str(task_id_val)}]})
            if not job:
                try:
                    job = database["bulk_jobs"].find_one({"_id": ObjectId(task_id_val)})
                except Exception:
                    pass
            if not job:
                raise ValueError("Proposal task does not reference this proposal.")
        task_result = task.get("result") or {}
        has_proposal_ref = (
            task_result.get("current_proposal_id") == proposal_id
            or task_result.get("proposal_id") == proposal_id
            or proposal_id in (task_result.get("proposal_ids") or [])
            or any(
                isinstance(item, dict) and str(item.get("proposal_id")) == str(proposal_id)
                for item in (task_result.get("proposals") or [])
            )
            or str(proposal.get("task_id")) == str(task_id_val)
        )
        if not has_proposal_ref:
            raise ValueError("Proposal task does not reference this proposal.")
        task_proposal = next(
            (
                item for item in task_result.get("proposals") or []
                if isinstance(item, dict)
                and str(item.get("proposal_id")) == str(proposal_id)
            ),
            None,
        )
        if task_proposal and (
            task_proposal.get("product_id") != request.product_id
            or task_proposal.get("proposal_version", 1) != request.proposal_version
            or task_proposal.get("proposed_updates") != request.approved_fields
        ):
            raise ValueError("Proposal task snapshot is stale or does not match.")

    return {
        "task_id": task_id_val,
        "product_id": request.product_id,
        "proposal_version": request.proposal_version,
        "approved_fields": request.approved_fields,
    }


def _sync_proposal_task(
    proposal_id: str,
    approval_result: dict,
    task_id: str | None = None,
):
    proposal_store = approval_result.get("store") or settings.SHOPIFY_STORE_DOMAIN
    query = {
        "store": proposal_store,
        "result.current_proposal_id": proposal_id,
    }
    if task_id:
        try:
            query["_id"] = ObjectId(task_id)
        except (InvalidId, TypeError):
            return
    task = task_collection.find_one(query, sort=[("updated_at", -1)])
    if not task:
        return

    task_id = str(task["_id"])
    result = dict(task.get("result") or {})
    result["approval_result"] = approval_result
    lifecycle_status = approval_result.get("lifecycle_status")
    approval_status = approval_result.get("approval_status")
    if not lifecycle_status:
        lifecycle_status = (
            "verified"
            if approval_result.get("verified") is True
            else approval_status
        )
    verified = lifecycle_status == "verified"
    proposal_status = approval_status or lifecycle_status
    result["approval_required"] = lifecycle_status == "pending"
    result["lifecycle_status"] = lifecycle_status
    result["next_action"] = {
        "verified": "merchant_decides_next_product",
        "rejected": "merchant_decides_next_product",
        "verification_required": "verify_current_proposal",
        "verification_failed": "create_new_proposal",
    }.get(lifecycle_status, result.get("next_action"))
    result["proposals"] = [
        {
            **proposal,
            **(
                {
                    "approval_status": (
                        "approved" if verified else proposal_status
                    ),
                    "lifecycle_status": lifecycle_status,
                    "proposal_version": approval_result.get(
                        "proposal_version",
                        proposal.get("proposal_version", 1),
                    ),
                    "current_values": approval_result.get(
                        "current_values",
                        proposal.get("current_values", {}),
                    ),
                    "proposed_updates": approval_result.get(
                        "proposed_updates",
                        proposal.get("proposed_updates", {}),
                    ),
                    "approved_fields": approval_result.get(
                        "approved_fields",
                        proposal.get("approved_fields", {}),
                    ),
                    "mutation_fields": approval_result.get(
                        "mutation_fields",
                        proposal.get("mutation_fields", []),
                    ),
                    "mutation_result": approval_result.get(
                        "mutation_result",
                        proposal.get("mutation_result"),
                    ),
                    "mutation_error": approval_result.get(
                        "mutation_error",
                        proposal.get("mutation_error"),
                    ),
                    "mutation_errors": approval_result.get(
                        "mutation_errors",
                        proposal.get("mutation_errors", []),
                    ),
                    "verification_error": approval_result.get(
                        "detail",
                        approval_result.get(
                            "verification_error",
                            proposal.get("verification_error"),
                        ),
                    ),
                    "verification_result": approval_result.get(
                        "verification_result",
                        proposal.get("verification_result"),
                    ),
                    "field_results": approval_result.get("field_results", {}),
                    "verified_product": (
                        approval_result.get("product")
                        or approval_result.get("updated_product")
                        if verified
                        else proposal.get("verified_product")
                    ),
                }
                if proposal.get("proposal_id") == proposal_id
                else {}
            ),
        }
        for proposal in result.get("proposals") or []
    ]
    if verified or lifecycle_status == "rejected":
        result["shopify_updated"] = verified
        transition_task(
            task_id,
            expected_status=task.get("status"),
            new_status="awaiting_next_product",
            result=result,
        )
        return

    task_status = (
        "verification_failed"
        if lifecycle_status == "verification_failed"
        else "verification_required"
        if lifecycle_status in {"verification_required", "mutation_in_progress"}
        else "awaiting_proposal_approval"
    )
    transition_task(
        task_id,
        expected_status=task.get("status"),
        new_status=task_status,
        result=result,
    )


@router.get("/health")
async def agent_health():
    return {
        "status": "running",
        "mongodb_connected": check_mongodb(),
    }


@router.get("/shopify/test")
async def test_shopify(
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    try:
        shop_info = await context.shopify_client.test_connection()
        return {
            "connected": True,
            "shop": shop_info,
        }
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        )


@router.post("/audit")
async def audit_store_products(
    context: StoreContext = Depends(require_store_context("audit:read", allow_legacy_fallback=True)),
):
    try:
        return await run_product_audit(
            shopify_client=context.shopify_client,
            application_id=context.application_id,
        )

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        )

@router.post("/chat")
async def chat_with_agent(
    request: ChatRequest,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    try:
        return await run_merchant_agent(
            request.message,
            conversation_id=request.conversation_id,
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            shopify_client=context.shopify_client,
            store_profile=context.store_profile,
        )

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        )


@router.get("/products/{product_id}/readiness")
async def product_readiness(
    product_id: str,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    try:
        return await get_product_readiness(product_id, shopify_client=context.shopify_client)

    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )

    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        )


@router.get("/products/{product_id}/suggestions")
async def product_suggestions(
    product_id: str,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    try:
        return await get_product_suggestions(product_id, shopify_client=context.shopify_client)

    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )

    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        )


@router.post("/proposals")
async def create_proposal(
    request: ProposalRequest,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    try:
        return await create_description_proposal(
            request.product_id,
            application_id=context.application_id,
            shopify_client=context.shopify_client,
            shop_domain=context.shop_domain,
        )

    except ValueError as exc:
        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )

    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        )


def _norm_tags_set(val: Any) -> set[str]:
    if val is None:
        return set()
    items = val.split(",") if isinstance(val, str) else val
    if not isinstance(items, (list, tuple, set)):
        return set()
    return {str(t).strip().lower() for t in items if str(t).strip()}


def _extract_before_field(doc: dict[str, Any], field: str) -> Any:
    current = doc.get("current_values") or {}
    before_after = doc.get("before_and_after") or {}
    if field in current:
        return current.get(field)
    if field in before_after and isinstance(before_after[field], dict):
        return before_after[field].get("before")
    if field == "seo_title":
        return (current.get("seo") or {}).get("title") or (before_after.get("seo") or {}).get("before", {}).get("title")
    if field == "seo_description":
        return (current.get("seo") or {}).get("description") or (before_after.get("seo") or {}).get("before", {}).get("description")
    if field == "description":
        return current.get("descriptionHtml") or (before_after.get("descriptionHtml") or {}).get("before")
    return None


def _compare_live_field(field: str, proposed_val: Any, before_val: Any, live_product: dict[str, Any]) -> tuple[bool, bool, bool]:
    """Return (comparable, matches_proposed, changed_from_before_and_proposed)."""
    if field == "tags":
        live_set = _norm_tags_set(live_product.get("tags"))
        prop_set = _norm_tags_set(proposed_val)
        if live_set == prop_set:
            return True, True, False
        if before_val is not None:
            before_set = _norm_tags_set(before_val)
            if live_set != before_set:
                return True, False, True
        return True, False, False

    if field == "seo" and isinstance(proposed_val, dict):
        live_seo = live_product.get("seo") or {}
        before_seo = before_val if isinstance(before_val, dict) else {}
        sub_keys = [k for k in ("title", "description") if k in proposed_val]
        if not sub_keys:
            return False, False, False
        all_match = True
        any_changed = False
        for k in sub_keys:
            lv = str(live_seo.get(k) or "").strip()
            pv = str(proposed_val.get(k) or "").strip()
            if lv != pv:
                all_match = False
                if k in before_seo and before_seo.get(k) is not None:
                    bv = str(before_seo.get(k) or "").strip()
                    if lv != bv:
                        any_changed = True
        return True, all_match, any_changed

    live_map = {
        "title": live_product.get("title"),
        "descriptionHtml": live_product.get("descriptionHtml"),
        "description": live_product.get("descriptionHtml"),
        "productType": live_product.get("productType"),
        "vendor": live_product.get("vendor"),
        "handle": live_product.get("handle"),
        "seo_title": (live_product.get("seo") or {}).get("title"),
        "seo_description": (live_product.get("seo") or {}).get("description"),
    }
    if field not in live_map:
        return False, False, False

    lv = str(live_map[field] or "").strip()
    pv = str(proposed_val or "").strip()
    if lv == pv:
        return True, True, False
    if before_val is not None:
        bv = str(before_val or "").strip()
        if lv != bv:
            return True, False, True
    return True, False, False


async def _reconcile_pending_with_shopify(
    proposals_list: list[dict[str, Any]],
    proposal_collection: Any,
    application_id: str | None,
    shop_domain: str | None,
) -> tuple[list[dict[str, Any]], int]:
    """Check up to 20 pending proposals against live Shopify product values."""
    if not proposals_list:
        return proposals_list, 0
    try:
        from bson import ObjectId
        from app.shopify.client_factory import get_shopify_client_for_store

        client = get_shopify_client_for_store(
            application_id=application_id,
            shop_domain=shop_domain,
        )
    except Exception:
        return proposals_list, 0

    live_cache: dict[str, dict[str, Any] | None] = {}
    kept: list[dict[str, Any]] = []
    removed_count = 0

    for idx, doc in enumerate(proposals_list):
        if idx >= 20:
            kept.append(doc)
            continue
        proposed_updates = doc.get("proposed_updates")
        product_id = doc.get("product_id")
        if not product_id or not isinstance(proposed_updates, dict) or not proposed_updates:
            kept.append(doc)
            continue

        pid_key = str(product_id)
        if pid_key not in live_cache:
            try:
                live_cache[pid_key] = await client.get_product_by_id(pid_key)
            except Exception:
                live_cache[pid_key] = None
        live_product = live_cache[pid_key]
        if not isinstance(live_product, dict):
            kept.append(doc)
            continue

        comparable_count = 0
        all_match = True
        changed_in_shopify = False
        for field, prop_val in proposed_updates.items():
            before_val = _extract_before_field(doc, field)
            comparable, matches, changed = _compare_live_field(field, prop_val, before_val, live_product)
            if not comparable:
                all_match = False
                continue
            comparable_count += 1
            if not matches:
                all_match = False
            if changed:
                changed_in_shopify = True

        if comparable_count > 0 and all_match:
            try:
                proposal_collection.update_one(
                    {"_id": ObjectId(doc["_id"])},
                    {
                        "$set": {
                            "status": "applied_elsewhere",
                            "lifecycle_status": "applied_elsewhere",
                            "updated_at": datetime.now(timezone.utc),
                        }
                    },
                )
            except Exception:
                pass
            removed_count += 1
            continue

        if changed_in_shopify:
            doc["changed_in_shopify"] = True
        kept.append(doc)

    return kept, removed_count


@router.get("/proposals")
async def list_proposals(
    product_id: str | None = None,
    task_id: str | None = None,
    status: str | None = None,
    improvement_type: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0),
    context: StoreContext = Depends(require_store_context("proposals:read", allow_legacy_fallback=True)),
):
    """
    List persisted proposals for the authenticated merchant store.
    Supports filtering by product_id, task_id, approval status, and improvement type.
    """
    from app.db.mongodb import proposal_collection
    from app.schemas.shopify_connection import normalize_shop_domain

    resolved_store = normalize_shop_domain(context.shop_domain) if context.shop_domain else settings.SHOPIFY_STORE_DOMAIN
    query = {"store": resolved_store}
    if context.application_id:
        query["application_id"] = {"$in": [context.application_id, None]}
    if product_id:
        query["product_id"] = product_id
    if task_id:
        query["task_id"] = task_id
    pending_only = (status or "").strip().lower() == "pending"
    if pending_only:
        # "Pending" must mean exactly what approve/reject accept: approval_status
        # is "pending" AND the lifecycle is "pending" (a missing lifecycle falls
        # back to approval_status, like proposal_lifecycle_status()).
        query["approval_status"] = "pending"
        query["$and"] = [
            {
                "$or": [
                    {"lifecycle_status": "pending"},
                    {"lifecycle_status": {"$exists": False}},
                    {"lifecycle_status": None},
                ]
            }
        ]
    elif status:
        query["$or"] = [
            {"approval_status": status},
            {"status": status},
            {"lifecycle_status": status},
        ]
    if improvement_type:
        query["improvement_type"] = improvement_type

    cursor = proposal_collection.find(query).sort([("updated_at", -1), ("created_at", -1)]).skip(skip).limit(limit)
    proposals_list = []
    for doc in cursor:
        doc["_id"] = str(doc["_id"])
        if "proposal_id" not in doc:
            doc["proposal_id"] = doc["_id"]
        for dt_field in ["created_at", "updated_at", "applied_at", "verified_at"]:
            if doc.get(dt_field) and hasattr(doc[dt_field], "isoformat"):
                doc[dt_field] = doc[dt_field].isoformat()
        proposals_list.append(doc)

    total = proposal_collection.count_documents(query)
    if pending_only and proposals_list:
        proposals_list, removed_count = await _reconcile_pending_with_shopify(
            proposals_list,
            proposal_collection,
            context.application_id,
            resolved_store,
        )
        total = max(0, total - removed_count)

    response = {
        "proposals": proposals_list,
        "total": total,
        "returned": len(proposals_list),
        "has_more": skip + len(proposals_list) < total,
        "limit": limit,
        "skip": skip,
    }
    if pending_only and context.application_id:
        # Diagnostic: pending records of this store that belong to a different
        # application_id (for example proposals created while the backend still
        # used the old billing-app credentials). They are hidden on purpose
        # because approve/reject are scoped to application_id too.
        other_app_query = {k: v for k, v in query.items() if k != "application_id"}
        other_app_query["application_id"] = {"$ne": context.application_id}
        response["hidden_other_application"] = proposal_collection.count_documents(
            other_app_query
        )
    return response


@router.get("/proposals/{proposal_id}")
async def read_proposal(
    proposal_id: str,
    context: StoreContext = Depends(require_store_context("proposals:read", allow_legacy_fallback=True)),
):
    try:
        proposal = get_proposal_record(
            proposal_id,
            shop_domain=context.shop_domain,
            application_id=context.application_id,
        )
        _sync_proposal_task(
            proposal_id,
            proposal,
            task_id=proposal.get("task_id"),
        )
        return {"proposal": proposal}
    except ValueError as exc:
        import logging
        logging.getLogger(__name__).warning(
            "Proposal detail 404 for id=%s store=%s app_id=%s: %s",
            proposal_id,
            context.shop_domain,
            context.application_id,
            exc,
        )
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/proposals/{proposal_id}/approve")
async def approve_proposal(
    proposal_id: str,
    request: ProposalActionRequest | None = None,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    try:
        action_ctx = _validate_proposal_action(proposal_id, request, context=context)

        # Check if this is an image-only / category-only / alt-text-only proposal (no proposed_updates)
        _prop_rec = None
        try:
            _prop_rec = get_proposal_record(
                proposal_id,
                shop_domain=context.shop_domain,
                application_id=context.application_id,
            )
        except Exception:
            _prop_rec = None

        if isinstance(_prop_rec, dict) and not (_prop_rec.get("proposed_updates") or {}):
            _gen_img = _prop_rec.get("generated_image")
            _has_img = isinstance(_gen_img, dict) and bool(_gen_img.get("image_id"))
            _has_cat = isinstance(_prop_rec.get("category_proposal"), dict) and bool(_prop_rec["category_proposal"].get("proposal_id"))
            _has_alt = any(isinstance(a, dict) and bool(a.get("proposal_id")) for a in (_prop_rec.get("alt_text_proposals") or []))
            if _has_img or _has_cat or _has_alt:
                from app.db.mongodb import proposal_collection as _prop_coll
                from app.agent.proposals.executor import apply_and_verify_proposal

                _shared_res = await apply_and_verify_proposal(
                    proposal_id,
                    shopify_client=context.shopify_client,
                    proposal_collection=_prop_coll,
                    settings=settings,
                    task_id=action_ctx.get("task_id"),
                    product_id=action_ctx.get("product_id"),
                    proposal_version=action_ctx.get("proposal_version"),
                    approved_fields=action_ctx.get("approved_fields"),
                    application_id=context.application_id,
                    shop_domain=context.shop_domain,
                )
                _sync_proposal_task(proposal_id, _shared_res, task_id=action_ctx.get("task_id"))
                return _shared_res

        from app.db.mongodb import proposal_collection as _prop_coll
        from app.agent.proposals.executor import apply_and_verify_proposal

        if action_ctx:
            result = await apply_and_verify_proposal(
                proposal_id,
                shopify_client=context.shopify_client,
                proposal_collection=_prop_coll,
                settings=settings,
                application_id=context.application_id,
                shop_domain=context.shop_domain,
                confirm_identity_change=bool(request and request.confirm_identity_change),
                **action_ctx,
            )
        else:
            result = await apply_and_verify_proposal(
                proposal_id,
                shopify_client=context.shopify_client,
                proposal_collection=_prop_coll,
                settings=settings,
                application_id=context.application_id,
                shop_domain=context.shop_domain,
                confirm_identity_change=bool(request and request.confirm_identity_change),
            )
        _warnings_combined: list[str] = []
        try:
            from app.agent.proposals.image_apply import apply_generated_image_for_proposal
            _img_apply = await apply_generated_image_for_proposal(
                proposal_id, shopify_client=context.shopify_client, shop_domain=context.shop_domain
            )
            if isinstance(_img_apply, dict) and isinstance(result, dict):
                result = {**result, "image_result": _img_apply}
                if _img_apply.get("shopify_uploaded") is False:
                    _warnings_combined.append(_img_apply.get("upload_error") or "Image upload to Shopify failed.")
        except Exception:
            pass
        try:
            from app.agent.unified_extras import apply_extras_for_proposal_id, summarize_extras
            _extras = await apply_extras_for_proposal_id(
                proposal_id,
                client=context.shopify_client,
                store=context.shop_domain,
                application_id=context.application_id,
            )
            if _extras and isinstance(result, dict):
                result = {**result, "extras_result": _extras}
                _extras_txt = summarize_extras(_extras)
                if _extras_txt:
                    result["message"] = (result.get("message") or "").rstrip() + f"\n\n{_extras_txt}"
                _cat_r = _extras.get("category")
                if isinstance(_cat_r, dict) and not _cat_r.get("verified"):
                    _warnings_combined.append(_cat_r.get("message") or "Category update could not be verified on Shopify.")
                for _alt_r in _extras.get("alt_text") or []:
                    if isinstance(_alt_r, dict) and not _alt_r.get("verified"):
                        _warnings_combined.append(_alt_r.get("message") or "Alt text update could not be verified on Shopify.")
        except Exception:
            pass
        if _warnings_combined and isinstance(result, dict):
            result["extras_warning"] = " ".join(_warnings_combined)
        _sync_proposal_task(
            proposal_id,
            result,
            task_id=action_ctx.get("task_id"),
        )
        return result

    except ValueError as exc:
        message = str(exc)

        if "invalid" in message.lower():
            status_code = 400
        elif "not found" in message.lower():
            status_code = 404
        else:
            status_code = 409

        raise HTTPException(
            status_code=status_code,
            detail=message,
        )

    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        )


@router.post("/proposals/{proposal_id}/reject")
async def reject_proposal(
    proposal_id: str,
    request: ProposalActionRequest | None = None,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    try:
        action_ctx = _validate_proposal_action(proposal_id, request, context=context)
        if action_ctx:
            result = reject_description_proposal_bound(
                proposal_id,
                shop_domain=context.shop_domain,
                application_id=context.application_id,
                **action_ctx,
            )
        else:
            result = reject_description_proposal(
                proposal_id,
                shop_domain=context.shop_domain,
                application_id=context.application_id,
            )
        _sync_proposal_task(
            proposal_id,
            result,
            task_id=action_ctx.get("task_id"),
        )
        return result

    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail=str(exc),
        )

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        )



@router.post("/proposals/{proposal_id}/verify")
async def verify_proposal(
    proposal_id: str,
    request: ProposalActionRequest | None = None,
    context: StoreContext = Depends(require_store_context("proposals:read", allow_legacy_fallback=True)),
):
    """
    Read Shopify after an uncertain update. This endpoint never retries
    the mutation; it only reconciles the proposal against current values.
    """
    try:
        action_ctx = _validate_proposal_action(proposal_id, request, context=context)
        if action_ctx:
            result = await verify_proposal_update_bound(
                proposal_id,
                shopify_client=context.shopify_client,
                shop_domain=context.shop_domain,
                application_id=context.application_id,
                **action_ctx,
            )
        else:
            result = await verify_proposal_update(
                proposal_id,
                shopify_client=context.shopify_client,
                shop_domain=context.shop_domain,
            )
        _sync_proposal_task(
            proposal_id,
            result,
            task_id=action_ctx.get("task_id"),
        )
        return result
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# -------------------------------------------------------------
# AI Providers & Usage Endpoints
# -------------------------------------------------------------

@router.get("/ai/providers")
async def get_ai_providers_endpoint(
    context: StoreContext = Depends(require_store_context("settings:read", allow_legacy_fallback=True)),
):
    """Return health, configuration, and status for all AI providers."""
    from app.services.ai_usage_service import get_provider_status
    return get_provider_status(application_id=context.application_id)


@router.get("/ai/usage")
async def get_ai_usage_endpoint(
    context: StoreContext = Depends(require_store_context("settings:read", allow_legacy_fallback=True)),
):
    """Return token usage, estimated cost, and cloud vs local metrics."""
    from app.services.ai_usage_service import get_ai_usage_summary
    return get_ai_usage_summary(
        application_id=context.application_id,
        shop_domain=context.shop_domain,
    )


@router.post("/ai/credentials")
async def save_ai_credentials_endpoint(
    body: dict,
    context: StoreContext = Depends(require_store_context("settings:write", allow_legacy_fallback=True)),
):
    """Securely save merchant-owned AI credentials for this application."""
    from app.services.ai_usage_service import save_merchant_credentials
    return save_merchant_credentials(
        application_id=context.application_id,
        credentials=body,
    )


from datetime import datetime as _dt, timezone as _tz
from pydantic import BaseModel as _BaseModel


class _CustomTagsRequest(_BaseModel):
    tags: list[str]


@router.post("/proposals/{proposal_id}/custom-tags")
async def add_custom_tags_to_proposal(
    proposal_id: str,
    request: _CustomTagsRequest,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    try:
        rec = get_proposal_record(
            proposal_id,
            shop_domain=context.shop_domain,
            application_id=context.application_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    if rec.get("lifecycle_status") != "pending":
        raise HTTPException(status_code=409, detail="Tags can only be added while the proposal is waiting for approval.")
    current = (rec.get("proposed_updates") or {}).get("tags")
    if not isinstance(current, list):
        raise HTTPException(status_code=400, detail="This proposal does not change tags.")
    merged = [str(t).strip() for t in current if str(t).strip()]
    seen = {t.casefold() for t in merged}
    _added_custom = []
    for raw in request.tags:
        tag = " ".join(str(raw).split())[:255]
        if tag and tag.casefold() not in seen:
            merged.append(tag)
            _added_custom.append(tag)
            seen.add(tag.casefold())
    if len(merged) > 250:
        raise HTTPException(status_code=400, detail="A product can have at most 250 tags.")
    from app.db.mongodb import proposal_collection as _prop_coll
    new_version = int(rec.get("proposal_version") or 1) + 1
    _prop_coll.update_one(
        {"_id": ObjectId(proposal_id)},
        {"$set": {"proposed_updates.tags": merged, "proposal_version": new_version, "updated_at": _dt.now(_tz.utc)}, "$addToSet": {"custom_tags": {"$each": _added_custom}}},
    )
    try:
        _ids = [proposal_id, ObjectId(proposal_id)]
        task_collection.update_many(
            {"result.proposals.proposal_id": {"$in": _ids}},
            {"$set": {
                "result.proposals.$[p].proposed_updates.tags": merged,
                "result.proposals.$[p].proposal_version": new_version,
            }},
            array_filters=[{"p.proposal_id": {"$in": _ids}}],
        )
    except Exception:
        pass
    return {"proposal_id": proposal_id, "proposal_version": new_version, "tags": merged}

@router.post("/proposals/{proposal_id}/custom-tags/remove")
async def remove_custom_tag_from_proposal(
    proposal_id: str,
    request: _CustomTagsRequest,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    try:
        rec = get_proposal_record(
            proposal_id,
            shop_domain=context.shop_domain,
            application_id=context.application_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    if rec.get("lifecycle_status") != "pending":
        raise HTTPException(status_code=409, detail="Tags can only be removed while the proposal is waiting for approval.")
    from app.db.mongodb import proposal_collection as _prop_coll
    doc = _prop_coll.find_one({"_id": ObjectId(proposal_id)}) or {}
    custom = [str(t) for t in (doc.get("custom_tags") or [])]
    custom_keys = {t.casefold() for t in custom}
    drop = {" ".join(str(t).split()).casefold() for t in request.tags}
    drop = {t for t in drop if t in custom_keys}
    if not drop:
        raise HTTPException(status_code=400, detail="Only custom tags you added can be removed.")
    current = (rec.get("proposed_updates") or {}).get("tags") or []
    merged = [t for t in current if str(t).casefold() not in drop]
    left = [t for t in custom if t.casefold() not in drop]
    if not merged:
        raise HTTPException(status_code=400, detail="A tags proposal needs at least one tag.")
    new_version = int(rec.get("proposal_version") or 1) + 1
    _prop_coll.update_one(
        {"_id": ObjectId(proposal_id)},
        {"$set": {"proposed_updates.tags": merged, "custom_tags": left, "proposal_version": new_version, "updated_at": _dt.now(_tz.utc)}},
    )
    try:
        _ids = [proposal_id, ObjectId(proposal_id)]
        task_collection.update_many(
            {"result.proposals.proposal_id": {"$in": _ids}},
            {"$set": {
                "result.proposals.$[p].proposed_updates.tags": merged,
                "result.proposals.$[p].proposal_version": new_version,
            }},
            array_filters=[{"p.proposal_id": {"$in": _ids}}],
        )
    except Exception:
        pass
    return {"proposal_id": proposal_id, "proposal_version": new_version, "tags": merged, "custom_tags": left}