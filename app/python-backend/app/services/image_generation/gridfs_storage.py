from datetime import datetime, timezone

from bson import ObjectId
from gridfs import GridFSBucket
from gridfs.errors import NoFile

from app.db.mongodb import database


BUCKET_NAME = "generated_product_images"


def save_generated_image(
    image_bytes: bytes,
    store_id: str,
    product_id: str,
    prompt: str,
) -> str:
    """Save generated image bytes and tenant metadata in MongoDB GridFS."""

    if not image_bytes:
        raise ValueError("Cannot store an empty image.")

    store_id = str(store_id).strip()
    product_id = str(product_id).strip()

    if not store_id or not product_id:
        raise ValueError("Store ID and product ID are required.")

    bucket = GridFSBucket(database, bucket_name=BUCKET_NAME)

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


def get_generated_image(file_id: str, store_id: str) -> tuple[bytes, dict]:
    """Read a GridFS image only when it belongs to the requesting store."""

    try:
        object_id = ObjectId(file_id)
    except Exception:
        raise ValueError("Invalid generated image ID.") from None

    bucket = GridFSBucket(database, bucket_name=BUCKET_NAME)

    try:
        grid_out = bucket.open_download_stream(object_id)
    except NoFile:
        raise ValueError("Generated image was not found.") from None

    metadata = grid_out.metadata or {}

    if metadata.get("store_id") != str(store_id).strip():
        grid_out.close()
        raise PermissionError("This image does not belong to this store.")

    image_bytes = grid_out.read()
    return image_bytes, metadata


def delete_generated_image(file_id: str) -> None:
    """Delete a GridFS file by its ID."""

    try:
        object_id = ObjectId(file_id)
    except Exception:
        raise ValueError("Invalid generated image ID.") from None

    bucket = GridFSBucket(database, bucket_name=BUCKET_NAME)

    try:
        bucket.delete(object_id)
    except NoFile:
        raise ValueError("Generated image was not found.") from None