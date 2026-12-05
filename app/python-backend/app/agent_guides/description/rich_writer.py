"""Richer product description writer (additive module)."""
from __future__ import annotations

import json
import re
from typing import Any

_ALLOWED_TAGS = re.compile(r"</?(?!(?:p|ul|li|strong|em|h2|h3|br)\b)[^>]*>", re.IGNORECASE)
_BLOCKED = re.compile(r"\$\s?\d|\u20b9|\bfree shipping\b|\bguarantee|\bdiscount", re.IGNORECASE)
_SPEC = re.compile(
    r"\b\d+(?:\.\d+)?\s?(?:cm|mm|inch|inches|ft|feet|foot|litres?|liters?|gallons?|kg|lbs?|oz|ounces?)\b|\bzones?\s?\d+",
    re.IGNORECASE,
)


async def generate_rich_description(
    product: dict[str, Any],
    *,
    message: str | None = None,
    store_profile: dict[str, Any] | None = None,
    active_rules: list[str] | None = None,
    target_keywords: list[str] | None = None,
    facts_only: bool = False,
) -> str | None:
    """Return description HTML, or None when the result is not safe to use."""
    from app.agent_guides.description import generator as _g
    from app.agent.recommender import _extract_verified_metafields

    facts: dict[str, Any] = {
        "title": product.get("title") or "",
        "vendor": product.get("vendor") or "",
        "product_type": product.get("productType") or "",
        "category": (product.get("category") or {}).get("fullName") or "",
        "tags": product.get("tags") or [],
        "existing_description": re.sub(r"<[^>]*>", " ", str(product.get("descriptionHtml") or "")).strip(),
    }
    metafields = _extract_verified_metafields(product)
    if metafields:
        facts["metafields"] = metafields
    if message and message.strip():
        facts["merchant_request_context"] = message.strip()
    if active_rules:
        facts["merchant_guidelines"] = active_rules
    if isinstance(store_profile, dict):
        voice = {k: store_profile.get(k) for k in ("brand_voice", "tone", "writing_style", "target_audience") if store_profile.get(k)}
        if voice:
            facts["store_profile"] = voice

    kw_rule = ""
    _kws = [str(k).strip() for k in (target_keywords or []) if str(k).strip()]
    if _kws:
        _sup = ", ".join(_kws[1:4]) or "none"
        kw_rule = (
            f'- Work the primary keyword "{_kws[0]}" into the description naturally: once in the opening paragraph and at most once more. '
            f"Use these supporting keywords only where they read naturally and are true for the product: {_sup}. "
            "Never repeat any keyword more than twice.\n"
        )
    if facts_only:
        kw_rule += "- Use ONLY the facts listed above. Do not add general knowledge about the product or species.\n"

    prompt = f"""You are a senior e-commerce copywriter for a Shopify store.

PRODUCT FACTS (from the store and the merchant):
{json.dumps(facts, ensure_ascii=False, default=str)}

Write a rich, natural, customer-focused product description in HTML.

SOURCES YOU MAY USE, in this order:
1. The facts above. Anything in merchant_request_context, metafields or existing_description is reliable.
2. Widely known, general characteristics of the named product or species (what it is, its typical look, uses and appeal). Write these as general statements about this kind of product.

STRICT RULES:
{kw_rule}- Do not state exact sizes, weights, quantities, pot or packaging details, prices, discounts, shipping, delivery, guarantees or certifications unless they appear in the facts above.
- Do not give care instructions (watering, sunlight, soil) or hardiness or climate claims unless they appear in the facts above.
- Mention the store or vendor name at most once. Do not start with "Discover", "Introducing" or "Welcome".
- No keyword stuffing, no filler, no health or medical claims.

STRUCTURE (HTML only; allowed tags: p, ul, li, strong):
1. One opening <p> of 2-3 sentences: what the product is and why a customer would want it.
2. A <ul> with 4-5 <li> highlights, each starting with a <strong>short label</strong>.
3. One closing <p> of 1-2 sentences.
Length: 110-170 words.

Return JSON only:
{{"description_html": "..."}}"""

    try:
        raw = await _g.generate_gemini_text(prompt)
        data = _g.parse_ai_json(raw) or {}
    except Exception:
        return None

    html_out = _ALLOWED_TAGS.sub("", str(data.get("description_html") or "").strip())
    text_only = re.sub(r"<[^>]*>", " ", html_out)
    if len(text_only.split()) < 60 or _BLOCKED.search(text_only):
        return None
    source_flat = re.sub(r"\s+", "", json.dumps(facts, ensure_ascii=False, default=str)).lower()
    for spec in _SPEC.findall(text_only):
        if re.sub(r"\s+", "", spec).lower() not in source_flat:
            return None
    if not html_out.lstrip().startswith("<"):
        html_out = "<p>" + html_out + "</p>"
    return html_out