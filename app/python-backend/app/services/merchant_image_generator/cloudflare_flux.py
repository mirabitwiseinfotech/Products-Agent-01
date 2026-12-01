
import base64
import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


async def generate_product_image(prompt: str) -> bytes:
    """
    Generate a real product image using Cloudflare FLUX Schnell.
    Returns JPEG image bytes. Does not save locally or upload to Shopify.
    """

    prompt = (prompt or "").strip()

    if not prompt:
        raise ValueError("A product image prompt is required.")

    if len(prompt) > 2048:
        raise ValueError("Image prompt cannot exceed 2048 characters.")

    account_id = settings.CLOUDFLARE_ACCOUNT_ID.strip()
    token = settings.CLOUDFLARE_API_TOKEN.get_secret_value()
    model = settings.CLOUDFLARE_IMAGE_MODEL

    if not account_id or not token:
        raise RuntimeError("Cloudflare credentials are not configured.")

    url = (
        f"https://api.cloudflare.com/client/v4/accounts/"
        f"{account_id}/ai/run/{model}"
    )

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    payload = {
        "prompt": prompt,
        "steps": 4,
    }

    try:
        async with httpx.AsyncClient(
            timeout=settings.CLOUDFLARE_IMAGE_TIMEOUT_SECONDS
        ) as client:
            response = await client.post(
                url,
                headers=headers,
                json=payload,
            )

    except httpx.TimeoutException:
        raise RuntimeError("Cloudflare image generation timed out.") from None

    except httpx.RequestError:
        raise RuntimeError("Could not connect to Cloudflare.") from None

    if response.status_code != 200:
        logger.error(
            "Cloudflare FLUX request failed with HTTP %s",
            response.status_code,
        )
        raise RuntimeError(
            f"Cloudflare image generation failed (HTTP {response.status_code})."
        )

    try:
        result = response.json()

        if not result.get("success"):
            raise ValueError("Cloudflare reported generation failure.")

        encoded_image = result["result"]["image"]

        if not isinstance(encoded_image, str):
            raise ValueError("Unexpected image response.")

        image_bytes = base64.b64decode(
            encoded_image,
            validate=True,
        )

    except (ValueError, KeyError, TypeError):
        raise RuntimeError(
            "Cloudflare returned an invalid image response."
        ) from None

    if not image_bytes.startswith(b"\xff\xd8\xff"):
        raise RuntimeError("Generated image is not a valid JPEG.")

    return image_bytes
