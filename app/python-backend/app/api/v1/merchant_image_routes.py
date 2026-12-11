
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
    generate_and_store_product_image,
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
    require_empty_product: bool = False
    alt_text: str | None = None


class GenerateImageRequest(BaseModel):
    prompt: str
    product_id: str
    product_title: str | None = None


@router.post("/generate")
async def generate_merchant_product_image(
    payload: GenerateImageRequest,
    context: StoreContext = Depends(tasks_confirm_context),
):
    """Generate a product image using Cloudflare FLUX and store it in MongoDB GridFS."""
    if not context.shop_domain:
        raise HTTPException(
            status_code=403,
            detail="No authenticated Shopify store is available.",
        )

    try:
        result = await generate_and_store_product_image(
            prompt=payload.prompt,
            store_id=context.shop_domain,
            product_id=payload.product_id,
        )
        image_id = result["file_id"]
        return {
            "success": True,
            "image_id": image_id,
            "image_url": f"/api/v1/merchant-images/{image_id}",
            "product_id": result["product_id"],
            "product_title": payload.product_title or "Product",
            "status": result.get("status", "generated_pending_merchant_approval"),
            "shopify_uploaded": False,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except Exception as exc:
        logger.exception("Product image generation failed.")
        raise HTTPException(
            status_code=502,
            detail=str(exc) or "Could not generate product image.",
        ) from None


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
            alt_text_override=payload.alt_text,
            require_empty_product=payload.require_empty_product,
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
        status_code = 409 if "already in progress" in msg.lower() or "now has other images" in msg.lower() else 502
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
