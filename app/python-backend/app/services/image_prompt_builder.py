"""
Shared E-Commerce Image Prompt Builder.

Responsibilities:
- Build one consistent, deterministic, store-agnostic commercial studio product
  photography prompt from a product's own verified catalog data:
  title, product type, category, tags, vendor, variant options, and description.
- Use only attributes present in the product data; never invent missing details
  (no hard-coded store, product, category, material, or color lists).
- Express the universal e-commerce photo standard as positive instructions only,
  because Cloudflare FLUX (`@cf/black-forest-labs/flux-1-schnell`) only accepts
  `prompt` (max 2048 chars) and `steps` and does not accept `negative_prompt`.
- Append optional merchant "Additional instructions" after the standard.
- Shared by both the agent chat flows and the Collections flow.
- Read-only: does not call image generation APIs or upload media to Shopify.
"""

from __future__ import annotations

import html
import re
from typing import Any

# Cloudflare @cf/black-forest-labs/flux-1-schnell accepts `prompt` up to 2048 chars.
# Leave headroom below the 2000-char guard used by workflow callers.
MAX_PROMPT_LENGTH = 1950

# Kept for backward compatibility with callers/schema fields expecting this symbol.
# Not appended to FLUX prompts because FLUX Schnell ignores negative prompts.
NEGATIVE_CONSTRAINTS = ""

_WORN_OR_HELD_RE = re.compile(
    r"\b(?:worn\s+(?:by|on|around)|held\s+(?:in|by)\s+(?:a\s+)?(?:hand|hands|person)|on\s+(?:a\s+)?model)\b",
    re.IGNORECASE,
)

_STUDIO_STANDARD_ALONE = (
    "E-commerce studio product photograph. Only the exact described product appears alone "
    "in the frame, centered and completely visible with comfortable even margin on all sides. "
    "Seamless plain light neutral studio background and clean flat surface extending smoothly "
    "edge to edge. Soft even diffused studio lighting with a subtle natural contact shadow "
    "directly beneath the product. Tack-sharp focus, crisp realistic textures, true-to-life "
    "proportions and natural colors matching the product details, square 1:1 composition, "
    "high-resolution commercial catalog photography."
)

_STUDIO_STANDARD_IN_USE = (
    "E-commerce studio product photograph. The exact described product is shown as specified "
    "in the product details, centered and completely visible with comfortable even margin on "
    "all sides. Seamless plain light neutral studio background and clean flat surface extending "
    "smoothly edge to edge. Soft even diffused studio lighting with a subtle natural contact "
    "shadow. Tack-sharp focus, crisp realistic textures, true-to-life proportions and natural "
    "colors matching the product details, square 1:1 composition, high-resolution commercial "
    "catalog photography."
)


def _clean_text(value: Any, max_len: int | None = None) -> str:
    """Normalize whitespace, unescape HTML entities, and strip HTML tags."""
    if value is None:
        return ""
    text = str(value)
    if "<" in text or "&" in text:
        text = re.sub(r"<[^>]+>", " ", text)
        text = html.unescape(text)
    text = " ".join(text.split()).strip()
    if max_len and len(text) > max_len:
        cut = text[:max_len].rsplit(" ", 1)[0].strip()
        text = (cut if cut else text[:max_len].strip()).rstrip(".,;:-")
    return text


def _extract_category_name(product: dict[str, Any], category_override: Any = None) -> str:
    """Extract category full name or name from an override or product dict."""
    source = category_override if category_override is not None else product.get("category")
    if isinstance(source, dict):
        return _clean_text(source.get("fullName") or source.get("name"), 160)
    if isinstance(source, str):
        return _clean_text(source, 160)
    return ""


def _extract_tags(product: dict[str, Any], limit: int = 8) -> str:
    """Format non-empty tags as a concise comma-separated list."""
    raw_tags = product.get("tags")
    if not raw_tags:
        return ""
    if isinstance(raw_tags, str):
        items = [t.strip() for t in raw_tags.split(",")]
    elif isinstance(raw_tags, (list, tuple)):
        items = [_clean_text(t, 60) for t in raw_tags]
    else:
        return ""
    deduped: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not item:
            continue
        key = item.casefold()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
        if len(deduped) >= limit:
            break
    return ", ".join(deduped)


def _extract_variant_options(product: dict[str, Any], limit: int = 6) -> str:
    """Extract verified variant options from Shopify `options` or `variants` fields."""
    grouped: dict[str, list[str]] = {}

    def _add(name: Any, val: Any) -> None:
        clean_name = _clean_text(name, 40)
        clean_val = _clean_text(val, 60)
        if not clean_name or not clean_val:
            return
        # Skip Shopify's placeholder default option.
        if clean_name.casefold() == "title" and clean_val.casefold() == "default title":
            return
        bucket = grouped.setdefault(clean_name, [])
        if clean_val.casefold() not in {v.casefold() for v in bucket} and len(bucket) < 5:
            bucket.append(clean_val)

    raw_options = product.get("options")
    if isinstance(raw_options, list):
        for opt in raw_options:
            if not isinstance(opt, dict):
                continue
            name = opt.get("name")
            values = opt.get("values")
            if isinstance(values, list):
                for val in values:
                    _add(name, val)

    raw_variants = product.get("variants")
    variant_nodes: list[Any] = []
    if isinstance(raw_variants, dict):
        nodes = raw_variants.get("nodes") or raw_variants.get("edges") or []
        for entry in nodes:
            if isinstance(entry, dict) and isinstance(entry.get("node"), dict):
                variant_nodes.append(entry["node"])
            else:
                variant_nodes.append(entry)
    elif isinstance(raw_variants, list):
        variant_nodes = raw_variants

    for var in variant_nodes:
        if not isinstance(var, dict):
            continue
        selected = var.get("selectedOptions")
        if isinstance(selected, list):
            for opt in selected:
                if isinstance(opt, dict):
                    _add(opt.get("name"), opt.get("value"))

    if not grouped:
        return ""

    parts = [f"{name}: {', '.join(vals)}" for name, vals in list(grouped.items())[:limit]]
    return "; ".join(parts)


def _assemble_prompt(
    title: str,
    product_type: str,
    category: str,
    vendor: str,
    options_text: str,
    tags_text: str,
    desc_text: str,
    additional_instructions: str,
) -> str:
    """Assemble the positive-only studio prompt within MAX_PROMPT_LENGTH."""
    combined_for_usage = f"{title} {desc_text}"
    studio_standard = (
        _STUDIO_STANDARD_IN_USE
        if _WORN_OR_HELD_RE.search(combined_for_usage)
        else _STUDIO_STANDARD_ALONE
    )

    subject_parts = [f"Subject: {title}."]
    if product_type:
        subject_parts.append(f"Product type: {product_type}.")
    if category:
        subject_parts.append(f"Category: {category}.")
    if vendor:
        subject_parts.append(f"Brand: {vendor}.")
    if options_text:
        subject_parts.append(f"Options: {options_text}.")
    if tags_text:
        subject_parts.append(f"Attributes: {tags_text}.")

    tail_parts = [studio_standard]
    if additional_instructions:
        tail_parts.append(f"Additional instructions: {additional_instructions}.")

    def _build(desc_value: str, tags_value: str, opts_value: str) -> str:
        s_parts = [f"Subject: {title}."]
        if product_type:
            s_parts.append(f"Product type: {product_type}.")
        if category:
            s_parts.append(f"Category: {category}.")
        if vendor:
            s_parts.append(f"Brand: {vendor}.")
        if opts_value:
            s_parts.append(f"Options: {opts_value}.")
        if tags_value:
            s_parts.append(f"Attributes: {tags_value}.")
        if desc_value:
            s_parts.append(f"Description: {desc_value}.")
        return " ".join(s_parts + tail_parts)

    prompt = _build(desc_text, tags_text, options_text)
    if len(prompt) <= MAX_PROMPT_LENGTH:
        return prompt

    # Trim description first so the subject, studio standard, and additional instructions stay intact.
    if desc_text:
        fixed_len = len(_build("", tags_text, options_text))
        budget = MAX_PROMPT_LENGTH - fixed_len - 16
        if budget > 40:
            trimmed_desc = _clean_text(desc_text, budget)
            prompt = _build(trimmed_desc, tags_text, options_text)
            if len(prompt) <= MAX_PROMPT_LENGTH:
                return prompt
        prompt = _build("", tags_text, options_text)
        if len(prompt) <= MAX_PROMPT_LENGTH:
            return prompt

    # Next trim tags, then options, while preserving studio standard and additional instructions.
    prompt = _build("", "", options_text)
    if len(prompt) <= MAX_PROMPT_LENGTH:
        return prompt

    prompt = _build("", "", "")
    if len(prompt) <= MAX_PROMPT_LENGTH:
        return prompt

    return prompt[:MAX_PROMPT_LENGTH].rsplit(" ", 1)[0].strip()


def build_safe_object_prompt(
    title: str,
    product_type: str = "",
    category: str = "",
) -> str:
    """Build a short, strictly positive studio product prompt from verified fields."""
    clean_title = _clean_text(title, 160) or "Product"
    clean_type = _clean_text(product_type, 100)
    clean_cat = _clean_text(category, 140)
    return _assemble_prompt(
        title=clean_title,
        product_type=clean_type,
        category=clean_cat,
        vendor="",
        options_text="",
        tags_text="",
        desc_text="",
        additional_instructions="",
    )


def build_ecommerce_image_prompt(
    product: dict[str, Any],
    merchant_preferences: str | None = None,
    image_analysis: dict[str, Any] | None = None,
    variation_seed: str | None = None,
    category: Any = None,
) -> dict[str, Any]:
    """
    Build the single shared, deterministic e-commerce studio prompt from a product's
    own catalog data. Used by both agent chat flows and the Collections flow.
    """
    title = _clean_text(product.get("title"), 160) or "Product"
    product_type = _clean_text(product.get("productType"), 100)
    vendor = _clean_text(product.get("vendor"), 100)
    category_name = _extract_category_name(product, category_override=category)
    options_text = _extract_variant_options(product)
    tags_text = _extract_tags(product)

    raw_desc = product.get("descriptionHtml") or product.get("description") or ""
    desc_text = _clean_text(raw_desc, 400)

    extra_parts = [
        _clean_text(merchant_preferences, 400),
        _clean_text(variation_seed, 300),
    ]
    additional_instructions = " ".join(p for p in extra_parts if p).strip().rstrip(".")

    full_prompt = _assemble_prompt(
        title=title,
        product_type=product_type,
        category=category_name,
        vendor=vendor,
        options_text=options_text,
        tags_text=tags_text,
        desc_text=desc_text,
        additional_instructions=additional_instructions,
    )

    from app.agent_guides.seo.generator import _build_clean_alt_text

    alt_text = _build_clean_alt_text(
        "",
        product_title=title,
        vendor=vendor,
        product_type=product_type,
    )

    concept_summary = (
        f"Studio product photograph of {title}, centered and fully visible on a clean "
        "seamless neutral background with soft even lighting and sharp focus."
    )

    return {
        "prompt": full_prompt,
        "negative_prompt": "",
        "alt_text": alt_text,
        "summary": concept_summary,
        "status": "Prompt Generated",
        "prompt_status": "Prompt Generated",
        "is_fallback": False,
    }


async def generate_ai_image_prompt(
    product: dict[str, Any],
    merchant_preferences: str | None = None,
    image_analysis: dict[str, Any] | None = None,
    variation_seed: str | None = None,
    category: Any = None,
) -> dict[str, Any]:
    """
    Async wrapper around the single shared deterministic prompt builder so all flows
    (agent chat proposals, direct generation, and Collections) produce consistent prompts.
    """
    return build_ecommerce_image_prompt(
        product,
        merchant_preferences=merchant_preferences,
        image_analysis=image_analysis,
        variation_seed=variation_seed,
        category=category,
    )
