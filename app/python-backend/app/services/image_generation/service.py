
from starlette.concurrency import run_in_threadpool

from app.services.image_generation.cloudflare_generator import (
    generate_cloudflare_image,
)
from app.services.image_generation.gridfs_storage import (
    save_generated_image,
)


async def generate_and_store_product_image(
    prompt: str,
    store_id: str,
    product_id: str,
) -> dict:
    """Generate an image and persist it in MongoDB GridFS."""

    image_bytes = await generate_cloudflare_image(prompt)

    file_id = await run_in_threadpool(
        save_generated_image,
        image_bytes,
        store_id,
        product_id,
        prompt,
    )

    return {
        "success": True,
        "file_id": file_id,
        "storage": "mongodb_gridfs",
        "bucket": "generated_product_images",
        "content_type": "image/jpeg",
        "provider": "cloudflare",
        "product_id": product_id,
    }
