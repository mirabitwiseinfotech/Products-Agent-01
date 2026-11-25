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
    get_chat_symbol,
)
from app.schemas.agent import (
    AgentConfirmationRequest,
    AgentMessageRequest,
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
