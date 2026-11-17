
import logging

from fastapi import APIRouter, HTTPException
from pymongo.errors import PyMongoError

from app.agent.catalog.issue_report import build_issue_report
from app.agent.confirmation import confirm_merchant_task
from app.agent.intent_router import classify_message
from app.agent.orchestrator import run_merchant_agent
from app.agent.service import research_product_evidence
from app.agent.task_manager import (
    create_conversation,
    create_task,
    get_conversation_messages,
    save_message,
    update_task,
    validate_conversation,
)
from app.agent.tools import audit_catalog_tool
from app.shopify.client import ShopifyProductScanError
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


# --------------------------------------------------
# SIMPLE CONVERSATION MESSAGE
# --------------------------------------------------

def _save_simple_chat_message(
    conversation_id: str,
    role: str,
    message: str,
):
    save_message(
        task_id=None,
        role=role,
        content=message,
        conversation_id=conversation_id,
    )


# --------------------------------------------------
# CATALOG ISSUE COUNT AND LIST
# --------------------------------------------------

async def _answer_catalog_issue_request(
    message: str,
    conversation_id: str,
    intent: str,
):
    """Answer catalog issue requests using a fresh, paginated Shopify scan."""

    plan = {
        "task_type": intent,
        "scope": "all_products",
        "product_id": None,
        "goals": ["Inspect live Shopify product readiness and issues"],
        "requires_research": False,
        "requires_merchant_approval": False,
    }

    task_id = create_task(
        merchant_message=message,
        plan=plan,
        conversation_id=conversation_id,
    )

    save_message(
        task_id,
        "merchant",
        message,
        conversation_id=conversation_id,
    )

    update_task(task_id, "auditing")

    def save_scan_progress(progress):
        update_task(
            task_id,
            "auditing",
            {
                "task_type": intent,
                "message": "Scanning live Shopify products.",
                "scan_progress": progress,
                "shopify_updated": False,
            },
        )

    try:
        report = await audit_catalog_tool(
            progress_callback=save_scan_progress,
        )
        if not isinstance(report.get("results"), list):
            raise ValueError(
                "The live Shopify scan did not return product rows."
            )

        result = build_issue_report(
            report,
            intent,
            message,
        )
        result["audit_id"] = report.get("audit_id")
        reply = result["message"]

        update_task(
            task_id,
            "completed",
            result,
        )

        response_status = (
            "completed"
            if result["scan_complete"]
            else "partial"
        )

    except PyMongoError:
        logger.exception("Catalog audit report could not be saved to MongoDB")
        reply = (
            "The live Shopify scan could not be saved to MongoDB, so no "
            "complete count or product list is available."
        )
        result = {
            "task_type": intent,
            "message": reply,
            "error_code": "catalog_audit_persistence_failed",
            "shopify_updated": False,
        }
        update_task(
            task_id,
            "failed",
            result,
        )
        response_status = "failed"

    except (RuntimeError, ValueError, ShopifyProductScanError):
        logger.exception("Catalog issue request failed")
        reply = (
            "I couldn't complete the live Shopify catalog request. "
            "No complete count or product list is available; check the "
            "backend logs and try again."
        )
        result = {
            "task_type": intent,
            "message": reply,
            "error_code": "catalog_scan_unavailable",
            "shopify_updated": False,
        }
        update_task(
            task_id,
            "failed",
            result,
        )
        response_status = "failed"

    save_message(
        task_id,
        "agent",
        reply,
        conversation_id=conversation_id,
    )

    return {
        "task_id": task_id,
        "conversation_id": conversation_id,
        "status": response_status,
        "plan": plan,
        "result": result,
    }


async def _answer_catalog_count(message: str, conversation_id: str):
    """Backward-compatible catalog count handler."""
    return await _answer_catalog_issue_request(
        message,
        conversation_id,
        "catalog_issue_count",
    )


# --------------------------------------------------
# SEND AGENT MESSAGE
# --------------------------------------------------

@router.post("/message")
async def send_agent_message(request: AgentMessageRequest):

    try:

        # Resolve persistent conversation.

        if request.conversation_id:

            validate_conversation(
                request.conversation_id
            )

            conversation_id = request.conversation_id

        else:

            conversation_id = create_conversation()

        # Classify high-confidence intents before AI planning.

        intent = classify_message(request.message)

        # ----------------------------------------------
        # GREETING
        # ----------------------------------------------

        if intent == "greeting":

            _save_simple_chat_message(
                conversation_id,
                "merchant",
                request.message,
            )

            reply = "Hi! What would you like to work on today?"

            _save_simple_chat_message(
                conversation_id,
                "agent",
                reply,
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

        # ----------------------------------------------
        # PRODUCT COUNT QUESTION
        # ----------------------------------------------

        if intent in {
            "catalog_issue_count",
            "catalog_issue_list",
            "catalog_issue_filter",
        }:
            return await _answer_catalog_issue_request(
                request.message,
                conversation_id,
                intent,
            )

        # ----------------------------------------------
        # UNSUPPORTED MUTATION
        # ----------------------------------------------

        if intent == "unsupported_mutation":

            _save_simple_chat_message(
                conversation_id,
                "merchant",
                request.message,
            )

            reply = (
                "I can review product prices, SKUs, barcodes "
                "and inventory, but I don't change those fields. "
                "I can still identify product readiness issues "
                "and suggest safe content improvements."
            )

            _save_simple_chat_message(
                conversation_id,
                "agent",
                reply,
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

        # ----------------------------------------------
        # NORMAL AGENT WORKFLOW
        # ----------------------------------------------

        return await run_merchant_agent(
            request.message,
            conversation_id=conversation_id,
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )

    except Exception:

        logger.exception("Agent message processing failed")

        raise HTTPException(
            status_code=500,
            detail=(
                "Agent message processing failed. "
                "Check the backend logs for details."
            ),
        )


# --------------------------------------------------
# MERCHANT CONFIRMATION
# --------------------------------------------------

@router.post("/confirm")
async def confirm_agent_task(
    request: AgentConfirmationRequest,
):

    try:

        return await confirm_merchant_task(
            task_id=request.task_id,
            approved=request.approved,
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )

    except Exception:

        logger.exception("Agent confirmation failed")

        raise HTTPException(
            status_code=500,
            detail=(
                "Confirmation could not be processed. "
                "Check the backend logs for details."
            ),
        )


# --------------------------------------------------
# PRODUCT RESEARCH TEST
# --------------------------------------------------

@router.post("/research-test")
async def test_product_research(
    request: ResearchTestRequest,
):

    try:

        return await research_product_evidence(
            request.product_id
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc),
        )

    except Exception:

        logger.exception("Product research test failed")

        raise HTTPException(
            status_code=500,
            detail=(
                "Product research failed. "
                "Check the backend logs for details."
            ),
        )


# --------------------------------------------------
# CONVERSATION HISTORY
# --------------------------------------------------

@router.get("/conversations/{conversation_id}/messages")
async def read_conversation_messages(
    conversation_id: str,
    limit: int = 20,
):

    try:

        return {
            "conversation_id": conversation_id,
            "messages": get_conversation_messages(
                conversation_id,
                limit=limit,
            ),
        }

    except ValueError as exc:

        raise HTTPException(
            status_code=404,
            detail=str(exc),
        )

    except Exception:

        logger.exception(
            "Conversation history could not be loaded"
        )

        raise HTTPException(
            status_code=500,
            detail="Conversation history could not be loaded.",
        )
