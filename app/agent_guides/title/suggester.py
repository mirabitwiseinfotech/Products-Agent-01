"""
Product title suggester.

Suggests improvements to the Shopify product title ONLY when justified.
Target field: title.
"""

from __future__ import annotations

import re
from typing import Any

from app.agent.gemini_client import generate_gemini_text
from app.agent.recommender import parse_ai_json
from app.agent_guides.rules import FieldQualityStatus
from app.agent_guides.title.analyzer import TitleAnalyzer


class TitleSuggester:
    """Generates suggested title improvements adhering to retail formatting standards."""

    @classmethod
    async def suggest_proposal(
        cls,
        product: dict[str, Any],
        *,
        evidence: dict[str, Any] | None = None,
        store_profile: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        analysis = TitleAnalyzer.analyze(product)
        eval_res = analysis["evaluation"]
        current_title = eval_res.get("current_value", "")

        # Do not force changes to titles that are already good
        if not eval_res["needs_improvement"]:
            return {
                "field": "title",
                "status": FieldQualityStatus.GOOD.value,
                "current_value": current_title,
                "proposed_value": None,
                "reason": "Existing product title is well-formatted and meets retail standards.",
                "is_updated": False,
            }

        # Handle simple casing fixes deterministically first
        if current_title.isupper() or current_title.islower():
            title_cased = current_title.title()
            # Preserve common acronyms/sizes
            for w in ["S", "M", "L", "XL", "XXL", "LED", "USB", "HD", "4K"]:
                title_cased = re.sub(rf"\b{w}\b", w, title_cased, flags=re.IGNORECASE)

            if title_cased != current_title:
                return {
                    "field": "title",
                    "status": eval_res["status"],
                    "current_value": current_title,
                    "proposed_value": title_cased,
                    "reason": "Normalized title casing to standard Title Case for catalog consistency.",
                    "is_updated": True,
                }

        # Otherwise use AI with verified product data
        vendor = product.get("vendor") or ""
        product_type = product.get("productType") or ""
        prompt = f"""
You are a Shopify merchandising and product catalog specialist.

The current product title has the following quality issues:
{eval_res.get("issues")}

Product Information:
- Current Title: {current_title}
- Vendor/Brand: {vendor}
- Product Type: {product_type}

Rules:
1. Provide a clean, concise, properly-capitalized Title Case product title (max 80 chars).
2. Do not invent new features or models.
3. Remove internal SKU numbers, placeholder text, or excessive punctuation.
4. Output JSON ONLY:
{{
  "title_suggestion": "...",
  "reason": "..."
}}
"""
        raw = await generate_gemini_text(prompt)
        try:
            result = parse_ai_json(raw)
        except Exception:
            result = {}

        suggested = (result.get("title_suggestion") or "").strip()
        if suggested and suggested != current_title:
            return {
                "field": "title",
                "status": eval_res["status"],
                "current_value": current_title,
                "proposed_value": suggested,
                "reason": result.get("reason") or "Polished product title to follow e-commerce catalog standards.",
                "is_updated": True,
            }

        return {
            "field": "title",
            "status": eval_res["status"],
            "current_value": current_title,
            "proposed_value": None,
            "reason": "Existing title retained; no safe improvement justified.",
            "is_updated": False,
        }
