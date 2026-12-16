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


import asyncio as _asyncio_jobs
import os as _os_jobs
import time as _time_jobs
import uuid as _uuid_jobs
from fastapi import HTTPException as _HTTPException_jobs
from fastapi.encoders import jsonable_encoder as _jsonable_jobs

# Slow chat requests (bulk improve, confirm, next batch, report) finish in the background so no
# browser / proxy / tunnel timeout can cut them off. Results are kept 1 hour in MongoDB (with in-memory fallback).
_MESSAGE_JOBS: dict = {}
_MESSAGE_JOBS_TTL_SECONDS = 3600
_MESSAGE_INLINE_WAIT_SECONDS = float(_os_jobs.getenv("AGENT_MESSAGE_INLINE_WAIT_SECONDS", "60") or "60")
_MESSAGE_JOBS_INDEX_READY = False


def _jobs_collection():
    global _MESSAGE_JOBS_INDEX_READY
    try:
        from app.db.mongodb import database
        coll = database["agent_message_jobs"]
        if not _MESSAGE_JOBS_INDEX_READY:
            try:
                coll.create_index("expires_at", expireAfterSeconds=0, name="agent_message_jobs_ttl_idx")
                coll.create_index("job_id", unique=True, name="agent_message_jobs_id_idx")
            except Exception:
                pass
            _MESSAGE_JOBS_INDEX_READY = True
        return coll
    except Exception:
        return None


def _save_bg_job(job_id: str, doc: dict) -> None:
    from datetime import datetime, timedelta, timezone
    _MESSAGE_JOBS[job_id] = doc
    coll = _jobs_collection()
    if coll is not None:
        try:
            expires_at = datetime.now(timezone.utc) + timedelta(seconds=_MESSAGE_JOBS_TTL_SECONDS)
            coll.update_one(
                {"job_id": job_id},
                {"$set": {**doc, "job_id": job_id, "expires_at": expires_at}},
                upsert=True,
            )
        except Exception:
            pass


def _load_bg_job(job_id: str) -> dict | None:
    coll = _jobs_collection()
    if coll is not None:
        try:
            doc = coll.find_one({"job_id": job_id}, {"_id": 0})
            if doc:
                return doc
        except Exception:
            pass
    return _MESSAGE_JOBS.get(job_id)


def _prune_message_jobs():
    cutoff = _time_jobs.time() - _MESSAGE_JOBS_TTL_SECONDS
    stale = [k for k, v in _MESSAGE_JOBS.items() if v.get("status") != "processing" and v.get("updated", 0) < cutoff]
    for k in stale:
        _MESSAGE_JOBS.pop(k, None)


@router.post("/message")
async def send_agent_message(
    request: AgentMessageRequest,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    _prune_message_jobs()
    try:
        import re as _re_norm
        if _re_norm.match(
            r"^\s*improve\s+(?:all\s+)?issues\s+for\s+(?:the\s+)?(?:first\s+|next\s+)?\d+\s+incomplete\s+products?\W*$",
            request.message or "",
            _re_norm.I,
        ):
            request.message = "Improve all issues for all incomplete products"
    except Exception:
        pass
    return await _run_with_background_fallback(
        _send_agent_message_impl(request, context),
        context.shop_domain,
        request.conversation_id,
    )


@router.get("/message-jobs/{job_id}")
async def get_agent_message_job(
    job_id: str,
    context: StoreContext = Depends(require_store_context("catalog:read", allow_legacy_fallback=True)),
):
    job = _load_bg_job(job_id)
    if not job or job.get("shop_domain") != context.shop_domain:
        raise _HTTPException_jobs(
            status_code=404,
            detail="This background job was not found (the backend may have restarted). Refresh to see saved results.",
        )
    out = {"status": job["status"], "job_id": job_id}
    if job["status"] == "completed":
        out["result"] = job.get("result")
    elif job["status"] == "failed":
        out["error"] = job.get("error")
        out["http_status"] = job.get("http_status")
    return out


async def _run_with_background_fallback(coro, shop_domain, conversation_id=None):
    """Run a slow bulk request; if it takes too long, continue in background and return a job id."""
    _prune_message_jobs()
    task = _asyncio_jobs.ensure_future(coro)
    try:
        return await _asyncio_jobs.wait_for(_asyncio_jobs.shield(task), timeout=_MESSAGE_INLINE_WAIT_SECONDS)
    except _asyncio_jobs.TimeoutError:
        pass

    job_id = _uuid_jobs.uuid4().hex
    job = {
        "status": "processing",
        "shop_domain": shop_domain,
        "created": _time_jobs.time(),
        "updated": _time_jobs.time(),
    }
    _save_bg_job(job_id, job)

    def _on_done(t):
        job["updated"] = _time_jobs.time()
        try:
            job["result"] = _jsonable_jobs(t.result())
            job["status"] = "completed"
        except _HTTPException_jobs as exc:
            job["status"] = "failed"
            job["http_status"] = exc.status_code
            job["error"] = str(exc.detail)
        except BaseException as exc:
            job["status"] = "failed"
            job["error"] = str(exc) or "The agent stopped before finishing. Please try again."
            logger.exception("Background agent batch job failed")
        _save_bg_job(job_id, job)

    task.add_done_callback(_on_done)
    return {
        "status": "processing",
        "job_id": job_id,
        "conversation_id": conversation_id,
        "message": "Working on it in the background.",
    }


async def _send_agent_message_impl(
    request: AgentMessageRequest,
    context: StoreContext,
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
        agent_res = await _call_async(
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
        replace_pid = getattr(request, "replace_proposal_id", None)
        if replace_pid and isinstance(agent_res, dict):
            try:
                from bson import ObjectId
                from datetime import datetime, timezone
                from app.db.mongodb import proposal_collection
                from app.schemas.shopify_connection import normalize_shop_domain

                norm_store = normalize_shop_domain(shop_domain) if shop_domain else settings.SHOPIFY_STORE_DOMAIN
                new_props = ((agent_res.get("result") or {}).get("proposals") or [])
                if ObjectId.is_valid(str(replace_pid)) and new_props and isinstance(new_props[0], dict):
                    np = new_props[0]
                    created_pid = str(np.get("proposal_id") or "")
                    existing_doc = proposal_collection.find_one({"_id": ObjectId(str(replace_pid)), "store": norm_store})
                    if existing_doc:
                        next_ver = int(existing_doc.get("proposal_version") or 1) + 1
                        patch = {
                            "proposed_updates": np.get("proposed_updates") or existing_doc.get("proposed_updates") or {},
                            "before_and_after": np.get("before_and_after") or existing_doc.get("before_and_after") or {},
                            "field_reasons": np.get("field_reasons") or existing_doc.get("field_reasons") or {},
                            "seo_metadata": np.get("seo_metadata") or existing_doc.get("seo_metadata") or {},
                            "keyword_research": np.get("keyword_research") or existing_doc.get("keyword_research") or {},
                            "current_values": np.get("current_values") or existing_doc.get("current_values") or {},
                            "proposal_version": next_ver,
                            "updated_at": datetime.now(timezone.utc),
                        }
                        proposal_collection.update_one({"_id": existing_doc["_id"]}, {"$set": patch})
                        from app.db.mongodb import database
                        orig_task_id = existing_doc.get("task_id")
                        if orig_task_id and ObjectId.is_valid(str(orig_task_id)):
                            t_doc = database["agent_tasks"].find_one({"_id": ObjectId(str(orig_task_id))})
                            if t_doc and isinstance((t_doc.get("result") or {}).get("proposals"), list):
                                updated_t_props = [
                                    {**tp, **patch, "proposal_id": str(replace_pid)}
                                    if str(tp.get("proposal_id") or tp.get("_id") or "") == str(replace_pid)
                                    else tp
                                    for tp in t_doc["result"]["proposals"]
                                ]
                                database["agent_tasks"].update_one(
                                    {"_id": t_doc["_id"]},
                                    {"$set": {"result.proposals": updated_t_props, "updated_at": datetime.now(timezone.utc)}},
                                )
                        orig_job_id = existing_doc.get("job_id")
                        if orig_job_id and ObjectId.is_valid(str(orig_job_id)):
                            j_doc = database["bulk_jobs"].find_one({"_id": ObjectId(str(orig_job_id))})
                            if j_doc and isinstance(j_doc.get("proposals"), list):
                                updated_j_props = [
                                    {**jp, **patch, "proposal_id": str(replace_pid)}
                                    if str(jp.get("proposal_id") or jp.get("_id") or "") == str(replace_pid)
                                    else jp
                                    for jp in j_doc["proposals"]
                                ]
                                database["bulk_jobs"].update_one(
                                    {"_id": j_doc["_id"]},
                                    {"$set": {"proposals": updated_j_props, "updated_at": datetime.now(timezone.utc)}},
                                )
                        if orig_task_id and existing_doc.get("conversation_id"):
                            m_doc = database["agent_messages"].find_one(
                                {"conversation_id": existing_doc["conversation_id"], "task_id": str(orig_task_id), "role": "agent", "data.proposals.0": {"$exists": True}},
                                sort=[("created_at", 1)],
                            )
                            if m_doc and isinstance((m_doc.get("data") or {}).get("proposals"), list):
                                updated_m_props = [
                                    {**mp, **patch, "proposal_id": str(replace_pid)}
                                    if str(mp.get("proposal_id") or mp.get("_id") or "") == str(replace_pid)
                                    else mp
                                    for mp in m_doc["data"]["proposals"]
                                ]
                                database["agent_messages"].update_one(
                                    {"_id": m_doc["_id"]},
                                    {"$set": {"data.proposals": updated_m_props}},
                                )
                        if created_pid and created_pid != str(replace_pid) and ObjectId.is_valid(created_pid):
                            proposal_collection.delete_one({"_id": ObjectId(created_pid), "store": norm_store, "approval_status": "pending"})
                        np["proposal_id"] = str(replace_pid)
                        np["proposal_version"] = next_ver
                        if "current_proposal_id" in (agent_res.get("result") or {}):
                            agent_res["result"]["current_proposal_id"] = str(replace_pid)
            except Exception as _rep_exc:
                logger.warning("In-place proposal replacement failed for %s: %s", replace_pid, _rep_exc)
        return agent_res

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
    return await _run_with_background_fallback(
        _confirm_agent_task_impl(request=request, context=context),
        context.shop_domain,
        getattr(request, "task_id", None),
    )


async def _confirm_agent_task_impl(
    request: AgentConfirmationRequest,
    context: StoreContext,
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
    return await _run_with_background_fallback(
        _next_bulk_batch_impl(request=request, context=context),
        context.shop_domain,
        getattr(request, "conversation_id", None),
    )


async def _next_bulk_batch_impl(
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
    if context.application_id and job_doc.get("application_id") and str(job_doc.get("application_id")) != str(context.application_id):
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
        seo_mode=getattr(request, "seo_mode", None),
    )

    if batch_res.get("already_in_flight"):
        raise HTTPException(status_code=409, detail="A batch is already being generated for this job. Please wait.")
    if batch_res.get("gated"):
        raise HTTPException(
            status_code=409,
            detail=batch_res.get("gate_reason") or "Current batch must be approved, applied, and verified in Shopify before continuing to the next 10 products.",
        )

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

    progress_counts = BulkJobService.compute_progress_counts(job, existing_proposals)
    remaining = progress_counts["still_to_generate"]
    batch_num = job.get("batch_number", task_result.get("batch_number", 1))
    inspected_count = len(new_batch_proposals)
    if remaining > 0:
        batch_msg = (
            f"Batch {batch_num}: {inspected_count} inspected / {remaining} remaining "
            f"(Applied: {progress_counts['applied']}, Awaiting approval: {progress_counts['awaiting_approval']}, Failed: {progress_counts['failed']})."
        )
    else:
        batch_msg = (
            f"All eligible products have been processed ({inspected_count} inspected in final batch; "
            f"Applied: {progress_counts['applied']}, Awaiting approval: {progress_counts['awaiting_approval']}, Failed: {progress_counts['failed']})."
        )

    batch_gate = batch_res.get("batch_gate") or BulkJobService.compute_batch_gate_state(job, existing_proposals)
    new_status = "completed" if (is_image_job and remaining == 0) else "awaiting_proposal_approval"
    new_result = {
        **task_result,
        "job_id": job_id,
        "message": batch_msg,
        "proposals": existing_proposals,
        "batch_number": batch_num,
        "batch_size": job.get("batch_size", 10),
        "batches": job.get("batches", task_result.get("batches", [])),
        "product_tracking": job.get("product_tracking", task_result.get("product_tracking", {})),
        "products_inspected": inspected_count,
        "total_selected": total_candidates,
        "remaining_products": remaining,
        "is_incomplete": remaining > 0,
        "proposals_prepared": prep_count,
        "progress_counts": progress_counts,
        "batch_gate": batch_gate,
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


@router.post("/retry-batch")
async def retry_bulk_batch(
    request: AgentNextBatchRequest,
    context: StoreContext = Depends(require_store_context("catalog:write", allow_legacy_fallback=True)),
):
    return await _run_with_background_fallback(
        _retry_bulk_batch_impl(request=request, context=context),
        context.shop_domain,
        getattr(request, "conversation_id", None),
    )


async def _retry_bulk_batch_impl(
    request: AgentNextBatchRequest,
    context: StoreContext = Depends(require_store_context("catalog:write", allow_legacy_fallback=True)),
):
    """Retry only failed products and failed fields for an existing bulk job, isolated to the active store."""
    from bson import ObjectId
    from app.db.mongodb import database
    from app.schemas.shopify_connection import normalize_shop_domain
    from app.services.bulk_job_service import BulkJobService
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
    if context.application_id and job_doc.get("application_id") and str(job_doc.get("application_id")) != str(context.application_id):
        raise HTTPException(status_code=404, detail="Bulk job not found for this store.")

    job_id = str(job_doc["_id"])
    resolved_task_id = request.task_id or job_doc.get("task_id")
    from app.key_usage.linking import bind_origin
    bind_origin(resolved_task_id, resolved_store)
    task_doc = get_task(resolved_task_id, application_id=context.application_id, shop_domain=resolved_store) if resolved_task_id else None
    task_result = (task_doc or {}).get("result") or {}
    conv_id = request.conversation_id or (task_doc or {}).get("conversation_id") or job_doc.get("conversation_id")

    def _bound_create_proposal(pid, **kwargs):
        return create_shopify_facts_proposal_for_task(
            pid,
            application_id=kwargs.pop("application_id", context.application_id or job_doc.get("application_id")),
            shop_domain=kwargs.pop("shop_domain", resolved_store),
            shopify_client=kwargs.pop("shopify_client", context.shopify_client),
            **kwargs,
        )

    retry_res = await BulkJobService.retry_failed_items(
        job_id,
        create_proposal_fn=_bound_create_proposal,
        shopify_client=context.shopify_client,
        message="Retry failed items",
    )

    job = retry_res.get("job") or job_doc
    updated_proposals = list(job.get("proposals") or task_result.get("proposals") or [])
    still_failed = retry_res.get("still_failed_ids") or []
    retried_count = int(retry_res.get("retried_count") or 0)
    batch_gate = retry_res.get("batch_gate") or BulkJobService.compute_batch_gate_state(job, updated_proposals)
    progress_counts = retry_res.get("counts") or BulkJobService.compute_progress_counts(job, updated_proposals)

    if retried_count == 0:
        retry_msg = "No failed items required retrying."
    elif still_failed:
        retry_msg = f"Retried {retried_count} failed product(s); {len(still_failed)} still require attention."
    else:
        retry_msg = f"Retried {retried_count} failed product(s) successfully."

    has_pending = any(
        isinstance(p, dict) and str(p.get("approval_status") or "").lower() == "pending"
        for p in updated_proposals
    )
    remaining = int(batch_gate.get("remaining_products") or 0)
    is_gate_completed = batch_gate.get("batch_state") == "completed"
    new_status = "completed" if (is_gate_completed and not has_pending and remaining == 0 and not still_failed) else "awaiting_proposal_approval"
    new_result = {
        **task_result,
        "job_id": job_id,
        "message": retry_msg,
        "proposals": updated_proposals,
        "failed_product_ids": still_failed,
        "still_failed_ids": still_failed,
        "retried_count": retried_count,
        "products_failed": len(still_failed),
        "product_tracking": job.get("product_tracking", task_result.get("product_tracking", {})),
        "batch_gate": batch_gate,
        "progress_counts": progress_counts,
        "approval_required": has_pending,
    }

    if resolved_task_id:
        try:
            update_task(resolved_task_id, new_status, new_result)
        except Exception as exc:
            logger.warning("Could not update task %s after retry: %s", resolved_task_id, exc)

    if conv_id and resolved_task_id:
        try:
            review_msg = message_collection.find_one(
                {"conversation_id": conv_id, "task_id": resolved_task_id, "role": "agent", "data.proposals.0": {"$exists": True}},
                sort=[("created_at", 1)],
            )
            if review_msg:
                message_collection.update_one(
                    {"_id": review_msg["_id"]},
                    {"$set": {"content": retry_msg, "data": new_result}},
                )
        except Exception as exc:
            logger.warning("Could not update agent message for task %s after retry: %s", resolved_task_id, exc)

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

        msgs = _call(
            get_conversation_messages_fn,
            **kwargs,
        )
        try:
            from bson import ObjectId
            from app.db.mongodb import proposal_collection
            from app.schemas.shopify_connection import normalize_shop_domain

            norm_store = normalize_shop_domain(context.shop_domain) if context.shop_domain else settings.SHOPIFY_STORE_DOMAIN
            all_oids = []
            for m in msgs or []:
                for p in ((m.get("data") or {}).get("proposals") or []):
                    pid = str((p or {}).get("proposal_id") or (p or {}).get("_id") or "")
                    if ObjectId.is_valid(pid):
                        all_oids.append(ObjectId(pid))
            if all_oids:
                live_docs = {
                    str(d["_id"]): d
                    for d in proposal_collection.find(
                        {"_id": {"$in": all_oids}, "store": norm_store},
                        {"approval_status": 1, "lifecycle_status": 1, "status": 1, "verified": 1, "failed_fields": 1, "error": 1},
                    )
                }
                for m in msgs or []:
                    data = m.get("data")
                    if isinstance(data, dict) and isinstance(data.get("proposals"), list):
                        for p in data["proposals"]:
                            if not isinstance(p, dict):
                                continue
                            pid = str(p.get("proposal_id") or p.get("_id") or "")
                            live = live_docs.get(pid)
                            if live:
                                for k in ("approval_status", "lifecycle_status", "status", "verified", "failed_fields", "error"):
                                    if k in live and live[k] is not None:
                                        p[k] = live[k]
        except Exception:
            pass
        return {
            "conversation_id": conversation_id,
            "messages": msgs,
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


@router.get("/approved-summary")
async def get_approved_summary(
    context: StoreContext = Depends(require_store_context("tasks:read", allow_legacy_fallback=True)),
):
    """Return a live Approved Changes Summary for the authenticated store without mutating history."""
    from app.agent.approval_history import build_approved_changes_payload
    from app.db.mongodb import proposal_collection
    from app.schemas.shopify_connection import normalize_shop_domain

    resolved_store = normalize_shop_domain(context.shop_domain) if context.shop_domain else settings.SHOPIFY_STORE_DOMAIN
    return build_approved_changes_payload(
        proposal_collection,
        store=resolved_store,
        application_id=context.application_id,
    )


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
