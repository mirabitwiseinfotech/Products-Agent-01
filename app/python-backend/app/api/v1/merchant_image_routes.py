
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from app.api.v1.agent_chat_dependencies import (
    StoreContext,
    require_store_context,
    tasks_confirm_context,
)
from app.services.merchant_image_generator.mongodb_storage import (
    get_product_image,
)
from app.services.merchant_image_generator.service import (
    approve_and_apply_product_image,
    reject_generated_product_image,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/merchant-images",
    tags=["Merchant Generated Images"],
)


@router.get("/{image_id}")
async def get_merchant_generated_image(
    image_id: str,
    context: StoreContext = Depends(
        require_store_context(
            "catalog:read",
            allow_legacy_fallback=True,
        )
    ),
):
    """
    Return a generated image belonging to the authenticated Shopify store.
    """

    if not context.shop_domain:
        raise HTTPException(
            status_code=403,
            detail="No authenticated Shopify store is available.",
        )

    try:
        image_bytes, metadata = await __import__(
            "starlette.concurrency",
            fromlist=["run_in_threadpool"],
        ).run_in_threadpool(
            get_product_image,
            image_id,
            context.shop_domain,
        )

    except ValueError:
        raise HTTPException(
            status_code=404,
            detail="Generated image not found.",
        ) from None

    except PermissionError:
        raise HTTPException(
            status_code=404,
            detail="Generated image not found.",
        ) from None

    except Exception:
        logger.exception("Generated image retrieval failed.")
        raise HTTPException(
            status_code=500,
            detail="Could not retrieve generated image.",
        ) from None

    return Response(
        content=image_bytes,
        media_type=metadata.get("content_type", "image/jpeg"),
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


class ImageDecisionRequest(BaseModel):
    product_id: str


@router.post("/{image_id}/approve")
async def approve_merchant_generated_image(
    image_id: str,
    payload: ImageDecisionRequest,
    context: StoreContext = Depends(tasks_confirm_context),
):
    """Approve a generated image, upload it to Shopify, set as featured, and verify."""
    if not context.shop_domain or not context.shopify_client:
        raise HTTPException(
            status_code=403,
            detail="No authenticated Shopify store is available.",
        )

    try:
        return await approve_and_apply_product_image(
            image_id=image_id,
            product_id=payload.product_id,
            store_id=context.shop_domain,
            shopify_client=context.shopify_client,
        )
    except PermissionError:
        raise HTTPException(
            status_code=404,
            detail="Generated image not found.",
        ) from None
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from None
    except RuntimeError as exc:
        msg = str(exc)
        status_code = 409 if "already in progress" in msg.lower() else 502
        raise HTTPException(status_code=status_code, detail=msg) from None
    except Exception:
        logger.exception("Generated image approval failed.")
        raise HTTPException(
            status_code=500,
            detail="Could not apply generated image to Shopify.",
        ) from None


@router.post("/{image_id}/reject")
async def reject_merchant_generated_image(
    image_id: str,
    payload: ImageDecisionRequest,
    context: StoreContext = Depends(tasks_confirm_context),
):
    """Reject a generated image without uploading or modifying Shopify."""
    if not context.shop_domain:
        raise HTTPException(
            status_code=403,
            detail="No authenticated Shopify store is available.",
        )

    try:
        return await reject_generated_product_image(
            image_id=image_id,
            product_id=payload.product_id,
            store_id=context.shop_domain,
        )
    except PermissionError:
        raise HTTPException(
            status_code=404,
            detail="Generated image not found.",
        ) from None
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc),
        ) from None
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except Exception:
        logger.exception("Generated image rejection failed.")
        raise HTTPException(
            status_code=500,
            detail="Could not reject generated image.",
        ) from None
