
import base64
import logging

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


class CloudflareNSFWError(RuntimeError):
    """Raised when Cloudflare FLUX rejects a prompt with safety/NSFW error 8007."""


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
        err_body = (response.text or "")[:300]
        logger.error(
            "Cloudflare FLUX request failed with HTTP %s: %s",
            response.status_code,
            err_body,
        )
        if response.status_code == 400 and ("8007" in err_body or "nsfw" in err_body.lower()):
            raise CloudflareNSFWError(
                f"Cloudflare image generation rejected prompt (HTTP 400, code 8007): {err_body}"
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


# --- image-tracking (added) ---
import asyncio
import time

_generate_without_tracking = generate_product_image


def _jpeg_size(data):
    i = 2
    while i + 9 < len(data) and data[i] == 0xFF:
        if data[i + 1] in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return None


async def _record_image(started, image_bytes, error):
    try:
        from app.key_usage import context
        from app.services.ai_usage_service import record_ai_usage

        size_token = context.current_image_size.set(_jpeg_size(image_bytes) if image_bytes else None)
        name_token = context.current_agent_name.set("image_generator")
        try:
            await asyncio.to_thread(
                record_ai_usage,
                provider="cloudflare",
                model=settings.CLOUDFLARE_IMAGE_MODEL,
                prompt_tokens=0,
                completion_tokens=0,
                shop_domain=context.current_shop_domain.get(),
                feature=context.current_feature.get(),
                request_id=context.current_request_id.get(),
                latency_ms=int((time.perf_counter() - started) * 1000),
                success=error is None,
                error_category=error,
            )
        finally:
            context.current_image_size.reset(size_token)
            context.current_agent_name.reset(name_token)
    except Exception as exc:
        logger.warning("Could not record image usage: %s", exc)


async def generate_product_image(prompt: str, *, fallback_prompt: str | None = None) -> bytes:
    started = time.perf_counter()
    try:
        image_bytes = await _generate_without_tracking(prompt)
    except CloudflareNSFWError:
        clean_fallback = (fallback_prompt or "").strip()
        if clean_fallback and clean_fallback != (prompt or "").strip():
            logger.warning("Cloudflare FLUX rejected initial prompt (8007); retrying once with safe object-only prompt.")
            try:
                image_bytes = await _generate_without_tracking(clean_fallback)
                await _record_image(started, image_bytes, None)
                return image_bytes
            except Exception as retry_exc:
                await _record_image(started, None, type(retry_exc).__name__)
                raise
        await _record_image(started, None, CloudflareNSFWError.__name__)
        raise
    except Exception as exc:
        await _record_image(started, None, type(exc).__name__)
        raise
    await _record_image(started, image_bytes, None)
    return image_bytes
