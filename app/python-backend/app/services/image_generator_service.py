"""
Image Vision & Analysis Service for Shopify Products.

Features:
- Vision model and heuristic analysis for existing Shopify product images.
- Evaluates sharpness, lighting, background quality, missing alt text, and commerce readiness.
- Fully prompt-centric: automatic image generation has been removed in favor of
  high-quality, product-specific AI image prompt generation.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app.core.config import settings
from app.key_usage.direct_calls import tracked_gemini_call

logger = logging.getLogger(__name__)


class ImageGenerationError(RuntimeError):
    """Raised when an unsupported image generation operation is invoked."""


class ImageService:
    """Service for analyzing live Shopify catalog images and auditing readiness."""

    @classmethod
    def get_effective_api_key(cls, provider: str = "gemini") -> str:
        """Resolve API key for vision analysis without exposing secrets."""
        if provider == "gemini":
            from app.core.byo_gemini_key import current_gemini_key

            merchant_key = current_gemini_key.get()
            if merchant_key:
                return merchant_key
            return settings.GEMINI_API_KEY or (
                settings.GEMINI_API_KEYS.split(",")[0].strip() if settings.GEMINI_API_KEYS else ""
            )
        return ""

    @classmethod
    async def generate_product_image(cls, *args, **kwargs) -> dict[str, Any]:
        """Disabled: Actual image generation is not supported.

        Local AI image generation (Stable Diffusion 1.5, LCM-LoRA) has been fully removed.
        Use the AI prompt generation workflow to create text prompts for external image generation.
        """
        raise ImageGenerationError(
            "Actual image generation is currently disabled. "
            "I can generate a professional product-specific image prompt for you."
        )

    @classmethod
    async def analyze_existing_images_vision(
        cls,
        product: dict[str, Any],
        image_urls: list[str],
    ) -> dict[str, Any]:
        """
        Inspect existing product images using a vision model or safe heuristic.
        Evaluates product visibility, sharpness, lighting, background, and e-commerce suitability.
        """
        if not image_urls:
            return {
                "status": "missing",
                "is_weak": True,
                "issues": ["Product has 0 images. Products without images fail commerce readiness."],
                "strengths": [],
                "scores": {"sharpness": 0, "lighting": 0, "background": 0, "overall": 0},
            }

        api_key = cls.get_effective_api_key("gemini")
        if not api_key:
            return cls._heuristic_image_analysis(product, image_urls)

        def _call_vision() -> dict[str, Any]:
            try:
                from google import genai
                from google.genai import types
                import json
                import re
                import httpx

                from app.agent.ai_providers.provider_config import ProviderConfig
                from app.agent.ai_providers.provider_errors import classify_provider_error
                from app.agent.ai_providers.provider_manager import _disable_model, _is_model_disabled
                from app.agent.system_instructions import build_vision_inspector_instructions

                client = genai.Client(api_key=api_key, http_options={"timeout": 20000})
                title = product.get("title") or "Product"
                first_url = image_urls[0]

                prompt = build_vision_inspector_instructions(title)

                resp = httpx.get(first_url, timeout=10.0)
                if resp.status_code != 200:
                    return cls._heuristic_image_analysis(product, image_urls)

                raw_ct = resp.headers.get("content-type", "image/jpeg")
                mime_type = raw_ct.split(";")[0].strip() or "image/jpeg"
                image_part = types.Part.from_bytes(
                    data=resp.content,
                    mime_type=mime_type,
                )

                cfg = ProviderConfig.from_settings(settings)
                candidate_models = list(
                    dict.fromkeys(
                        m for m in (settings.IMAGE_VISION_MODEL, settings.GEMINI_MODEL, *cfg.gemini_models) if m
                    )
                )
                for model_name in candidate_models:
                    if _is_model_disabled("gemini", model_name):
                        continue
                    try:
                        response = tracked_gemini_call(
                            "image_vision",
                            model_name,
                            prompt,
                            client.models.generate_content,
                            model=model_name,
                            contents=[prompt, image_part],
                        )
                        text = response.text or ""
                        json_match = re.search(r"\{.*\}", text, re.DOTALL)
                        if json_match:
                            parsed = json.loads(json_match.group(0))
                            parsed["status"] = "weak" if parsed.get("is_weak") else "good"
                            return parsed
                    except Exception as model_exc:
                        classified = classify_provider_error(model_exc)
                        if classified.category == "model_not_found":
                            _disable_model("gemini", model_name)
                        logger.warning(
                            "Vision analysis failed for model=%s category=%s status=%s: %s",
                            model_name,
                            classified.category,
                            classified.status_code,
                            classified.message,
                        )
                        if classified.category == "invalid_key":
                            break
            except Exception as exc:
                logger.warning("Vision analysis error: %s. Falling back to heuristic audit.", exc)

            return cls._heuristic_image_analysis(product, image_urls)

        return await asyncio.to_thread(_call_vision)

    @classmethod
    def _heuristic_image_analysis(
        cls,
        product: dict[str, Any],
        image_urls: list[str],
    ) -> dict[str, Any]:
        """Safe heuristic inspection of existing Shopify catalog images."""
        count = len(image_urls)
        issues = []
        strengths = []

        images_node = (product.get("images") or {}).get("nodes", [])
        missing_alt = sum(1 for img in images_node if not (img.get("altText") or "").strip())

        if count < 3:
            issues.append(f"Only {count} image provided (recommended: at least 3-5 high-resolution angles).")
        else:
            strengths.append(f"Adequate image count ({count} images).")

        if missing_alt > 0:
            issues.append(f"{missing_alt} image(s) lack descriptive alt text for accessibility and search indexing.")

        is_weak = len(issues) > 0
        return {
            "status": "weak" if is_weak else "good",
            "is_weak": is_weak,
            "weakness_reason": "; ".join(issues) if issues else "Image meets basic quantity guidelines.",
            "issues": issues,
            "strengths": strengths,
            "scores": {
                "sharpness": 7,
                "lighting": 7,
                "background": 6,
                "overall": 6 if is_weak else 8,
            },
        }
