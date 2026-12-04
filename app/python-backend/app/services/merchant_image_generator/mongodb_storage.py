
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from gridfs import GridFSBucket
from gridfs.errors import NoFile
from pymongo import ReturnDocument

from app.db.mongodb import database


BUCKET_NAME = "generated_product_images"
UPLOAD_LOCK_TTL_SECONDS = 120


def save_product_image(
    image_bytes: bytes,
    store_id: str,
    product_id: str,
    prompt: str,
) -> str:
    """Save generated image bytes and metadata in MongoDB GridFS."""

    if not image_bytes:
        raise ValueError("Cannot save an empty image.")

    store_id = str(store_id).strip()
    product_id = str(product_id).strip()

    if not store_id or not product_id:
        raise ValueError("Store ID and product ID are required.")

    bucket = GridFSBucket(
        database,
        bucket_name=BUCKET_NAME,
    )

    file_id = bucket.upload_from_stream(
        f"{product_id}.jpg",
        image_bytes,
        metadata={
            "store_id": store_id,
            "product_id": product_id,
            "provider": "cloudflare",
            "model": "@cf/black-forest-labs/flux-1-schnell",
            "content_type": "image/jpeg",
            "prompt": prompt,
            "created_at": datetime.now(timezone.utc),
        },
    )

    return str(file_id)


def get_product_image(
    file_id: str,
    store_id: str,
) -> tuple[bytes, dict]:
    """Retrieve an image only when it belongs to the requesting store."""

    try:
        object_id = ObjectId(file_id)
    except Exception:
        raise ValueError("Invalid image ID.") from None

    bucket = GridFSBucket(
        database,
        bucket_name=BUCKET_NAME,
    )

    try:
        image_file = bucket.open_download_stream(object_id)
    except NoFile:
        raise ValueError("Generated image was not found.") from None

    metadata = image_file.metadata or {}

    if metadata.get("store_id") != str(store_id).strip():
        image_file.close()
        raise PermissionError("This image does not belong to this store.")

    try:
        image_bytes = image_file.read()
    finally:
        image_file.close()

    return image_bytes, metadata


def _files_collection():
    return database[f"{BUCKET_NAME}.files"]


def get_product_image_metadata(file_id: str, store_id: str) -> dict:
    """Return GridFS metadata for a generated image owned by store_id."""
    try:
        object_id = ObjectId(file_id)
    except Exception:
        raise ValueError("Invalid image ID.") from None

    doc = _files_collection().find_one({"_id": object_id})
    if not doc:
        raise ValueError("Generated image was not found.")

    metadata = doc.get("metadata") or {}
    if metadata.get("store_id") != str(store_id).strip():
        raise PermissionError("This image does not belong to this store.")

    return metadata


def try_acquire_image_upload_lock(
    file_id: str,
    store_id: str,
    product_id: str,
) -> tuple[str, dict]:
    """
    Atomically claim an upload lock on a GridFS image document.

    Returns (state, metadata) where state is:
    - "acquired": lock claimed, caller may proceed with Shopify upload
    - "already_applied": image was already uploaded and verified
    - "in_progress": another upload is currently active
    - "rejected": the merchant rejected this image
    """
    try:
        object_id = ObjectId(file_id)
    except Exception:
        raise ValueError("Invalid image ID.") from None

    norm_store = str(store_id).strip()
    norm_product = str(product_id).strip()
    now = datetime.now(timezone.utc)
    stale_before = now - timedelta(seconds=UPLOAD_LOCK_TTL_SECONDS)

    doc = _files_collection().find_one({"_id": object_id})
    if not doc:
        raise ValueError("Generated image was not found.")

    metadata = doc.get("metadata") or {}
    if metadata.get("store_id") != norm_store:
        raise PermissionError("This image does not belong to this store.")
    stored_product = str(metadata.get("product_id") or "").strip()
    if stored_product.rstrip("/").split("/")[-1] != norm_product.rstrip("/").split("/")[-1]:
        raise ValueError("This image does not belong to the specified product.")

    if metadata.get("shopify_uploaded") and metadata.get("shopify_media_id"):
        return "already_applied", metadata

    if metadata.get("approval_status") == "rejected":
        return "rejected", metadata

    updated = _files_collection().find_one_and_update(
        {
            "_id": object_id,
            "metadata.store_id": norm_store,
            "metadata.product_id": stored_product,
            "metadata.shopify_uploaded": {"$ne": True},
            # $and keeps the rejected check atomic with the lock claim.
            "$and": [{"metadata.approval_status": {"$ne": "rejected"}}],
            "$or": [
                {"metadata.approval_status": {"$ne": "uploading"}},
                {"metadata.upload_started_at": {"$lt": stale_before}},
                {"metadata.upload_started_at": {"$exists": False}},
            ],
        },
        {
            "$set": {
                "metadata.approval_status": "uploading",
                "metadata.upload_started_at": now,
            }
        },
        return_document=ReturnDocument.AFTER,
    )

    if not updated:
        latest = _files_collection().find_one({"_id": object_id}) or {}
        latest_meta = latest.get("metadata") or {}
        if latest_meta.get("shopify_uploaded") and latest_meta.get("shopify_media_id"):
            return "already_applied", latest_meta
        return "in_progress", latest_meta

    return "acquired", updated.get("metadata") or {}


def update_product_image_metadata(
    file_id: str,
    store_id: str,
    updates: dict,
) -> dict:
    """Update GridFS metadata fields for an image owned by store_id."""
    try:
        object_id = ObjectId(file_id)
    except Exception:
        raise ValueError("Invalid image ID.") from None

    norm_store = str(store_id).strip()
    set_fields = {f"metadata.{key}": value for key, value in updates.items()}

    updated = _files_collection().find_one_and_update(
        {
            "_id": object_id,
            "metadata.store_id": norm_store,
        },
        {"$set": set_fields},
        return_document=ReturnDocument.AFTER,
    )

    if not updated:
        raise ValueError("Generated image was not found.")

    return updated.get("metadata") or {}
