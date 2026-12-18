
from datetime import datetime, timezone

from starlette.concurrency import run_in_threadpool

from app.repositories.workflow_state import message_collection
from app.services.merchant_image_generator.cloudflare_flux import (
    generate_product_image,
)
from app.services.merchant_image_generator.mongodb_storage import (
    get_product_image,
    get_product_image_metadata,
    try_acquire_image_upload_lock,
    update_product_image_metadata,
    save_product_image,
)
from app.shopify.mutations import (
    create_product_media,
    normalize_product_id,
    reorder_product_media,
    staged_upload_image,
    verify_product_featured_media,
    wait_for_media_ready,
)

MAX_SHOPIFY_IMAGE_BYTES = 20 * 1024 * 1024


async def _generate_and_store_product_image_impl(
    prompt: str,
    store_id: str,
    product_id: str,
    fallback_prompt: str | None = None,
) -> dict:
    """
    Generate a product image using Cloudflare FLUX
    and save it directly to MongoDB GridFS.
    """

    prompt = (prompt or "").strip()
    store_id = str(store_id or "").strip()
    product_id = str(product_id or "").strip()

    if not prompt:
        raise ValueError("A product image prompt is required.")

    if not store_id:
        raise ValueError("Store ID is required.")

    if not product_id:
        raise ValueError("Product ID is required.")

    # Generate the actual image bytes.
    image_bytes = await generate_product_image(prompt, fallback_prompt=fallback_prompt)

    if not image_bytes:
        raise RuntimeError("Image generation returned empty data.")

    # Save image bytes directly into MongoDB GridFS.
    file_id = await run_in_threadpool(
        save_product_image,
        image_bytes,
        store_id,
        product_id,
        prompt,
    )

    return {
        "success": True,
        "file_id": file_id,
        "product_id": product_id,
        "storage": "mongodb_gridfs",
        "bucket": "generated_product_images",
        "provider": "cloudflare",
        "model": "@cf/black-forest-labs/flux-1-schnell",
        "content_type": "image/jpeg",
        "status": "generated_pending_merchant_approval",
        "shopify_uploaded": False,
    }


# --- double-generation guard (added) ---
import asyncio as _asyncio
import time as _time

_IMG_INFLIGHT: dict = {}
_IMG_RECENT: dict = {}
_IMG_REUSE_SECONDS = 120


def _img_key(store_id, product_id):
    return (
        str(store_id or "").strip().lower(),
        str(product_id or "").strip().rsplit("/", 1)[-1],
    )


async def generate_and_store_product_image(
    prompt: str,
    store_id: str,
    product_id: str,
    force_new: bool = False,
    fallback_prompt: str | None = None,
) -> dict:
    """Same result as before, but requests for the same store+product share one generation."""
    key = _img_key(store_id, product_id)
    now = _time.monotonic()
    for _k in [k for k, (t, _) in _IMG_RECENT.items() if now - t > _IMG_REUSE_SECONDS]:
        _IMG_RECENT.pop(_k, None)

    if not force_new:
        running = _IMG_INFLIGHT.get(key)
        if running is not None:
            return dict(await _asyncio.shield(running))
        recent = _IMG_RECENT.get(key)
        if recent is not None:
            cached = recent[1]
            try:
                meta = await run_in_threadpool(
                    get_product_image_metadata, cached["file_id"], str(store_id).strip()
                )
                if meta.get("approval_status") in (None, "generated_pending_merchant_approval"):
                    return dict(cached)
            except Exception:
                pass
            _IMG_RECENT.pop(key, None)

    task = _asyncio.ensure_future(
        _generate_and_store_product_image_impl(
            prompt=prompt, store_id=store_id, product_id=product_id, fallback_prompt=fallback_prompt
        )
    )
    _IMG_INFLIGHT[key] = task

    def _done(t, _key=key):
        if _IMG_INFLIGHT.get(_key) is t:
            _IMG_INFLIGHT.pop(_key, None)
        if not t.cancelled() and t.exception() is None:
            _IMG_RECENT[_key] = (_time.monotonic(), t.result())

    task.add_done_callback(_done)
    return dict(await _asyncio.shield(task))

def _normalize_numeric_product_id(product_id: str) -> str:
    raw = str(product_id or "").strip()
    if raw.startswith("gid://shopify/Product/"):
        raw = raw.rsplit("/", 1)[-1].strip()
    if not raw or not raw.isdigit():
        raise ValueError("Invalid Shopify product ID.")
    return raw


def build_product_image_alt_text(product_title: str, prompt: str | None = None) -> str:
    """Build dynamic, descriptive alt text for a generated product photograph."""
    clean_title = " ".join(str(product_title or "").split()).strip() or "Product"
    if prompt and "studio" in prompt.lower():
        alt = f"{clean_title} – studio product photograph"
    else:
        alt = f"{clean_title} – product photograph"
    return alt[:250]


def build_alt_text_from_summary(summary: dict) -> str:  # option-b
    """Alt text from the product title plus up to two researched keywords the title does not already contain."""
    s = summary or {}
    title = " ".join(str(s.get("product_title") or "").split()).strip() or "Product"
    kr = s.get("keyword_research") or s.get("seo_metadata") or {}
    raw = []
    if isinstance(kr, dict):
        raw.append(kr.get("primary_keyword"))
        raw.extend(kr.get("supporting_keywords") or [])
    picked = []
    low_title = title.casefold()
    for k in raw:
        k = " ".join(str(k or "").split()).strip()
        if not k or k.casefold() in low_title:
            continue
        if any(k.casefold() in p.casefold() or p.casefold() in k.casefold() for p in picked):
            continue
        picked.append(k)
        if len(picked) == 2:
            break
    while picked:
        alt = f"{title} \u2013 {', '.join(picked)}"
        if len(alt) <= 125:
            return alt
        picked.pop()
    return build_product_image_alt_text(title, s.get("generation_prompt") or s.get("prompt"))



def _sync_chat_message_generated_image(
    store_id: str,
    image_id: str,
    *,
    status: str,
    shopify_uploaded: bool,
    media_id: str | None = None,
    shopify_image_url: str | None = None,
    alt_text: str | None = None,
) -> None:
    """Persist generated image approval/rejection status on saved chat messages."""
    updates: dict = {
        "data.generated_image.status": status,
        "data.generated_image.shopify_uploaded": shopify_uploaded,
    }
    if media_id is not None:
        updates["data.generated_image.media_id"] = media_id
    if shopify_image_url is not None:
        updates["data.generated_image.shopify_image_url"] = shopify_image_url
    if alt_text is not None:
        updates["data.generated_image.alt_text"] = alt_text

    message_collection.update_many(
        {
            "store": str(store_id).strip(),
            "data.generated_image.image_id": str(image_id).strip(),
        },
        {"$set": updates},
    )

    try:
        from app.db.mongodb import proposal_collection

        now_dt = datetime.now(timezone.utc)
        base_filter = {
            "store": str(store_id).strip(),
            "generated_image.image_id": str(image_id).strip(),
        }
        prop_updates: dict = {
            "generated_image.status": status,
            "generated_image.shopify_uploaded": shopify_uploaded,
            "updated_at": now_dt,
        }
        if media_id is not None:
            prop_updates["generated_image.media_id"] = media_id
        if shopify_image_url is not None:
            prop_updates["generated_image.shopify_image_url"] = shopify_image_url
        if alt_text is not None:
            prop_updates["generated_image.alt_text"] = alt_text

        # Always synchronize generated_image metadata on all matching proposals
        # without overwriting combined/text proposals' approval or verification state.
        proposal_collection.update_many(base_filter, {"$set": prop_updates})

        # Only update top-level approval/lifecycle status for genuinely image-only proposals,
        # and never mark a failed upload as rejected unless status == "rejected".
        image_only_filter = {
            **base_filter,
            "improvement_type": {"$in": ["image", None]},
            "category_proposal.proposal_id": {"$in": [None, ""]},
            "alt_text_proposals.proposal_id": {"$exists": False},
        }
        if shopify_uploaded:
            proposal_collection.update_many(
                image_only_filter,
                {
                    "$set": {
                        "approval_status": "approved",
                        "status": "verified",
                        "lifecycle_status": "verified",
                        "verified_at": now_dt,
                        "updated_at": now_dt,
                    }
                },
            )
        elif str(status or "").strip().lower() == "rejected":
            proposal_collection.update_many(
                image_only_filter,
                {
                    "$set": {
                        "approval_status": "rejected",
                        "status": "rejected",
                        "lifecycle_status": "rejected",
                        "updated_at": now_dt,
                    }
                },
            )
    except Exception as exc:
        logger.warning("Could not sync proposal_collection for image %s: %s", image_id, exc)


async def _find_reusable_media(graphql, media_id: str | None) -> str | None:
    """Return media_id if Shopify still has it and it has not failed processing.

    Lookup errors are raised on purpose: uploading again without knowing the
    state of the earlier upload could create a duplicate.
    """
    if not media_id:
        return None

    query = """
    query FindMedia($id: ID!) {
        node(id: $id) {
            ... on MediaImage { id status }
        }
    }
    """
    data = await graphql(query, {"id": media_id})
    node = (data or {}).get("node")
    if not node or node.get("status") == "FAILED":
        return None
    return media_id


async def approve_and_apply_product_image(
    image_id: str,
    product_id: str,
    store_id: str,
    shopify_client,
    alt_text_override: str | None = None,  # option-b
    require_empty_product: bool = False,
) -> dict:
    """
    Validate store/product ownership, upload GridFS JPEG to Shopify,
    set it as the featured product image, and verify via Shopify read-back.
    """
    norm_store = str(store_id or "").strip()
    if not norm_store:
        raise ValueError("Store ID is required.")

    numeric_product_id = _normalize_numeric_product_id(product_id)
    product_gid = normalize_product_id(numeric_product_id)

    lock_state, metadata = await run_in_threadpool(
        try_acquire_image_upload_lock,
        image_id,
        norm_store,
        numeric_product_id,
    )

    if lock_state == "already_applied":
        return {
            "success": True,
            "already_applied": True,
            "image_id": image_id,
            "product_id": numeric_product_id,
            "shopify_product_id": product_gid,
            "media_id": metadata.get("shopify_media_id"),
            "shopify_image_url": metadata.get("shopify_image_url"),
            "alt_text": metadata.get("alt_text"),
            "status": "approved_applied",
            "shopify_uploaded": True,
            "verified": True,
        }

    if lock_state == "in_progress":
        raise RuntimeError("Image upload to Shopify is already in progress.")

    if lock_state == "rejected":
        raise ValueError("This image was rejected. Generate a new image instead.")

    try:
        image_bytes, img_meta = await run_in_threadpool(
            get_product_image,
            image_id,
            norm_store,
        )

        if not image_bytes or len(image_bytes) > MAX_SHOPIFY_IMAGE_BYTES:
            raise ValueError("Generated image size is invalid for Shopify upload.")
        if not image_bytes.startswith(b"\xff\xd8\xff"):
            raise ValueError("Stored image is not a valid JPEG.")

        product_query = """
        query FetchProductForImageApproval($id: ID!) {
            product(id: $id) {
                id
                title
                images(first: 2) {
                    nodes {
                        id
                    }
                }
                media(first: 250) {
                    nodes {
                        id
                        mediaContentType
                    }
                }
            }
        }
        """
        product_data = await shopify_client.graphql(product_query, {"id": product_gid})
        product_node = product_data.get("product")
        if not product_node or product_node.get("id") != product_gid:
            raise ValueError("Target Shopify product was not found in this store.")

        if require_empty_product:
            product_images = (product_node.get("images") or {}).get("nodes") or []
            existing_images = [
                node for node in ((product_node.get("media") or {}).get("nodes") or [])
                if isinstance(node, dict) and node.get("mediaContentType") == "IMAGE"
            ]
            known_media_id = str(img_meta.get("shopify_media_id") or "")
            known_image_is_attached = any(node.get("id") == known_media_id for node in existing_images)
            if (
                (known_media_id and (len(product_images) != 1 or not known_image_is_attached))
                or (not known_media_id and bool(product_images))
            ):
                raise RuntimeError("The product now has other images; the generated image was not applied.")

        product_title = str(product_node.get("title") or "Product").strip()
        alt_text = (str(alt_text_override or "").strip()[:250]) or build_product_image_alt_text(product_title, img_meta.get("prompt"))  # option-b

        # A previous attempt may have created the media and then failed or timed
        # out. Reuse it so that a retry does not add a duplicate image.
        media_id = await _find_reusable_media(
            shopify_client.graphql,
            img_meta.get("shopify_media_id"),
        )
        if not media_id:
            filename = f"{numeric_product_id}-{image_id}.jpg"
            resource_url = await staged_upload_image(
                shopify_client.graphql,
                filename,
                image_bytes,
                mime_type="image/jpeg",
            )

            create_res = await create_product_media(
                shopify_client.graphql,
                normalize_product_id,
                product_gid,
                {"originalSource": resource_url, "altText": alt_text},
            )
            created_media = (create_res.get("media") or [None])[0]
            media_id = (created_media or {}).get("id")
            if not media_id:
                raise RuntimeError("Shopify productCreateMedia did not return a media ID.")
            await run_in_threadpool(
                update_product_image_metadata,
                image_id,
                norm_store,
                {"shopify_media_id": media_id},
            )

        await wait_for_media_ready(shopify_client.graphql, media_id)
        await reorder_product_media(
            shopify_client.graphql,
            normalize_product_id,
            product_gid,
            media_id,
            new_position="0",
        )

        verified = await verify_product_featured_media(
            shopify_client.graphql,
            normalize_product_id,
            product_gid,
            media_id,
            expected_alt=alt_text,
        )

        approved_at = datetime.now(timezone.utc)
        await run_in_threadpool(
            update_product_image_metadata,
            image_id,
            norm_store,
            {
                "approval_status": "approved_applied",
                "shopify_uploaded": True,
                "shopify_product_id": product_gid,
                "shopify_media_id": media_id,
                "shopify_image_url": verified["image_url"],
                "alt_text": verified["alt_text"],
                "approved_at": approved_at,
                "last_error": None,
            },
        )
        await run_in_threadpool(
            _sync_chat_message_generated_image,
            norm_store,
            image_id,
            status="approved_applied",
            shopify_uploaded=True,
            media_id=media_id,
            shopify_image_url=verified["image_url"],
            alt_text=verified["alt_text"],
        )

        return {
            "success": True,
            "already_applied": False,
            "image_id": image_id,
            "product_id": numeric_product_id,
            "shopify_product_id": product_gid,
            "media_id": media_id,
            "shopify_image_url": verified["image_url"],
            "alt_text": verified["alt_text"],
            "media_count": verified["media_count"],
            "status": "approved_applied",
            "shopify_uploaded": True,
            "verified": True,
        }

    except Exception as exc:
        await run_in_threadpool(
            update_product_image_metadata,
            image_id,
            norm_store,
            {
                "approval_status": "generated_pending_merchant_approval",
                "last_error": str(exc),
            },
        )
        raise


async def reject_generated_product_image(
    image_id: str,
    product_id: str,
    store_id: str,
) -> dict:
    """Mark a generated product image as rejected without modifying Shopify."""
    norm_store = str(store_id or "").strip()
    if not norm_store:
        raise ValueError("Store ID is required.")

    numeric_product_id = _normalize_numeric_product_id(product_id)
    metadata = await run_in_threadpool(get_product_image_metadata, image_id, norm_store)

    if str(metadata.get("product_id") or "").strip() != numeric_product_id:
        raise ValueError("This image does not belong to the specified product.")

    if metadata.get("shopify_uploaded") and metadata.get("shopify_media_id"):
        raise RuntimeError("This image has already been applied to Shopify.")

    if metadata.get("approval_status") == "uploading":
        raise RuntimeError("Image upload to Shopify is already in progress.")

    if metadata.get("shopify_media_id"):
        raise RuntimeError(
            "This image may already be on the Shopify product. "
            "Approve it again to finish the upload."
        )

    rejected_at = datetime.now(timezone.utc)
    await run_in_threadpool(
        update_product_image_metadata,
        image_id,
        norm_store,
        {
            "approval_status": "rejected",
            "rejected_at": rejected_at,
        },
    )
    await run_in_threadpool(
        _sync_chat_message_generated_image,
        norm_store,
        image_id,
        status="rejected",
        shopify_uploaded=False,
    )

    return {
        "success": True,
        "image_id": image_id,
        "product_id": numeric_product_id,
        "status": "rejected",
        "shopify_uploaded": False,
    }
