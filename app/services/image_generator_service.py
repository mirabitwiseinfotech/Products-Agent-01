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

logger = logging.getLogger(__name__)


class ImageGenerationError(RuntimeError):
    """Raised when an unsupported image generation operation is invoked."""


class ImageService:
    """Service for analyzing live Shopify catalog images and auditing readiness."""

    @classmethod
    def get_effective_api_key(cls, provider: str = "gemini") -> str:
        """Resolve API key for vision analysis without exposing secrets."""
        if provider == "gemini":
            return settings.GEMINI_API_KEY or (
                settings.GEMINI_API_KEYS.split(",")[0] if settings.GEMINI_API_KEYS else ""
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
                import json
                import re
                import httpx

                client = genai.Client(api_key=api_key)
                title = product.get("title") or "Product"
                first_url = image_urls[0]

                prompt = (
                    f"You are a professional e-commerce visual merchandise inspector. "
                    f"Evaluate this primary product image for Shopify store listing of: '{title}'.\n"
                    f"Inspect and score (1 to 10) these criteria:\n"
                    f"1. product_visibility\n"
                    f"2. image_sharpness\n"
                    f"3. resolution_and_clarity\n"
                    f"4. background_quality (is it clean/neutral studio or cluttered?)\n"
                    f"5. lighting_and_colors\n"
                    f"6. ecommerce_suitability\n\n"
                    f"Respond ONLY with a valid JSON object in this format:\n"
                    f"{{\n"
                    f'  "is_weak": boolean,\n'
                    f'  "weakness_reason": "concise explanation of flaws if any",\n'
                    f'  "issues": ["bullet point 1", "bullet point 2"],\n'
                    f'  "strengths": ["bullet point 1"],\n'
                    f'  "scores": {{\n'
                    f'    "sharpness": integer,\n'
                    f'    "lighting": integer,\n'
                    f'    "background": integer,\n'
                    f'    "overall": integer\n'
                    f'  }}\n'
                    f"}}"
                )

                resp = httpx.get(first_url, timeout=10.0)
                if resp.status_code != 200:
                    return cls._heuristic_image_analysis(product, image_urls)

                image_part = {
                    "mime_type": resp.headers.get("content-type", "image/jpeg"),
                    "data": resp.content,
                }

                model_name = settings.IMAGE_VISION_MODEL or "gemini-3.5-flash-lite"
                response = client.models.generate_content(
                    model=model_name,
                    contents=[prompt, image_part],
                )

                text = response.text or ""
                json_match = re.search(r"\{.*\}", text, re.DOTALL)
                if json_match:
                    parsed = json.loads(json_match.group(0))
                    parsed["status"] = "weak" if parsed.get("is_weak") else "good"
                    return parsed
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
