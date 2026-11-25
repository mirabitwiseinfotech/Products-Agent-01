"""
Dedicated Product Image Improvement Workflow Module (Prompt-Only).

Flow:
Merchant request: "Improve image for [product]"
→ Identify Shopify product dynamically from live catalog
→ Retrieve current product media and verified details
→ Analyze missing or weak images (vision/heuristic)
→ Generate professional commercial e-commerce image prompt using existing AI text provider
→ Create dedicated prompt proposal (read-only: NO automatic image generation or upload)
→ Return prompt and Shopify image state to frontend
→ Merchant copies prompt, generates externally, and uploads manually to Shopify
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings
from app.schemas.shopify_connection import normalize_shop_domain
from app.services.image_generator_service import ImageService
from app.services.image_prompt_builder import generate_ai_image_prompt

logger = logging.getLogger(__name__)


async def create_dedicated_image_proposal(
    product_id: str,
    *,
    shopify_client: Any,
    proposal_collection: Any,
    task_id: str | None = None,
    conversation_id: str | None = None,
    application_id: str | None = None,
    shop_domain: str | None = None,
    message: str | None = None,
    product_data: dict[str, Any] | None = None,
    generate_new: bool = True,
    custom_prompt: str | None = None,
) -> dict[str, Any]:
    """
    Executes live image analysis, prompt construction using AI text provider, and prompt proposal creation.
    Strictly read-only: does NOT generate images via API, does NOT mutate Shopify media.
    """
    # 1. Fetch live product data dynamically
    product = product_data
    if not product or not product.get("id"):
        product = await shopify_client.get_product_by_id(product_id)

    title = product.get("title") or "Product"
    resolved_store = (
        normalize_shop_domain(shop_domain)
        if shop_domain
        else (getattr(shopify_client, "shop_domain", None) or settings.SHOPIFY_STORE_DOMAIN)
    )

    clean_pid = str(product.get("id", "")).rstrip("/").split("/")[-1]
    admin_url = f"https://{resolved_store}/admin/products/{clean_pid}" if resolved_store and clean_pid else None

    # 2. Extract genuine existing Shopify images
    images_node = (product.get("images") or {}).get("nodes", [])
    featured_img = product.get("featuredImage") or {}
    existing_urls = []
    if featured_img.get("url"):
        existing_urls.append(featured_img["url"])
    for node in images_node:
        u = node.get("url") if isinstance(node, dict) else None
        if u and u not in existing_urls:
            existing_urls.append(u)

    is_missing = len(existing_urls) == 0

    # 3. Analyze existing images (Vision model or heuristic inspection)
    analysis = await ImageService.analyze_existing_images_vision(product, existing_urls)

    # 4. Generate dynamic, product-specific prompt using AI text provider
    prompt_res = await generate_ai_image_prompt(
        product,
        merchant_preferences=message,
        image_analysis=analysis,
        variation_seed=custom_prompt,
    )
    effective_prompt = prompt_res["prompt"]
    alt_text = prompt_res["alt_text"]
    negative_prompt = prompt_res.get("negative_prompt", "")

    # 5. Build strictly read-only values (NO Shopify mutations proposed)
    current_values = {
        "media": {
            "urls": existing_urls,
            "featured_image": featured_img.get("url") or (existing_urls[0] if existing_urls else ""),
            "count": len(existing_urls),
            "is_missing": is_missing,
        }
    }

    image_status = "missing" if is_missing else ("weak" if analysis.get("is_weak") else "good")

    proposal_doc = {
        "product_id": product["id"],
        "product_title": title,
        "store": resolved_store,
        "application_id": application_id,
        "task_id": task_id,
        "conversation_id": conversation_id,
        "improvement_type": "image",
        "target_fields": ["media"],
        "current_values": current_values,
        "proposed_updates": {},  # Strict read-only: no Shopify mutation
        "before_and_after": {
            "media": {
                "before": {
                    "url": featured_img.get("url") or (existing_urls[0] if existing_urls else ""),
                    "status": image_status,
                    "altText": featured_img.get("altText") or "",
                },
                "prompt": effective_prompt,
            }
        },
        "generation_prompt": effective_prompt,
        "prompt": effective_prompt,
        "negative_prompt": negative_prompt,
        "alt_text": alt_text,
        "image_status": image_status,
        "prompt_status": "Prompt Generated",
        "status": "prompt_generated",
        "approval_status": "prompt_generated",
        "lifecycle_status": "prompt_generated",
        "is_read_only": True,
        "shopify_admin_url": admin_url,
        "current_image_urls": existing_urls,
        "image_analysis": analysis,
        "field_reasons": {
            "media": (
                "AI prompt crafted for missing product photography."
                if is_missing
                else f"AI prompt crafted for commercial catalog hero shot: {analysis.get('weakness_reason', 'commercial hero shot')}."
            )
        },
        "explanations": [
            f"Catalog media evaluation: {'0 images found (Missing Image)' if is_missing else f'{len(existing_urls)} image(s) analyzed'}.",
            "Generated professional e-commerce product photography prompt using AI text provider.",
            "Copy the prompt below to generate product photography using Midjourney, DALL-E, Imagen, or Flux, then upload manually to Shopify."
        ],
        "proposal_version": 1,
        "created_at": datetime.now(timezone.utc),
    }

    # Deduplicate pending proposals for same product & store
    if proposal_collection is not None:
        try:
            existing_pending = proposal_collection.find_one({
                "product_id": product["id"],
                "store": resolved_store,
                "improvement_type": "image",
            })
            if existing_pending:
                proposal_id_str = str(existing_pending["_id"])
                proposal_collection.update_one(
                    {"_id": existing_pending["_id"]},
                    {"$set": proposal_doc},
                )
                proposal_doc["proposal_id"] = proposal_id_str
            else:
                res = proposal_collection.insert_one(proposal_doc)
                proposal_doc["proposal_id"] = str(res.inserted_id)
        except Exception as exc:
            logger.warning("Could not persist image proposal to MongoDB: %s", exc)
            proposal_doc["proposal_id"] = f"mem_img_{clean_pid}"
    else:
        proposal_doc["proposal_id"] = f"mem_img_{clean_pid}"

    return proposal_doc
