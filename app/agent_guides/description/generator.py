"""
Description generator.

Drafts polished, customer-facing product descriptions using only verified
Shopify facts and validated evidence. Never invents unsupported claims.
"""

from __future__ import annotations

import html
import re
from typing import Any

from app.agent.gemini_client import generate_gemini_text
from app.agent.recommender import (
    clean_description,
    is_meaningful_description_improvement,
    parse_ai_json,
    text_to_html,
)
from app.agent_guides.description.analyzer import DescriptionAnalyzer
from app.agent_guides.missing_info import classify_product_field_completeness
from app.agent_guides.rules import FieldQualityStatus


class DescriptionGenerator:
    """Generates substantive, factual descriptions for Shopify products."""

    @classmethod
    async def generate_proposal(
        cls,
        product: dict[str, Any],
        *,
        evidence: dict[str, Any] | None = None,
        store_profile: dict[str, Any] | None = None,
        active_rules: list[str] | None = None,
        message: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        completeness = classify_product_field_completeness(product)
        if not completeness.get("can_generate_proposal"):
            return {
                "field": "descriptionHtml",
                "status": "conflicting_information" if completeness.get("conflict", {}).get("conflict") else "needs_information",
                "current_value": product.get("descriptionHtml") or "",
                "proposed_value": None,
                "reason": completeness.get("summary_reason") or "Critical product details missing or conflicting.",
                "missing_information": [completeness.get("summary_reason")] + completeness.get("unverified_facts_missing", []),
                "is_updated": False,
            }

        analysis = DescriptionAnalyzer.analyze(product, evidence=evidence)
        eval_res = analysis["evaluation"]

        # If description is already good or excellent and merchant didn't force rewrite or provide active rules, skip
        if (
            eval_res["status"] in {FieldQualityStatus.GOOD.value, FieldQualityStatus.EXCELLENT.value}
            and not (message and "rewrite" in message.lower())
            and not active_rules
        ):
            return {
                "field": "descriptionHtml",
                "status": FieldQualityStatus.GOOD.value,
                "current_value": product.get("descriptionHtml") or "",
                "proposed_value": None,
                "reason": "Existing description is already comprehensive and meets quality standards.",
                "missing_information": [],
                "is_updated": False,
            }

        title = product.get("title") or "Product"
        vendor = product.get("vendor") or ""
        product_type = product.get("productType") or ""
        category = (product.get("category") or {}).get("fullName") or ""
        tags = product.get("tags") or []
        existing_desc = eval_res.get("raw_text") or ""

        verified_data = {
            "title": title,
            "vendor": vendor,
            "product_type": product_type,
            "category": category,
            "tags": tags,
            "existing_description": existing_desc,
        }
        if active_rules:
            verified_data["merchant_guidelines"] = active_rules

        # Prompt strictly tailored to description generation with rich retail style
        prompt = f"""
You are a Shopify retail copy specialist.

Write a compelling, customer-focused, category-aware retail product description using ONLY these verified facts:
{verified_data}

WRITING STYLE & TONE GUIDELINES:
- Aim for a comprehensive 100–160 word retail product description when sufficient verified information exists.
- If verified facts are brief or limited, write a grounded factual summary (at least 40-70 words) and explicitly list the missing specifications in missing_information.
- Structure:
  1. An opening overview paragraph establishing product identity, category, brand/vendor, and real customer value organically.
  2. 3–5 factual feature bullets highlighting verified materials, care, design, usage, or specifications mentioned in the facts.
- Highlight the product identity, category, brand/vendor, and real customer value organically.
- Write readable, flowing customer prose, NOT keyword stuffing or fake specs.
- Avoid repetitive filler, buzzwords, or generic openings like "Introducing..." or "Welcome to...".

STRICT FACTUAL CONSTRAINTS:
1. Never invent plant care (watering, sunlight), dimensions, materials, colours, origin, or specifications not in the verified data.
2. Do not produce trivial rewordings (e.g. merely changing capitalization, articles 'a' to 'the', or token order).
3. Synthesize known facts (title, vendor, category, product type, tags) into a customer-focused, appealing presentation.
4. If you lack enough facts to write a helpful, grounded description, leave description_suggestion empty and list needed details in missing_information.
5. Do not fail the request because an optional specification is absent.
6. Never insert prices, compare-at prices, SKUs, barcodes, 'Default Title', or phrases like 'offered by ...' or 'available at a price of ...' into customer-facing text.
7. Return JSON ONLY:
{{
  "description_suggestion": "...",
  "missing_information": ["..."],
  "reason": "..."
}}
"""
        raw = await generate_gemini_text(prompt)
        try:
            result = parse_ai_json(raw)
        except Exception:
            result = {}

        raw_suggestion = str(result.get("description_suggestion") or "")
        # Filter metadata filler artifacts
        raw_suggestion = re.sub(r"\bavailable at a price of\s+[0-9.$]+", "", raw_suggestion, flags=re.IGNORECASE)
        raw_suggestion = re.sub(r"\boffered by\s+[a-zA-Z0-9_\-\s]+", "", raw_suggestion, flags=re.IGNORECASE)
        raw_suggestion = re.sub(r"\bDefault Title\b", "", raw_suggestion, flags=re.IGNORECASE)
        candidate_desc = clean_description(raw_suggestion)
        candidate_desc = re.sub(r"\b(?:is|are|was|were|features|has|with|a|an|the)\s*\.\s*", ". ", candidate_desc, flags=re.IGNORECASE)
        candidate_desc = re.sub(r"\b(?:is|are|was|were|features|has|with|a|an|the)\s*\.?$", "", candidate_desc, flags=re.IGNORECASE).strip()
        candidate_desc = re.sub(r"\s+\.", ".", candidate_desc)
        missing_info = result.get("missing_information") or []
        if not isinstance(missing_info, list):
            missing_info = []

        # Merge in detected unverified facts gaps
        for gap in completeness.get("unverified_facts_missing", []):
            if gap not in missing_info:
                missing_info.append(gap)

        # Validate meaningfulness against existing description
        is_meaningful = is_meaningful_description_improvement(existing_desc, candidate_desc)

        current_html = product.get("descriptionHtml") or ""

        if candidate_desc and is_meaningful:
            from app.agent.recommender import format_rich_description_html
            proposed_html = format_rich_description_html(candidate_desc)
            if proposed_html != current_html:
                return {
                    "field": "descriptionHtml",
                    "status": eval_res["status"],
                    "current_value": current_html,
                    "proposed_value": proposed_html,
                    "reason": result.get("reason") or "Synthesized verified product attributes into a clear customer-facing description.",
                    "missing_information": missing_info,
                    "is_updated": True,
                }

        # Candidate was trivial or empty
        note = "Existing description requires additional verified product details (e.g. features, dimensions, or materials) before a substantive improvement can be made."
        if note not in missing_info:
            missing_info.append(note)

        return {
            "field": "descriptionHtml",
            "status": eval_res["status"],
            "current_value": current_html,
            "proposed_value": None,
            "reason": "No substantive, verified description change can be prepared without additional product specifications.",
            "missing_information": missing_info,
            "is_updated": False,
        }
