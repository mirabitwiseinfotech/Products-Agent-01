"""
Route definitions for the Agent Chat API.

Provides HTTP endpoints for chat messages, task confirmations, product research,
conversation history, merchant guidelines/rules, and store-specific memory.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException

from app.core.config import settings

from app.agent.confirmation import confirm_merchant_task
from app.agent.intent_router import classify_message
from app.agent.orchestrator import run_merchant_agent
from app.agent.service import research_product_evidence
from app.agent.task_manager import (
    create_conversation,
    delete_conversation,
    delete_message,
    get_conversation_messages,
    validate_conversation,
)
from app.repositories.workflow_state import (
    list_conversations as repo_list_conversations,
    list_tasks as repo_list_tasks,
)
from app.api.v1.agent_chat_dependencies import (
    StoreContext,
    require_permission,
    require_store_context,
)
from app.api.v1.agent_chat_helpers import (
    _call,
    _call_async,
    _save_simple_chat_message,
    _answer_catalog_issue_request,
    _answer_missing_category_request,
    _answer_missing_alt_text_request,
    get_chat_symbol,
)
from app.schemas.agent import (
    AgentConfirmationRequest,
    AgentMessageRequest,
    AgentNextBatchRequest,
    ResearchTestRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/agent-chat",
    tags=["Autonomous Shopify Agent"],
)


@router.post("/message")
async def send_agent_message(
    request: AgentMessageRequest,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    application_id = context.application_id
    shop_domain = context.shop_domain
    shopify_client = context.shopify_client
    store_profile = context.store_profile

    validate_conversation_fn = get_chat_symbol("validate_conversation", validate_conversation, globals())
    create_conversation_fn = get_chat_symbol("create_conversation", create_conversation, globals())
    classify_message_fn = get_chat_symbol("classify_message", classify_message, globals())
    save_simple_chat_message_fn = get_chat_symbol("_save_simple_chat_message", _save_simple_chat_message, globals())
    require_permission_fn = get_chat_symbol("require_permission", require_permission, globals())
    answer_catalog_issue_request_fn = get_chat_symbol("_answer_catalog_issue_request", _answer_catalog_issue_request, globals())
    answer_missing_category_request_fn = get_chat_symbol("_answer_missing_category_request", _answer_missing_category_request, globals())
    answer_missing_alt_text_request_fn = get_chat_symbol("_answer_missing_alt_text_request", _answer_missing_alt_text_request, globals())
    run_merchant_agent_fn = get_chat_symbol("run_merchant_agent", run_merchant_agent, globals())

    try:
        if request.conversation_id:
            _call(
                validate_conversation_fn,
                request.conversation_id,
                application_id=application_id,
                shop_domain=shop_domain,
            )
            conversation_id = request.conversation_id
        else:
            conversation_id = _call(
                create_conversation_fn,
                application_id=application_id,
                shop_domain=shop_domain,
            )

        intent = classify_message_fn(request.message)
        _single_ids = None
        _tgt_fields = getattr(request, "target_fields", None) or []
        if _tgt_fields == ["category"]:
            intent = "missing_category"
            if getattr(request, "product_ids", None):
                _single_ids = [str(p) for p in request.product_ids]
        elif _tgt_fields == ["alt_text"]:
            intent = "missing_alt_text"
            if getattr(request, "product_ids", None):
                _single_ids = [str(p) for p in request.product_ids]
        elif _tgt_fields == ["media"]:
            intent = "product_request"
        else:
            import re as _re_single
            _single_match = _re_single.match(
                r"^\s*(fix missing category for|improve missing alt text for)\b", request.message or "", _re_single.I
            )
            if _single_match and getattr(request, "product_ids", None):
                _single_ids = [str(p) for p in request.product_ids][:1]
                intent = "missing_category" if _single_match.group(1).lower().startswith("fix") else "missing_alt_text"
            elif getattr(request, "product_ids", None) and intent in {
                "greeting",
                "capabilities",
                "catalog_product_count",
                "catalog_issue_count",
                "catalog_issue_list",
                "catalog_issue_filter",
            }:
                intent = "product_request"

        if intent == "greeting":
            save_simple_chat_message_fn(
                conversation_id,
                "merchant",
                request.message,
                application_id,
                shop_domain=shop_domain,
            )

            reply = "Hi! What would you like to work on today?"

            save_simple_chat_message_fn(
                conversation_id,
                "agent",
                reply,
                application_id,
                shop_domain=shop_domain,
            )

            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "conversation",
                "result": {
                    "task_type": "greeting",
                    "message": reply,
                },
            }

        if intent == "capabilities":
            from app.agent.intent_router import CAPABILITIES_REPLY

            save_simple_chat_message_fn(
                conversation_id,
                "merchant",
                request.message,
                application_id,
                shop_domain=shop_domain,
            )

            reply = CAPABILITIES_REPLY

            save_simple_chat_message_fn(
                conversation_id,
                "agent",
                reply,
                application_id,
                shop_domain=shop_domain,
            )

            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "conversation",
                "result": {
                    "task_type": "capabilities",
                    "message": reply,
                },
            }

        if intent in {
            "catalog_product_count",
            "catalog_issue_count",
            "catalog_issue_list",
            "catalog_issue_filter",
        }:
            if context.connection and "permissions" in context.connection:
                require_permission_fn(context.connection, "audit:read")

            return await answer_catalog_issue_request_fn(
                request.message,
                conversation_id,
                intent,
                application_id,
                shop_domain=shop_domain,
                shopify_client=shopify_client,
            )

        if intent == "missing_alt_text":
            if context.connection and "permissions" in context.connection:
                require_permission_fn(context.connection, "audit:read")

            return await answer_missing_alt_text_request_fn(
                request.message,
                conversation_id,
                intent,
                application_id,
                shop_domain=shop_domain,
                shopify_client=shopify_client,
                product_ids=_single_ids,
            )

        if intent == "missing_category":
            if context.connection and "permissions" in context.connection:
                require_permission_fn(context.connection, "audit:read")

            return await answer_missing_category_request_fn(
                request.message,
                conversation_id,
                intent,
                application_id,
                shop_domain=shop_domain,
                shopify_client=shopify_client,
                product_ids=_single_ids,
            )

        if intent == "unsupported_mutation":
            save_simple_chat_message_fn(
                conversation_id,
                "merchant",
                request.message,
                application_id,
                shop_domain=shop_domain,
            )

            reply = (
                "I can review product prices, SKUs, barcodes "
                "and inventory, but I don't change those fields. "
                "I can still identify product readiness issues "
                "and suggest safe content improvements."
            )

            save_simple_chat_message_fn(
                conversation_id,
                "agent",
                reply,
                application_id,
                shop_domain=shop_domain,
            )

            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "unsupported",
                "result": {
                    "task_type": "unsupported_mutation",
                    "message": reply,
                    "shopify_updated": False,
                },
            }

        _extra = {"seo_mode": request.seo_mode} if getattr(request, "seo_mode", None) else {}
        return await _call_async(
            run_merchant_agent_fn,
            request.message,
            conversation_id=conversation_id,
            application_id=application_id,
            shop_domain=shop_domain,
            shopify_client=shopify_client,
            store_profile=store_profile,
            scope=request.scope,
            product_ids=request.product_ids,
            target_fields=request.target_fields,
            **_extra,
        )

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    except HTTPException:
        raise

    except Exception:
        logger.exception("Agent message processing failed")
        raise HTTPException(
            status_code=500,
            detail=(
                "Agent message processing failed. "
                "Check the backend logs for details."
            ),
        )


@router.post("/confirm")
async def confirm_agent_task(
    request: AgentConfirmationRequest,
    context: StoreContext = Depends(require_store_context("tasks:confirm", allow_legacy_fallback=True)),
):
    confirm_merchant_task_fn = get_chat_symbol("confirm_merchant_task", confirm_merchant_task, globals())
    from app.key_usage.linking import bind_origin  # request-link
    bind_origin(request.task_id, context.shop_domain)
    save_message_fn = get_chat_symbol("save_message", None, globals())
    try:
        response = await _call_async(
            confirm_merchant_task_fn,
            task_id=request.task_id,
            approved=request.approved,
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            shopify_client=context.shopify_client,
            proposal_id=request.proposal_id,
            proposal_ids=request.proposal_ids,
            proposal_version=request.proposal_version,
            confirm_identity_change=request.confirm_identity_change,
        )
        if isinstance(response, dict) and response.get("conversation_id"):
            conv_id = response["conversation_id"]
            res = response.get("result") or {}
            msg = res.get("message")
            if msg and save_message_fn:
                try:
                    ack_data = dict(res)
                    # The original task message already retains and updates the proposal cards.
                    # Do not duplicate proposal cards into the completion acknowledgment message.
                    ack_data["proposals"] = []
                    ack_data["requires_merchant_approval"] = False
                    save_task_id = request.task_id or (response.get("task_id") if isinstance(response, dict) else None)
                    _call(
                        save_message_fn,
                        save_task_id,
                        "agent",
                        msg,
                        conversation_id=conv_id,
                        data=ack_data,
                        application_id=context.application_id,
                        shop_domain=context.shop_domain,
                    )
                except Exception:
                    pass
        return response

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    except Exception:
        logger.exception("Agent confirmation failed")
        raise HTTPException(
            status_code=500,
            detail=(
                "Confirmation could not be processed. "
                "Check the backend logs for details."
            ),
        )


@router.post("/next-batch")
async def next_bulk_batch(
    request: AgentNextBatchRequest,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    """Generate the next 10-product batch for an existing bulk task, isolated to the active store."""
    from bson import ObjectId
    from app.db.mongodb import database
    from app.schemas.shopify_connection import normalize_shop_domain
    from app.services.bulk_job_service import BulkJobService, _normalize_product_id
    from app.agent.service import create_shopify_facts_proposal_for_task
    from app.repositories.workflow_state import get_task, update_task, message_collection

    resolved_store = normalize_shop_domain(context.shop_domain) if context.shop_domain else settings.SHOPIFY_STORE_DOMAIN
    job_coll = database["bulk_jobs"]

    job_doc = None
    if request.job_id:
        try:
            job_doc = job_coll.find_one({"_id": ObjectId(request.job_id), "store": resolved_store})
        except Exception:
            job_doc = None
    if not job_doc and request.task_id:
        job_doc = job_coll.find_one({"task_id": request.task_id, "store": resolved_store})

    if not job_doc:
        raise HTTPException(status_code=404, detail="Bulk job not found for this store.")

    job_id = str(job_doc["_id"])
    resolved_task_id = request.task_id or job_doc.get("task_id")
    from app.key_usage.linking import bind_origin  # request-link
    bind_origin(resolved_task_id, resolved_store)
    task_doc = get_task(resolved_task_id, application_id=context.application_id, shop_domain=resolved_store) if resolved_task_id else None
    task_result = (task_doc or {}).get("result") or {}
    conv_id = request.conversation_id or (task_doc or {}).get("conversation_id") or job_doc.get("conversation_id")

    # Guard: completed tasks must not generate additional batches
    total_job_products = int(job_doc.get("total_products") or len(job_doc.get("candidate_products") or []) or 0)
    if job_doc.get("status") == "completed" or int(job_doc.get("current_index") or 0) >= total_job_products:
        existing_proposals = list(task_result.get("proposals") or job_doc.get("proposals") or [])
        progress_counts = BulkJobService.compute_progress_counts(job_doc, existing_proposals)
        completed_result = {
            **task_result,
            "job_id": job_id,
            "message": "All eligible products have been processed.",
            "proposals": existing_proposals,
            "batch_number": job_doc.get("batch_number", task_result.get("batch_number", 1)),
            "batches": job_doc.get("batches", task_result.get("batches", [])),
            "product_tracking": job_doc.get("product_tracking", task_result.get("product_tracking", {})),
            "products_inspected": progress_counts["processed"],
            "total_selected": progress_counts["total"],
            "remaining_products": 0,
            "is_incomplete": False,
            "progress_counts": progress_counts,
        }
        return {
            "task_id": resolved_task_id,
            "job_id": job_id,
            "conversation_id": conv_id,
            "status": (task_doc or {}).get("status") or "completed",
            "result": completed_result,
        }

    def _bound_create_proposal(pid, **kwargs):
        return create_shopify_facts_proposal_for_task(
            pid,
            application_id=kwargs.pop("application_id", context.application_id or job_doc.get("application_id")),
            shop_domain=kwargs.pop("shop_domain", resolved_store),
            shopify_client=kwargs.pop("shopify_client", context.shopify_client),
            **kwargs,
        )

    batch_res = await BulkJobService.process_next_batch(
        job_id,
        create_proposal_fn=_bound_create_proposal,
        shopify_client=context.shopify_client,
        message="Next 10 Products",
    )

    if batch_res.get("already_in_flight"):
        raise HTTPException(status_code=409, detail="A batch is already being generated for this job. Please wait.")

    job = batch_res.get("job") or job_doc
    new_batch_proposals = batch_res.get("batch_proposals", [])
    total_candidates = job.get("total_products", len(task_result.get("description_candidates", [])))
    current_idx = job.get("current_index", len(task_result.get("proposals", [])))
    remaining = max(0, total_candidates - current_idx)

    existing_proposals = list(task_result.get("proposals") or [])
    seen_pids = {_normalize_product_id(p.get("product_id")) for p in existing_proposals if isinstance(p, dict) and p.get("product_id")}
    for p in new_batch_proposals:
        norm_p = _normalize_product_id(p.get("product_id"))
        if norm_p and norm_p not in seen_pids:
            existing_proposals.append(p)
            seen_pids.add(norm_p)

    imp_type = task_result.get("improvement_type") or job.get("improvement_type")
    is_image_job = imp_type == "image" or any(
        isinstance(p, dict) and (p.get("improvement_type") == "image" or p.get("prompt"))
        for p in existing_proposals
    )
    if is_image_job:
        prep_count = sum(
            1 for p in existing_proposals
            if isinstance(p, dict) and (p.get("prompt") or p.get("generation_prompt") or p.get("proposed_updates"))
            and p.get("status") != "failed" and p.get("prompt_status") != "Failed"
        )
    else:
        prep_count = sum(
            1 for p in existing_proposals
            if isinstance(p, dict) and p.get("proposed_updates") and p.get("approval_status") == "pending"
        )

    batch_num = job.get("batch_number", task_result.get("batch_number", 1))
    if remaining > 0:
        batch_msg = (
            f"Batch {batch_num}: {len(new_batch_proposals)} products generated "
            f"({current_idx} of {total_candidates} eligible products processed, {remaining} products remaining)."
        )
    else:
        batch_msg = (
            f"All eligible products have been processed ({prep_count} proposals prepared across {total_candidates} eligible products)."
        )

    progress_counts = BulkJobService.compute_progress_counts(job, existing_proposals)
    new_status = "completed" if (is_image_job and remaining == 0) else "awaiting_proposal_approval"
    new_result = {
        **task_result,
        "job_id": job_id,
        "message": batch_msg,
        "proposals": existing_proposals,
        "batch_number": batch_num,
        "batches": job.get("batches", task_result.get("batches", [])),
        "product_tracking": job.get("product_tracking", task_result.get("product_tracking", {})),
        "products_inspected": current_idx,
        "total_selected": total_candidates,
        "remaining_products": remaining,
        "is_incomplete": remaining > 0,
        "proposals_prepared": prep_count,
        "progress_counts": progress_counts,
        "approval_required": prep_count > 0,
    }

    if resolved_task_id:
        try:
            update_task(resolved_task_id, new_status, new_result)
        except Exception as exc:
            logger.warning("Could not update task %s after next batch: %s", resolved_task_id, exc)

    if conv_id and resolved_task_id:
        try:
            review_msg = message_collection.find_one(
                {"conversation_id": conv_id, "task_id": resolved_task_id, "role": "agent", "data.proposals.0": {"$exists": True}},
                sort=[("created_at", 1)],
            ) or message_collection.find_one(
                {"conversation_id": conv_id, "task_id": resolved_task_id, "role": "agent"},
                sort=[("created_at", -1)],
            )
            if review_msg:
                message_collection.update_one(
                    {"_id": review_msg["_id"]},
                    {"$set": {"content": batch_msg, "data": new_result}},
                )
        except Exception as exc:
            logger.warning("Could not update agent message for task %s: %s", resolved_task_id, exc)

    return {
        "task_id": resolved_task_id,
        "job_id": job_id,
        "conversation_id": conv_id,
        "status": new_status,
        "result": new_result,
    }


@router.post("/research-test")
async def test_product_research(
    request: ResearchTestRequest,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    research_product_evidence_fn = get_chat_symbol("research_product_evidence", research_product_evidence, globals())
    try:
        return await _call_async(
            research_product_evidence_fn,
            request.product_id,
            shopify_client=context.shopify_client,
            shop_domain=context.shop_domain,
            application_id=context.application_id,
        )

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    except Exception:
        logger.exception("Product research test failed")
        raise HTTPException(
            status_code=500,
            detail="Product research failed. Check the backend logs for details.",
        )


@router.get("/products/search")
async def search_shopify_products(
    query: str = "",
    limit: int = 20,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    """Search live Shopify products by title or fetch recent catalog products."""
    shopify_client = context.shopify_client
    if not shopify_client:
        return {"products": []}
    try:
        if query.strip():
            raw_products = await shopify_client.search_products_by_title(query.strip())
        else:
            raw_products = await shopify_client.get_products(limit=limit)

        products = []
        for p in raw_products or []:
            if isinstance(p, dict):
                gid = p.get("id") or ""
                num_id = gid.split("/")[-1] if "/" in gid else gid
                featured = p.get("featuredImage") or {}
                img_url = featured.get("url") if isinstance(featured, dict) else ""
                products.append({
                    "id": gid,
                    "numeric_id": num_id,
                    "title": p.get("title") or "Untitled Product",
                    "vendor": p.get("vendor") or "",
                    "product_type": p.get("productType") or "",
                    "image_url": img_url,
                })
        return {"products": products[:limit]}
    except Exception as exc:
        logger.warning(f"Live product search failed: {exc}")
        return {"products": []}


@router.get("/conversations")
async def read_conversations(
    limit: int = 20,
    context: StoreContext = Depends(require_store_context("tasks:read", allow_legacy_fallback=True)),
):
    """List recent conversations scoped to the active store."""
    try:
        convs = repo_list_conversations(
            limit=limit,
            application_id=context.application_id,
            shop_domain=context.shop_domain,
        )
        return {"conversations": convs}
    except Exception:
        logger.exception("Failed to list conversations")
        raise HTTPException(status_code=500, detail="Could not list conversations.")


@router.get("/tasks")
async def read_tasks(
    limit: int = 20,
    context: StoreContext = Depends(require_store_context("tasks:read", allow_legacy_fallback=True)),
):
    """List recent tasks scoped to the active store."""
    try:
        tasks = repo_list_tasks(
            limit=limit,
            application_id=context.application_id,
            shop_domain=context.shop_domain,
        )
        return {"tasks": tasks}
    except Exception:
        logger.exception("Failed to list tasks")
        raise HTTPException(status_code=500, detail="Could not list tasks.")


@router.get("/conversations/{conversation_id}/messages")
async def read_conversation_messages(
    conversation_id: str,
    limit: int = settings.CONVERSATION_HISTORY_LIMIT,
    before_id: str | None = None,
    skip: int = 0,
    context: StoreContext = Depends(require_store_context("tasks:read", allow_legacy_fallback=True)),
):
    get_conversation_messages_fn = get_chat_symbol("get_conversation_messages", get_conversation_messages, globals())
    try:
        kwargs = {
            "conversation_id": conversation_id,
            "limit": limit,
            "application_id": context.application_id,
            "shop_domain": context.shop_domain,
        }
        if before_id:
            kwargs["before_id"] = before_id
        if skip:
            kwargs["skip"] = skip

        return {
            "conversation_id": conversation_id,
            "messages": _call(
                get_conversation_messages_fn,
                **kwargs,
            ),
        }

    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    except Exception:
        logger.exception("Conversation history could not be loaded")
        raise HTTPException(
            status_code=500,
            detail="Conversation history could not be loaded.",
        )


@router.delete("/conversations/{conversation_id}/messages/{message_id}")
async def delete_conversation_message_endpoint(
    conversation_id: str,
    message_id: str,
    context: StoreContext = Depends(require_store_context("tasks:read", allow_legacy_fallback=True)),
):
    delete_message_fn = get_chat_symbol("delete_message", delete_message, globals())
    try:
        deleted = _call(
            delete_message_fn,
            message_id=message_id,
            conversation_id=conversation_id,
            application_id=context.application_id,
            shop_domain=context.shop_domain,
        )
        if isinstance(deleted, dict):
            if not deleted.get("deleted"):
                raise HTTPException(status_code=404, detail="Message not found or already deleted.")
            return {
                "status": "success",
                "message_id": message_id,
                "conversation_id": conversation_id,
                "deleted": True,
                "deleted_ids": deleted.get("deleted_ids", [message_id]),
                "conversation_empty": deleted.get("conversation_empty", False),
            }
        if not deleted:
            raise HTTPException(status_code=404, detail="Message not found or already deleted.")
        return {
            "status": "success",
            "message_id": message_id,
            "conversation_id": conversation_id,
            "deleted": True,
            "deleted_ids": [message_id],
            "conversation_empty": False,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to delete message %s in conversation %s", message_id, conversation_id)
        raise HTTPException(status_code=500, detail="Could not delete message.")


@router.delete("/conversations/{conversation_id}")
async def delete_conversation_endpoint(
    conversation_id: str,
    context: StoreContext = Depends(require_store_context("tasks:read", allow_legacy_fallback=True)),
):
    delete_conversation_fn = get_chat_symbol("delete_conversation", delete_conversation, globals())
    try:
        deleted = _call(
            delete_conversation_fn,
            conversation_id=conversation_id,
            application_id=context.application_id,
            shop_domain=context.shop_domain,
        )
        if isinstance(deleted, dict):
            if not deleted.get("deleted"):
                raise HTTPException(status_code=404, detail="Conversation not found or already deleted.")
            return {
                "status": "success",
                "deleted": True,
                "deleted_messages": deleted.get("deleted_messages", 0),
                "conversation_id": conversation_id,
            }
        if not deleted:
            raise HTTPException(status_code=404, detail="Conversation not found or already deleted.")
        return {
            "status": "success",
            "deleted": True,
            "deleted_messages": 0,
            "conversation_id": conversation_id,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to delete conversation %s", conversation_id)
        raise HTTPException(status_code=500, detail="Could not delete conversation.")


# ---------------------------------------------------------------------------
# Phase 4 Merchant Guidelines & Rules Endpoints
# ---------------------------------------------------------------------------

@router.post("/rules", status_code=201)
async def create_guideline(
    payload: dict,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    """Create a natural-language guideline/rule for the authenticated store."""
    from app.repositories.merchant_rules import create_merchant_rule
    rule_text = payload.get("rule_text") or ""
    category = payload.get("category") or "general"
    is_active = payload.get("is_active", True)
    try:
        rule = create_merchant_rule(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            rule_text=rule_text,
            category=category,
            is_active=is_active,
        )
        return rule
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logger.exception("Failed to create merchant rule")
        raise HTTPException(status_code=500, detail="Failed to create merchant rule.")


@router.get("/rules")
async def list_guidelines(
    active_only: bool = False,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    """List all guidelines or active-only guidelines for the authenticated store."""
    from app.repositories.merchant_rules import list_merchant_rules
    try:
        rules = list_merchant_rules(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            active_only=active_only,
        )
        return {"rules": rules, "count": len(rules)}
    except Exception:
        logger.exception("Failed to list merchant rules")
        raise HTTPException(status_code=500, detail="Failed to list merchant rules.")


@router.get("/rules/{rule_id}")
async def get_guideline(
    rule_id: str,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    """Retrieve a single rule scoped to the authenticated store."""
    from app.repositories.merchant_rules import get_merchant_rule
    try:
        rule = get_merchant_rule(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            rule_id=rule_id,
        )
        if not rule:
            raise HTTPException(status_code=404, detail="Rule not found.")
        return rule
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to get merchant rule")
        raise HTTPException(status_code=500, detail="Failed to get merchant rule.")


@router.put("/rules/{rule_id}")
async def update_guideline(
    rule_id: str,
    payload: dict,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    """Update rule text, category, or active status."""
    from app.repositories.merchant_rules import update_merchant_rule
    try:
        rule = update_merchant_rule(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            rule_id=rule_id,
            rule_text=payload.get("rule_text"),
            category=payload.get("category"),
            is_active=payload.get("is_active"),
        )
        if not rule:
            raise HTTPException(status_code=404, detail="Rule not found.")
        return rule
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to update merchant rule")
        raise HTTPException(status_code=500, detail="Failed to update merchant rule.")


@router.delete("/rules/{rule_id}")
async def delete_guideline(
    rule_id: str,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    """Delete a rule scoped to the authenticated store."""
    from app.repositories.merchant_rules import delete_merchant_rule
    try:
        deleted = delete_merchant_rule(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            rule_id=rule_id,
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Rule not found.")
        return {"status": "deleted", "rule_id": rule_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to delete merchant rule")
        raise HTTPException(status_code=500, detail="Failed to delete merchant rule.")


@router.patch("/rules/{rule_id}/status")
async def toggle_guideline_status(
    rule_id: str,
    payload: dict,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    """Enable or disable a rule for the authenticated store."""
    from app.repositories.merchant_rules import toggle_merchant_rule
    is_active = payload.get("is_active")
    if is_active is None:
        raise HTTPException(status_code=400, detail="'is_active' boolean field is required.")
    try:
        rule = toggle_merchant_rule(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            rule_id=rule_id,
            is_active=bool(is_active),
        )
        if not rule:
            raise HTTPException(status_code=404, detail="Rule not found.")
        return rule
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to toggle rule status")
        raise HTTPException(status_code=500, detail="Failed to toggle rule status.")


# ---------------------------------------------------------------------------
# Phase 4 Store-Specific Memory Endpoints
# ---------------------------------------------------------------------------

@router.post("/memory", status_code=201)
async def record_store_memory(
    payload: dict,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    """Record an explicit memory/preference for the authenticated store."""
    from app.repositories.store_memory import create_memory
    try:
        memory = create_memory(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            title=payload.get("title") or "",
            content=payload.get("content") or "",
            memory_type=payload.get("memory_type", "brand_preference"),
            tags=payload.get("tags", []),
            source=payload.get("source", "merchant_instruction"),
        )
        return memory
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception:
        logger.exception("Failed to record store memory")
        raise HTTPException(status_code=500, detail="Failed to record store memory.")


@router.get("/memory")
async def list_store_memories(
    memory_type: str | None = None,
    status: str = "active",
    limit: int = 50,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    """List persistent memories for the authenticated store."""
    from app.repositories.store_memory import list_memories
    try:
        memories = list_memories(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            memory_type=memory_type,
            status=status,
            limit=limit,
        )
        return {"memories": memories, "count": len(memories)}
    except Exception:
        logger.exception("Failed to list store memories")
        raise HTTPException(status_code=500, detail="Failed to list store memories.")


@router.get("/memory/relevant")
async def get_relevant_memories(
    query: str | None = None,
    tags: str | None = None,
    limit: int = 4,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    """Retrieve top-K relevant memories matching query keywords or tags."""
    from app.repositories.store_memory import search_relevant_memories
    try:
        query_kws = query.split() if query else []
        tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else []
        memories = search_relevant_memories(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            query_keywords=query_kws,
            tags=tag_list,
            limit=limit,
        )
        return {"relevant_memories": memories, "count": len(memories)}
    except Exception:
        logger.exception("Failed to search relevant memories")
        raise HTTPException(status_code=500, detail="Failed to search relevant memories.")


@router.get("/memory/{memory_id}")
async def get_single_memory(
    memory_id: str,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    """Get a single memory record, strictly isolated by store."""
    from app.repositories.store_memory import get_memory
    try:
        memory = get_memory(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            memory_id=memory_id,
        )
        if not memory:
            raise HTTPException(status_code=404, detail="Memory record not found.")
        return memory
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to get memory record")
        raise HTTPException(status_code=500, detail="Failed to get memory record.")


@router.put("/memory/{memory_id}")
async def update_store_memory(
    memory_id: str,
    payload: dict,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    """Correct or edit a memory record for the authenticated store."""
    from app.repositories.store_memory import update_memory
    try:
        memory = update_memory(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            memory_id=memory_id,
            title=payload.get("title"),
            content=payload.get("content"),
            tags=payload.get("tags"),
            status=payload.get("status"),
        )
        if not memory:
            raise HTTPException(status_code=404, detail="Memory record not found.")
        return memory
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to update memory record")
        raise HTTPException(status_code=500, detail="Failed to update memory record.")


@router.delete("/memory/{memory_id}")
async def delete_store_memory(
    memory_id: str,
    context: StoreContext = Depends(require_store_context("proposals:write", allow_legacy_fallback=True)),
):
    """Delete a memory record for the authenticated store."""
    from app.repositories.store_memory import delete_memory
    try:
        deleted = delete_memory(
            application_id=context.application_id,
            shop_domain=context.shop_domain,
            memory_id=memory_id,
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Memory record not found.")
        return {"status": "deleted", "memory_id": memory_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except HTTPException:
        raise
    except Exception:
        logger.exception("Failed to delete memory record")
        raise HTTPException(status_code=500, detail="Failed to delete memory record.")


__all__ = [
    "router",
    "send_agent_message",
    "confirm_agent_task",
    "test_product_research",
    "read_conversation_messages",
    "delete_conversation_message_endpoint",
    "delete_conversation_endpoint",
    "create_guideline",
    "list_guidelines",
    "get_guideline",
    "update_guideline",
    "delete_guideline",
    "toggle_guideline_status",
    "record_store_memory",
    "list_store_memories",
    "get_relevant_memories",
    "get_single_memory",
    "update_store_memory",
    "delete_store_memory",
]
