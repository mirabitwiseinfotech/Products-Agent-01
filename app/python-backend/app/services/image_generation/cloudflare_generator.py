
import base64
import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


async def generate_cloudflare_image(prompt: str) -> bytes:
    """Generate a JPEG image using Cloudflare FLUX Schnell."""

    prompt = (prompt or "").strip()

    if not prompt:
        raise ValueError("An image-generation prompt is required.")

    if len(prompt) > 2048:
        raise ValueError("Image prompt must not exceed 2048 characters.")

    account_id = settings.CLOUDFLARE_ACCOUNT_ID.strip()
    token = settings.CLOUDFLARE_API_TOKEN.get_secret_value()

    if not account_id or not token:
        raise RuntimeError("Cloudflare credentials are missing from .env.")

    model = settings.CLOUDFLARE_IMAGE_MODEL
    url = (
        f"https://api.cloudflare.com/client/v4/accounts/"
        f"{account_id}/ai/run/{model}"
    )

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    try:
        async with httpx.AsyncClient(
            timeout=settings.CLOUDFLARE_IMAGE_TIMEOUT_SECONDS
        ) as client:
            response = await client.post(
                url,
                headers=headers,
                json={"prompt": prompt, "steps": 4},
            )
    except httpx.TimeoutException:
        raise RuntimeError("Cloudflare image generation timed out.") from None
    except httpx.RequestError:
        raise RuntimeError("Could not connect to Cloudflare.") from None

    if response.status_code != 200:
        logger.error("Cloudflare generation failed: HTTP %s", response.status_code)
        raise RuntimeError(
            f"Cloudflare image generation failed (HTTP {response.status_code})."
        )

    try:
        data = response.json()
        encoded_image = data["result"]["image"]

        if not data.get("success") or not isinstance(encoded_image, str):
            raise ValueError("Invalid Cloudflare image response.")

        image_bytes = base64.b64decode(encoded_image, validate=True)

    except (ValueError, KeyError, TypeError):
        raise RuntimeError("Cloudflare returned an invalid image response.") from None

    if not image_bytes.startswith(b"\xff\xd8\xff"):
        raise RuntimeError("Cloudflare did not return a valid JPEG image.")

    return image_bytes
