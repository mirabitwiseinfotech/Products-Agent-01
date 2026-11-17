
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException

from app.integrations.connection_manager import require_connection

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

from app.agent.task_manager import task_collection, transition_task
from app.core.config import settings
from app.db.mongodb import check_mongodb
from app.agent.orchestrator import run_merchant_agent
from app.schemas.agent import ChatRequest, ProposalActionRequest, ProposalRequest


router = APIRouter(
    prefix="/agent",
    tags=["Commerce Readiness Agent"],
)


def _validate_proposal_action(proposal_id: str, request):
    if request is None:
        return {}
    proposal = get_proposal_record(proposal_id)
    if proposal.get("product_id") != request.product_id:
        raise ValueError("Proposal product does not match this action.")
    if proposal.get("proposal_version", 1) != request.proposal_version:
        raise ValueError("Proposal version changed; refresh before acting.")
    if proposal.get("proposed_updates") != request.approved_fields:
        raise ValueError("Approved fields changed; refresh before acting.")
    if proposal.get("task_id") and proposal["task_id"] != request.task_id:
        raise ValueError("Proposal task does not match this action.")

    try:
        task_object_id = ObjectId(request.task_id)
    except (InvalidId, TypeError) as exc:
        raise ValueError("Invalid proposal task ID.") from exc
    task = task_collection.find_one({
        "_id": task_object_id,
        "store": settings.SHOPIFY_STORE_DOMAIN,
        "result.current_proposal_id": proposal_id,
    })
    if not task:
        raise ValueError("Proposal task does not reference this proposal.")
    task_result = task.get("result") or {}
    task_proposal = next(
        (
            item for item in task_result.get("proposals") or []
            if isinstance(item, dict)
            and item.get("proposal_id") == proposal_id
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
        "task_id": request.task_id,
        "product_id": request.product_id,
        "proposal_version": request.proposal_version,
        "approved_fields": request.approved_fields,
    }


def _sync_proposal_task(
    proposal_id: str,
    approval_result: dict,
    task_id: str | None = None,
):
    query = {
        "store": settings.SHOPIFY_STORE_DOMAIN,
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
async def test_shopify(application: dict = Depends(require_connection("catalog:read"))):
    try:
        shop = await shopify_client.test_connection()

        return {
            "connected": True,
            "shop": shop,
        }

    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=str(exc),
        )


@router.post("/audit")
async def audit_store_products(application: dict = Depends(require_connection("audit:read"))):
    try:
        return await run_product_audit()

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        )

@router.post("/chat")
async def chat_with_agent(
    request: ChatRequest,
    application: dict = Depends(require_connection("catalog:read")),
):
    try:
        return await run_merchant_agent(
            request.message,
            conversation_id=request.conversation_id,
            application_id=application["application_id"],
        )

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=str(exc),
        )


@router.get("/products/{product_id}/readiness")
async def product_readiness(product_id: str, application: dict = Depends(require_connection("catalog:read"))):
    try:
        return await get_product_readiness(product_id)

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
async def product_suggestions(product_id: str, application: dict = Depends(require_connection("catalog:read"))):
    try:
        return await get_product_suggestions(product_id)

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
async def create_proposal(request: ProposalRequest, application: dict = Depends(require_connection("proposals:write"))):
    try:
        return await create_description_proposal(
            request.product_id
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


@router.get("/proposals/{proposal_id}")
async def read_proposal(proposal_id: str, application: dict = Depends(require_connection("proposals:read"))):
    try:
        proposal = get_proposal_record(proposal_id)
        _sync_proposal_task(
            proposal_id,
            proposal,
            task_id=proposal.get("task_id"),
        )
        return {"proposal": proposal}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/proposals/{proposal_id}/approve")
async def approve_proposal(
    proposal_id: str,
    request: ProposalActionRequest | None = None,
    application: dict = Depends(require_connection("proposals:write")),
):
    try:
        context = _validate_proposal_action(proposal_id, request)
        if context:
            result = await approve_description_proposal_bound(
                proposal_id,
                **context,
            )
        else:
            result = await approve_description_proposal(proposal_id)
        _sync_proposal_task(
            proposal_id,
            result,
            task_id=context.get("task_id"),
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
    application: dict = Depends(require_connection("proposals:write")),
):
    try:
        context = _validate_proposal_action(proposal_id, request)
        if context:
            result = reject_description_proposal_bound(
                proposal_id,
                **context,
            )
        else:
            result = reject_description_proposal(proposal_id)
        _sync_proposal_task(
            proposal_id,
            result,
            task_id=context.get("task_id"),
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
    application: dict = Depends(require_connection("proposals:read")),
):
    """
    Read Shopify after an uncertain update. This endpoint never retries
    the mutation; it only reconciles the proposal against current values.
    """
    try:
        context = _validate_proposal_action(proposal_id, request)
        if context:
            result = await verify_proposal_update_bound(
                proposal_id,
                **context,
            )
        else:
            result = await verify_proposal_update(proposal_id)
        _sync_proposal_task(
            proposal_id,
            result,
            task_id=context.get("task_id"),
        )
        return result
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
