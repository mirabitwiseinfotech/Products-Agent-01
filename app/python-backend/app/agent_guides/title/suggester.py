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
        keyword_research: dict[str, Any] | None = None,  # unified-patch2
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
        from app.agent.recommender import validate_seo_and_title_fields
        from app.agent.system_instructions import build_title_instructions

        extra_context = {}
        if store_profile and isinstance(store_profile, dict):
            for k in ("brand_voice", "business_type", "niche"):
                if store_profile.get(k):
                    extra_context[k] = store_profile.get(k)

        prompt = build_title_instructions(
            current_title=current_title,
            vendor=vendor,
            product_type=product_type,
            issues=eval_res.get("issues"),
            extra_context=extra_context or None,
        )
        _kr = keyword_research if isinstance(keyword_research, dict) else {}
        _pk = str(_kr.get('primary_keyword') or '').strip()
        _sk = [str(k).strip() for k in (_kr.get('supporting_keywords') or []) if str(k).strip()][:4]
        if _pk:
            prompt += (
                '\n\nResearched search keywords for this product (already researched; reuse them): '
                + 'primary: ' + _pk + ('; supporting: ' + ', '.join(_sk) if _sk else '') + '. '
                + 'Include the primary keyword in the title only if it fits naturally and is supported by the product facts. '
                + 'Do not stuff keywords, do not add unsupported claims, and keep the title concise.'
            )
        raw = await generate_gemini_text(prompt)
        try:
            result = parse_ai_json(raw)
        except Exception:
            result = {}

        validated = validate_seo_and_title_fields(
            product,
            proposed_title=result.get("title_suggestion"),
        )
        suggested = validated.get("title") or ""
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
