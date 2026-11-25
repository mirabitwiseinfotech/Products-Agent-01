"""
SEO metadata generator.

Generates seo.title and seo.description separately. Strictly avoids modifying descriptionHtml.
"""

from __future__ import annotations

import re
from typing import Any

from app.agent.gemini_client import generate_gemini_text
from app.agent.recommender import parse_ai_json
from app.agent_guides.rules import FieldQualityStatus
from app.agent_guides.seo.analyzer import SeoAnalyzer


class SeoGenerator:
    """Generates focused SEO titles and meta descriptions using verified facts."""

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
        analysis = SeoAnalyzer.analyze(product)
        eval_res = analysis["evaluation"]
        title_eval = eval_res["title_evaluation"]
        desc_eval = eval_res["description_evaluation"]

        # If both SEO fields are already good, return no updates
        if not eval_res["needs_improvement"]:
            return {
                "field": "seo",
                "proposed_updates": {},
                "field_reasons": {},
                "is_updated": False,
                "reason": "Existing SEO metadata already meets length and quality recommendations.",
            }

        title = product.get("title") or ""
        vendor = product.get("vendor") or ""
        product_type = product.get("productType") or ""
        tags = product.get("tags") or []

        prompt = f"""
You are a Shopify Search Engine Optimization (SEO) expert.

Generate optimized search engine listing metadata for this product:
- Product Title: {title}
- Brand/Vendor: {vendor}
- Product Type: {product_type}
- Current SEO Title: {title_eval["current_value"]}
- Current SEO Description: {desc_eval["current_value"]}
- Relevant Tags: {tags[:6]}

CRITICAL RULES:
1. Keep the seo_title between 30 and 60 characters. Format cleanly: "[Product Title] | [Brand/Vendor]".
2. Keep the seo_description between 110 and 155 characters. Provide an engaging, factual meta description summarizing what the product is.
3. Suggest ONE primary keyword most relevant to search shoppers looking for this item.
4. Suggest 3 to 5 related keyword suggestions that shoppers search for.
5. Suggest a clean, lowercase URL handle (slug) representing the product without modifying live URLs.
6. Do NOT invent specifications or claims.
7. Output JSON ONLY:
{{
  "seo_title_suggestion": "...",
  "seo_description_suggestion": "...",
  "primary_keyword": "...",
  "related_keywords": ["...", "...", "..."],
  "suggested_handle": "...",
  "reason_title": "...",
  "reason_description": "..."
}}
"""
        raw = await generate_gemini_text(prompt)
        try:
            result = parse_ai_json(raw)
        except Exception:
            result = {}

        proposed_seo = {}
        field_reasons = {}

        # Fallback keywords & handle helpers
        raw_slug = re.sub(r"[^a-z0-9]+", "-", (title or "product").lower()).strip("-")
        primary_kw = str(result.get("primary_keyword") or "").strip() or f"{title}".lower()
        related_kws = result.get("related_keywords")
        if not isinstance(related_kws, list) or len(related_kws) < 3:
            kw_cands = [product_type.lower(), vendor.lower()] + [str(t).lower() for t in tags[:4]]
            related_kws = [k for k in dict.fromkeys(kw_cands) if k and k != primary_kw][:4]
            if len(related_kws) < 3:
                related_kws.append(f"{title.lower()} online")
        suggested_handle = str(result.get("suggested_handle") or "").strip().lower()
        suggested_handle = re.sub(r"[^a-z0-9]+", "-", suggested_handle).strip("-") or raw_slug

        # 1. Title improvement
        if title_eval["needs_improvement"]:
            suggested_title = (result.get("seo_title_suggestion") or "").strip().strip('"\'')
            if suggested_title and len(suggested_title) < 30 and vendor and vendor.lower() not in suggested_title.lower():
                candidate_title = f"{suggested_title} | {vendor}"
                if len(candidate_title) <= 60:
                    suggested_title = candidate_title

            if len(suggested_title) > 60:
                words = suggested_title[:60].split()
                suggested_title = " ".join(words[:-1]) if len(words) > 1 else suggested_title[:60].rstrip()

            title_len = len(suggested_title)
            if suggested_title and suggested_title != title_eval["current_value"]:
                proposed_seo["title"] = suggested_title
                if 30 <= title_len <= 60:
                    field_reasons["seo_title"] = f"Optimized SEO title ({title_len} characters) within recommended 30–60 character range."
                else:
                    field_reasons["seo_title"] = f"SEO title ({title_len} characters; recommended target is 30–60 characters)."
            elif not title_eval["current_value"] and title:
                # Deterministic fallback when AI is empty
                fallback_title = f"{title} | {vendor}" if vendor and vendor.lower() not in title.lower() else title
                if len(fallback_title) > 60:
                    fallback_title = fallback_title[:57].rstrip() + "..."
                fb_len = len(fallback_title)
                proposed_seo["title"] = fallback_title
                if 30 <= fb_len <= 60:
                    field_reasons["seo_title"] = f"Filled missing SEO title ({fb_len} characters) within recommended 30–60 character range using product title and brand."
                else:
                    field_reasons["seo_title"] = f"Filled missing SEO title ({fb_len} characters) using product title and brand."

        # 2. Description improvement
        if desc_eval["needs_improvement"]:
            suggested_desc = (result.get("seo_description_suggestion") or "").strip().strip('"\'')

            # Filter unsupported subjective claims not in product record
            unsupported_claims = [
                "beautiful blooms", "easy-care", "easy care", "durable",
                "top-rated", "best-selling", "luxury", "guaranteed to",
            ]
            facts_corpus = f"{title} {vendor} {product_type} {' '.join(tags)}".lower()
            for claim in unsupported_claims:
                if claim in suggested_desc.lower() and claim not in facts_corpus:
                    suggested_desc = re.sub(re.escape(claim), "", suggested_desc, flags=re.IGNORECASE)
                    suggested_desc = re.sub(r"\s+", " ", suggested_desc).strip()

            if suggested_desc and suggested_desc != desc_eval["current_value"]:
                # Ensure length is clamped safely within 110-155 chars if needed
                if len(suggested_desc) > 155:
                    suggested_desc = suggested_desc[:152].rstrip(" ,;.") + "..."
                desc_len = len(suggested_desc)
                proposed_seo["description"] = suggested_desc
                if 110 <= desc_len <= 155:
                    field_reasons["seo_description"] = f"Formatted search engine meta description ({desc_len} characters) within recommended 110–155 character range."
                else:
                    field_reasons["seo_description"] = f"Search engine meta description ({desc_len} characters; recommended target is 110–155 characters)."
            elif not desc_eval["current_value"] and title:
                # Deterministic fallback when AI is empty or unavailable
                brand_part = f" from {vendor}" if vendor else ""
                fallback_desc = f"Discover the {title}{brand_part}. Explore key features, product details, and store availability online today."
                if len(fallback_desc) > 155:
                    fallback_desc = fallback_desc[:152].rstrip(" ,;.") + "..."
                fb_desc_len = len(fallback_desc)
                proposed_seo["description"] = fallback_desc
                if 110 <= fb_desc_len <= 155:
                    field_reasons["seo_description"] = f"Drafted search engine meta description ({fb_desc_len} characters) within recommended 110–155 character range based on verified product title and brand."
                else:
                    field_reasons["seo_description"] = f"Drafted search engine meta description ({fb_desc_len} characters) based on verified product title and brand."

        is_updated = len(proposed_seo) > 0
        if is_updated:
            field_reasons["seo_keywords"] = (
                f"Primary target keyword: '{primary_kw}'. "
                f"Related search terms: {', '.join(related_kws)}. "
                f"Suggested URL handle: '{suggested_handle}' (URL handle is suggested for merchant reference and will not be changed automatically)."
            )

        seo_meta = {
            "primary_keyword": primary_kw,
            "related_keywords": related_kws,
            "suggested_handle": suggested_handle,
            "handle_notice": "Suggested URL handle only; live Shopify product URL handle is not modified automatically.",
        }

        return {
            "field": "seo",
            "status": "improved" if is_updated else "unchanged",
            "proposed_updates": {"seo": proposed_seo} if is_updated else {},
            "field_reasons": field_reasons,
            "seo_metadata": seo_meta,
            "is_updated": is_updated,
            "current_values": {
                "seo_title": title_eval["current_value"],
                "seo_description": desc_eval["current_value"],
            },
        }
