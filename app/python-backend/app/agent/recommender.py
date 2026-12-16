
import html
import json
import re

from app.agent.gemini_client import generate_gemini_text


def clean_description(text: str) -> str:
    """Keep only customer-facing description text."""

    if not text:
        return ""

    text = re.sub(r"```(?:html|text)?", "", text, flags=re.IGNORECASE)
    text = text.replace("```", "").strip()

    unwanted_sections = [
        "merchant information needed",
        "missing information",
        "information needed from merchant",
        "additional information required",
        "internal notes",
    ]

    lower_text = text.lower()

    positions = [
        lower_text.find(section)
        for section in unwanted_sections
        if lower_text.find(section) >= 0
    ]

    if positions:
        text = text[:min(positions)]

    # Filter out metadata filler artifacts
    text = re.sub(r"\bavailable at a price of\s+[0-9.$]+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\boffered by\s+[a-zA-Z0-9_\-\s]+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\bDefault Title\b", "", text, flags=re.IGNORECASE)

    # Clean dangling copula / incomplete sentence endings caused by stripping or bad AI output
    text = re.sub(r"\s+\b(?:is|are|was|were|features|has|with|a|an|the)\s*\.", ".", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+\b(?:is|are|was|were|features|has|with|a|an|the)\s*$", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(?:is|are|was|were|features|has|with|a|an|the)\s*\.\s*", ". ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+\.", ".", text)
    text = re.sub(r"\.{2,}", ".", text)

    lines = []

    for line in text.splitlines():
        line = line.strip()

        if not line:
            continue

        if line.lower() in {
            "description:",
            "product description:",
            "improved description:",
            "customer-facing description:",
        }:
            continue

        is_bullet = bool(re.match(r"^[-*•]\s*", line))
        line = re.sub(r"^[-*•]\s*", "- " if is_bullet else "", line)
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = line.replace("**", "").replace("__", "")
        line = re.sub(r"\b(?:is|are|was|were|features|has|with|a|an|the)\s*\.?$", "", line, flags=re.IGNORECASE).strip()
        if not line or line in {".", ",", ";", "-"}:
            continue

        lines.append(line)

    return "\n".join(lines).strip()


_SEO_IMPROVES_DESCRIPTION = True  # False: SEO proposals never draft a description
_SEO_DESCRIPTION_FACTS_ONLY = False  # True: description drafts may use only Shopify facts
_SEO_DESCRIPTION_PASS_POINTS = 14  # of 17: descriptions scoring at least this are left alone


def format_rich_description_html(text: str) -> str:
    """Convert text with paragraphs and bullet points into clean, valid Shopify HTML."""
    if not text:
        return ""
    text = text.strip()
    if re.search(r"<(?:p|ul|li|div|br)[^>]*>", text, re.IGNORECASE):
        return text

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    html_parts = []
    current_list_items = []

    def flush_list():
        nonlocal current_list_items
        if current_list_items:
            items_str = "".join(f"<li>{html.escape(item)}</li>" for item in current_list_items)
            html_parts.append(f"<ul>{items_str}</ul>")
            current_list_items = []

    for line in lines:
        bullet_match = re.match(r"^[-*•]\s+(.*)$", line)
        if bullet_match:
            current_list_items.append(bullet_match.group(1).strip())
        else:
            flush_list()
            html_parts.append(f"<p>{html.escape(line)}</p>")

    flush_list()
    return "".join(html_parts) if html_parts else f"<p>{html.escape(text)}</p>"


def text_to_html(text: str) -> str:
    """Convert customer-facing text into safe paragraph HTML."""

    if not text:
        return ""

    text = html.unescape(str(text))
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    if not text:
        return ""

    return f"<p>{html.escape(text)}</p>"


def is_meaningful_description_improvement(current_desc: str, proposed_desc: str) -> bool:
    """
    Check if the proposed description is a substantive improvement rather than
    a trivial rewording, capitalization change, or minor stopword swap.
    """
    if not proposed_desc or not proposed_desc.strip():
        return False
    if not current_desc or not current_desc.strip():
        return True

    def _normalize_tokens(text: str) -> list[str]:
        clean = re.sub(r"<[^>]*>", " ", text)
        clean = html.unescape(clean)
        tokens = re.findall(r"\b[a-z0-9]+\b", clean.lower())
        stopwords = {"a", "an", "the"}
        return [t for t in tokens if t not in stopwords]

    tokens_curr = _normalize_tokens(current_desc)
    tokens_prop = _normalize_tokens(proposed_desc)

    if not tokens_prop:
        return False
    if not tokens_curr:
        return True

    # If normalized tokens are identical (ignoring articles/case)
    if tokens_curr == tokens_prop:
        return False

    set_curr = set(tokens_curr)
    set_prop = set(tokens_prop)

    # If vocabulary is identical with minor reordering/length difference
    if set_curr == set_prop and abs(len(tokens_curr) - len(tokens_prop)) <= 2:
        return False

    intersection = len(set_curr & set_prop)
    union = len(set_curr | set_prop)
    similarity = intersection / union if union > 0 else 1.0

    # If 85%+ vocabulary match and word count difference is <= 3, treat as trivial
    if similarity >= 0.85 and abs(len(tokens_curr) - len(tokens_prop)) <= 3:
        return False

    # Do not overwrite a detailed existing description (20+ words) with a short generic template or stub
    if len(tokens_curr) >= 20 and len(tokens_prop) < len(tokens_curr) * 0.75:
        return False

    # Reject proposed descriptions that look like robotic metadata templates (e.g. "[Title] by [Vendor]. Product type: ...")
    clean_prop_lower = proposed_desc.lower()
    if "product type:" in clean_prop_lower or "vendor:" in clean_prop_lower or "sku:" in clean_prop_lower:
        return False
    if len(tokens_curr) >= 15 and len(tokens_prop) < 25:
        return False

    return True


def suggest_store_aligned_tags(
    product: dict,
    store_profile: dict | None = None,
    raw_suggested_tags: list | None = None,
) -> list[str]:
    """
    Generate relevant tags strictly based on verified product information,
    preferring existing store vocabulary and avoiding unsupported attributes.
    """
    current_tags = product.get("tags") or []
    existing_tag_set = {str(t).lower(): str(t) for t in current_tags}

    store_vocab = {}
    if store_profile and isinstance(store_profile, dict):
        vocab_list = (
            store_profile.get("existing_tags")
            or store_profile.get("tag_vocabulary")
            or store_profile.get("store_tags")
            or []
        )
        for t in vocab_list:
            if isinstance(t, str) and t.strip():
                store_vocab[t.strip().lower()] = t.strip()

    candidates = []

    # 1. Product type
    ptype = (product.get("productType") or "").strip()
    if ptype and len(ptype) >= 2:
        candidates.append(ptype)

    # 2. Category name tokens (ignore placeholder categories like Uncategorized)
    cat_fullName = ((product.get("category") or {}).get("fullName") or "").strip()
    if cat_fullName:
        for part in cat_fullName.split(">"):
            p = part.strip()
            if p and len(p) >= 3 and p.lower() not in {"home", "goods", "general", "uncategorized", "none", "n/a", "default"}:
                candidates.append(p)

    # 3. Vendor / Brand (skip generic placeholders)
    vendor = (product.get("vendor") or "").strip()
    if vendor and vendor.lower() not in {"unknown", "default", "vendor", "uncategorized", "none"} and len(vendor) >= 2:
        candidates.append(vendor)

    # 4. Product Title significant tokens (only if not already covered by an existing multi-word tag)
    existing_words_joined = " ".join(existing_tag_set.keys())
    title = (product.get("title") or "").strip()
    if title:
        for w in title.split():
            clean_w = re.sub(r"[^a-zA-Z0-9]", "", w)
            if (
                len(clean_w) >= 4
                and clean_w.lower() not in {"with", "from", "inch", "pack", "size", "best", "good", "uncategorized"}
                and clean_w.lower() not in existing_words_joined
            ):
                candidates.append(clean_w.title())

    # 5. Raw suggested tags from AI if provided
    if raw_suggested_tags and isinstance(raw_suggested_tags, list):
        for t in raw_suggested_tags:
            if isinstance(t, str) and t.strip() and t.strip().lower() not in {"uncategorized", "none", "n/a", "unknown"}:
                candidates.append(t.strip())

    # Reconcile candidates against store vocabulary or format cleanly
    result_tags = list(current_tags)
    for c in candidates:
        c_clean = c.strip()
        c_lower = c_clean.lower()
        if not c_clean or c_lower in existing_tag_set:
            continue
        # If matches store vocabulary case-insensitively, use store exact casing
        if c_lower in store_vocab:
            aligned_tag = store_vocab[c_lower]
        else:
            aligned_tag = c_clean.title() if c_clean.islower() else c_clean
        result_tags.append(aligned_tag)
        existing_tag_set[c_lower] = aligned_tag

    return result_tags[:12]


def parse_ai_json(text: str) -> dict:
    """Parse a JSON object returned by the AI."""

    text = (text or "").strip()

    text = re.sub(
        r"^```(?:json)?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\s*```$", "", text)

    start = text.find("{")
    end = text.rfind("}")

    if start < 0 or end < start:
        raise ValueError("AI did not return valid JSON suggestions.")

    try:
        result = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError("AI returned invalid JSON.") from exc

    if not isinstance(result, dict):
        raise ValueError("AI response must be a JSON object.")

    return result


def _extract_verified_metafields(product: dict, limit: int = 12) -> list[dict]:
    """Extract non-empty verified product metafields cleanly."""
    raw = product.get("metafields")
    nodes = raw.get("nodes", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    extracted = []
    for item in nodes:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        val = str(item.get("value") or "").strip()
        if not key or not val:
            continue
        ns = str(item.get("namespace") or "").strip()
        extracted.append({
            "namespace": ns,
            "key": key,
            "value": val[:200],
        })
        if len(extracted) >= limit:
            break
    return extracted


def validate_seo_and_title_fields(
    product: dict,
    *,
    seo_title: str | None = None,
    seo_description: str | None = None,
    proposed_title: str | None = None,
    truncate_long_values: bool = True,
) -> dict:
    """
    Validate SEO title, SEO meta description, and proposed product title before saving proposals.
    Enforces bounds, strips HTML/placeholders/unsupported claims, and rejects trivial/invalid values.
    """
    title = str(product.get("title") or "").strip()
    vendor = str(product.get("vendor") or "").strip()
    product_type = str(product.get("productType") or "").strip()
    tags = product.get("tags") or []
    existing_desc = html.unescape(re.sub(r"<[^>]*>", " ", str(product.get("descriptionHtml") or "")))
    facts_corpus = f"{title} {vendor} {product_type} {' '.join(str(t) for t in tags)} {existing_desc}".lower()

    placeholder_tokens = {"tbd", "n/a", "none", "null", "placeholder", "test product", "sample product"}
    unsupported_claims = [
        "beautiful blooms", "easy-care", "easy care", "durable",
        "top-rated", "best-selling", "luxury", "guaranteed to",
        "guaranteed ranking", "rank #1", "#1 on google", "top ranked on google",
        "high search volume", "monthly searches", "low cpc", "high cpc",
        "low competition", "100% trending", "trending #1",
    ]

    def _clean_text(val: str | None) -> str:
        text = html.unescape(re.sub(r"<[^>]*>", " ", str(val or "")))
        return re.sub(r"\s+", " ", text).strip().strip('"\'')

    def _strip_unsupported(text: str) -> str:
        for claim in unsupported_claims:
            if claim in text.lower() and claim not in facts_corpus:
                text = re.sub(re.escape(claim), "", text, flags=re.IGNORECASE)
                text = re.sub(r"\s+", " ", text).strip(" ,;-")
        return text

    validated_seo_title = None
    if seo_title is not None:
        cand = _strip_unsupported(_clean_text(seo_title))
        if cand and cand.lower() not in placeholder_tokens and len(cand) >= 4:
            if truncate_long_values and len(cand) > 70:
                words = cand[:68].split()
                cand = " ".join(words[:-1]) if len(words) > 1 else cand[:68].rstrip()
            validated_seo_title = cand

    validated_seo_desc = None
    if seo_description is not None:
        cand = _strip_unsupported(_clean_text(seo_description))
        if cand and cand.lower() not in placeholder_tokens and len(cand) >= 20:
            if truncate_long_values and len(cand) > 160:
                words = cand[:156].split()
                truncated = " ".join(words[:-1]) if len(words) > 1 else cand[:156].rstrip(" ,;.")
                cand = truncated.rstrip(" ,;.") + "..."
            validated_seo_desc = cand

    validated_title = None
    if proposed_title is not None:
        cand = _strip_unsupported(_clean_text(proposed_title))
        if cand and cand.lower() not in placeholder_tokens and 3 <= len(cand) <= 100 and re.search(r"[a-zA-Z0-9]", cand):
            validated_title = cand

    return {
        "seo_title": validated_seo_title,
        "seo_description": validated_seo_desc,
        "title": validated_title,
    }


def build_verified_product_facts(product: dict) -> dict:
    """Pass actual Shopify facts to the AI, not invented facts."""

    variants = (product.get("variants") or {}).get("nodes", [])
    images = (product.get("images") or {}).get("nodes", [])
    category = product.get("category") or {}
    seo = product.get("seo") or {}
    metafields = _extract_verified_metafields(product)

    variant_facts = []
    for variant in variants:
        if not isinstance(variant, dict):
            continue
        v_entry = {
            "title": variant.get("title") if (variant.get("title") or "").strip().lower() not in {"default title", "default"} else "",
            "requires_shipping": variant.get("requiresShipping"),
        }
        if variant.get("weight") is not None:
            v_entry["weight"] = variant.get("weight")
            v_entry["weight_unit"] = variant.get("weightUnit")
        variant_facts.append(v_entry)

    facts = {
        "id": product.get("id"),
        "title": product.get("title"),
        "vendor": product.get("vendor"),
        "product_type": product.get("productType"),
        "category": category.get("fullName"),
        "tags": product.get("tags") or [],
        "existing_description": product.get("descriptionHtml") or "",
        "seo_title": seo.get("title"),
        "seo_description": seo.get("description"),
        "images": [
            {
                "alt_text": image.get("altText"),
            }
            for image in images
        ],
        "variants": variant_facts,
    }
    if metafields:
        facts["metafields"] = metafields
    return facts


_PACK_QUANTITY_RE = re.compile(
    r"\b(?:pack\s+of\s+\d+|\d+\s*(?:seeds|pcs|pieces|pack|ml|l|g|kg|oz|lb|cm|inch|inches|tablets|capsules))\b",
    re.IGNORECASE,
)
_USE_CASE_RE = re.compile(
    r"\b(?:for|ideal for|suited for|perfect for|designed for)\s+([^.;!\n]{4,90})",
    re.IGNORECASE,
)
_VERIFIED_DIFFERENTIATOR_TERMS = (
    "organic", "non-gmo", "heirloom", "handcrafted", "handmade", "stainless steel",
    "carbon steel", "terracotta", "ceramic", "cotton", "bamboo", "drainage hole",
    "nursery pot", "waterproof", "wireless", "rechargeable",
)


def extract_verified_product_attributes(product: dict) -> dict:
    """
    Dynamically extract structured commercial attributes from live Shopify fields
    without assuming category-specific fields or inventing missing facts.
    """
    title = str(product.get("title") or "").strip()
    vendor = str(product.get("vendor") or "").strip()
    product_type = str(product.get("productType") or "").strip()
    category = str(((product.get("category") or {}).get("fullName") or "")).strip()
    tags = [str(t).strip() for t in (product.get("tags") or []) if str(t).strip()]
    plain_desc = html.unescape(re.sub(r"<[^>]*>", " ", str(product.get("descriptionHtml") or "")))
    plain_desc = re.sub(r"\s+", " ", plain_desc).strip()
    metafields = _extract_verified_metafields(product)
    variants = (product.get("variants") or {}).get("nodes", [])

    variant_options: list[str] = []
    weights: list[str] = []
    for v in variants:
        if not isinstance(v, dict):
            continue
        vt = str(v.get("title") or "").strip()
        if vt and vt.lower() not in {"default title", "default"}:
            variant_options.append(vt)
        if v.get("weight") is not None:
            weights.append(f"{v['weight']} {v.get('weightUnit') or ''}".strip())

    corpus = " ".join([
        title,
        product_type,
        " ".join(tags),
        plain_desc,
        " ".join(variant_options),
        " ".join(f"{m.get('key', '')} {m.get('value', '')}" for m in metafields),
    ])

    pack_matches = list(dict.fromkeys(m.strip() for m in _PACK_QUANTITY_RE.findall(corpus)))
    use_cases = list(dict.fromkeys(m.strip(" ,") for m in _USE_CASE_RE.findall(plain_desc)))[:4]
    corpus_lower = corpus.casefold()
    verified_differentiators = [
        term for term in _VERIFIED_DIFFERENTIATOR_TERMS if term in corpus_lower
    ]

    missing_recommended: list[str] = []
    if not pack_matches and not weights and not variant_options:
        missing_recommended.append("pack quantity, size, or weight")
    if not verified_differentiators:
        missing_recommended.append("material, variety, or key product differentiator")
    if not use_cases and not plain_desc:
        missing_recommended.append("product description and customer use cases")

    return {
        "brand": vendor or None,
        "product_type": product_type or None,
        "category": category if category and category.lower() != "uncategorized" else None,
        "pack_quantity_or_size": pack_matches,
        "weights": list(dict.fromkeys(weights)),
        "variant_options": list(dict.fromkeys(variant_options)),
        "intended_use": use_cases,
        "verified_differentiators": verified_differentiators,
        "metafields": metafields,
        "missing_recommended_attributes": missing_recommended,
    }


def _empty_suggestions() -> dict:
    """Return a consistent empty suggestion structure."""

    return {
        "title_suggestion": "",
        "description_suggestion": "",
        "product_type_suggestion": "",
        "category_suggestion": "",
        "tags_suggestion": [],
        "seo_title_suggestion": "",
        "seo_description_suggestion": "",
        "image_alt_suggestions": [],
        "missing_information": [],
        "explanations": [],
    }


def _get_safe_verified_claims(evidence: dict) -> list:
    """
    Extract facts accepted by the evidence validator.

    The validator must already have checked source content and product
    identity. This function applies additional structural checks.
    """

    if (
        evidence.get("validation_status") != "review_required"
        or evidence.get("product_identity_match") is not True
    ):
        return []

    verified_facts = evidence.get("verified_facts", [])

    if not isinstance(verified_facts, list):
        return []

    safe_claims = []

    for item in verified_facts:
        if not isinstance(item, dict):
            continue

        fact = item.get("fact")
        source_urls = item.get("source_urls")

        if not isinstance(fact, str) or not fact.strip():
            continue

        if not isinstance(source_urls, list) or not source_urls:
            continue

        # Only accept claims with at least one non-empty source URL.
        valid_sources = [
            url.strip()
            for url in source_urls
            if isinstance(url, str) and url.strip()
        ]

        if not valid_sources:
            continue

        safe_claims.append(fact.strip())

    return list(dict.fromkeys(safe_claims))


async def generate_product_suggestions(
    product: dict,
    evidence: dict | None = None,
    store_profile: dict | None = None,
    active_rules: list[str] | None = None,
    relevant_memories: list[dict] | None = None,
    prompt_context: str | None = None,
) -> dict:
    """
    Generate safe product suggestions.

    When evidence is supplied, use only validated, product-matched
    research. Do not manufacture product copy from Shopify identity fields.

    When evidence is omitted, retain the legacy Gemini suggestion path.
    Integrates dynamic store profile, active merchant rules, and relevant memories
    without hardcoding any industry-specific rules or product categories.
    """

    facts = build_verified_product_facts(product)

    business_context_str = ""
    context_lines = []

    if store_profile and isinstance(store_profile, dict):
        b_name = store_profile.get("business_name") or ""
        b_cat = store_profile.get("business_category") or ""
        cat_status = store_profile.get("category_status", "confirmed")
        cat_note = f" (Catalog suggestion: {b_cat})" if cat_status == "suggested" else f" ({b_cat})"
        rules = list(store_profile.get("rules") or [])
        prefs = store_profile.get("merchant_preferences") or {}

        if b_name:
            context_lines.append(f"Store Name: {b_name}")
        if b_cat:
            context_lines.append(f"Industry / Category: {b_cat}{cat_note}")
        if prefs:
            context_lines.append(f"Merchant Preferences: {json.dumps(prefs)}")

        # Merge active rules from parameter or database lookup
        combined_rules = list(rules)
        if active_rules:
            for r in active_rules:
                if r and r not in combined_rules:
                    combined_rules.append(r)

        # Dynamic memory & rules lookup if (application_id, shop_domain) present and not pre-fetched
        app_id = store_profile.get("application_id")
        shop = store_profile.get("shop_domain")
        fetched_memories = list(relevant_memories or [])
        if app_id and shop and not active_rules and not relevant_memories:
            try:
                from app.agent.memory_service import retrieve_store_context_for_product
                ctx = retrieve_store_context_for_product(app_id, shop, product=product)
                for r in ctx.get("active_rules") or []:
                    if r and r not in combined_rules:
                        combined_rules.append(r)
                if ctx.get("relevant_memories"):
                    fetched_memories.extend(ctx["relevant_memories"])
            except Exception:
                pass

        if combined_rules:
            context_lines.append("Store-Specific Merchant Rules & Policies:")
            for r in combined_rules:
                context_lines.append(f"- {r}")

        if fetched_memories:
            context_lines.append("Relevant Store Memory & Learned Merchant Preferences:")
            for m in fetched_memories:
                m_title = m.get("title") or "Merchant Preference"
                m_content = m.get("content") or ""
                context_lines.append(f"- [{m_title}]: {m_content}")

    elif active_rules or relevant_memories:
        if active_rules:
            context_lines.append("Store-Specific Merchant Rules & Policies:")
            for r in active_rules:
                context_lines.append(f"- {r}")
        if relevant_memories:
            context_lines.append("Relevant Store Memory & Learned Merchant Preferences:")
            for m in relevant_memories:
                m_title = m.get("title") or "Merchant Preference"
                m_content = m.get("content") or ""
                context_lines.append(f"- [{m_title}]: {m_content}")

    if prompt_context:
        context_lines.append(prompt_context.strip())

    if context_lines:
        business_context_str = "\nSTORE BUSINESS CONTEXT & ACTIVE GUIDELINES:\n" + "\n".join(context_lines) + "\n"

    # Shopify-data-only proposals may use Gemini to improve wording, but
    # the prompt is restricted to the supplied Shopify fields and does not
    # claim external research or verified facts.
    if (
        evidence is None
        or evidence.get("validation_status") == "shopify_data_only"
    ):
        from app.agent.system_instructions import build_shopify_only_suggestion_instructions

        prompt = build_shopify_only_suggestion_instructions(
            facts=facts,
            business_context_str=business_context_str,
        )

        raw = await generate_gemini_text(prompt)
        result = parse_ai_json(raw)

        description = clean_description(
            str(result.get("description_suggestion") or "")
        )
        from app.agent_guides.seo.qualifiers import detect_description_material_or_type_conflict
        desc_conflicts = detect_description_material_or_type_conflict(description, product)
        if desc_conflicts:
            retry_prompt = (
                f"{prompt}\n\n"
                f"CRITICAL FACTUAL CONSTRAINT: Your previous description mentioned unverified material/stone/type "
                f"word(s): {', '.join(desc_conflicts)}. Regenerate the JSON using ONLY the verified material, "
                f"stone, and product type present in the Shopify product record ({product.get('title')!r})."
            )
            try:
                retry_raw = await generate_gemini_text(retry_prompt)
                retry_result = parse_ai_json(retry_raw)
                if isinstance(retry_result, dict):
                    retry_desc = clean_description(str(retry_result.get("description_suggestion") or ""))
                    if not detect_description_material_or_type_conflict(retry_desc, product):
                        description = retry_desc
                        result = retry_result
                    else:
                        description = ""
            except Exception:
                description = ""
        validated_meta = validate_seo_and_title_fields(
            product,
            seo_title=result.get("seo_title_suggestion"),
            seo_description=result.get("seo_description_suggestion"),
            proposed_title=result.get("title_suggestion"),
        )

        return {
            "product_id": product.get("id"),
            "product_title": product.get("title"),
            "title_suggestion": validated_meta.get("title") or "",
            "description_suggestion": description,
            "product_type_suggestion": str(
                result.get("product_type_suggestion") or ""
            ).strip(),
            "category_suggestion": str(
                result.get("category_suggestion") or ""
            ).strip(),
            "tags_suggestion": (
                result.get("tags_suggestion")
                if isinstance(result.get("tags_suggestion"), list)
                else []
            ),
            "seo_title_suggestion": validated_meta.get("seo_title") or "",
            "seo_description_suggestion": validated_meta.get("seo_description") or "",
            "image_alt_suggestions": (
                result.get("image_alt_suggestions")
                if isinstance(result.get("image_alt_suggestions"), list)
                else []
            ),
            "missing_information": (
                result.get("missing_information")
                if isinstance(result.get("missing_information"), list)
                else []
            ),
            "explanations": (
                result.get("explanations")
                if isinstance(result.get("explanations"), list)
                else []
            ),
        }

    # Validated external evidence remains handled conservatively below.
    if not isinstance(evidence, dict):
        evidence = {}

    result = _empty_suggestions()

    safe_claims = _get_safe_verified_claims(evidence)

    existing_description = str(
        facts.get("existing_description") or ""
    )

    existing_text = html.unescape(existing_description)
    existing_text = re.sub(r"<[^>]*>", " ", existing_text)
    existing_text = re.sub(r"\s+", " ", existing_text).strip()

    # Only add verified claims that are not already in the description.
    new_claims = [
        claim
        for claim in safe_claims
        if claim.casefold() not in existing_text.casefold()
    ]

    if new_claims:
        result["description_suggestion"] = " ".join(
            part
            for part in [existing_text, *new_claims]
            if part
        )

        result["explanations"] = [
            "Only validated, product-matched research facts were used.",
            "No unsupported product specifications or marketing claims were added.",
        ]

    title = str(facts.get("title") or "").strip()
    existing_seo_title = str(facts.get("seo_title") or "").strip()
    if title and not existing_seo_title:
        result["seo_title_suggestion"] = title
        result["explanations"].append(
            "Uses the verified Shopify product title to fill the missing SEO title."
        )

    existing_seo_description = str(facts.get("seo_description") or "").strip()
    if existing_text and not existing_seo_description:
        seo_text = re.sub(r"\s+", " ", existing_text).strip()
        if seo_text:
            result["seo_description_suggestion"] = (
                seo_text[:157].rstrip(" .,;:") + "..."
                if len(seo_text) > 160
                else seo_text
            )
            result["explanations"].append(
                "Reuses only the existing Shopify description to fill missing SEO metadata."
            )

    missing_information = evidence.get("missing_information", [])
    result["missing_information"] = (
        list(missing_information)
        if isinstance(missing_information, list)
        else []
    )
    if not existing_text and not safe_claims:
        result["missing_information"].append(
            "Provide accurate product features or specifications before drafting a new product description."
        )

    if not result["explanations"]:
        result["explanations"].append(
            "No safe field changes were found from the available Shopify data and validated research."
        )

    return {
        "product_id": product.get("id"),
        "product_title": product.get("title"),
        "title_suggestion": result["title_suggestion"],
        "description_suggestion": clean_description(
            result["description_suggestion"]
        ),
        "product_type_suggestion": result["product_type_suggestion"],
        "category_suggestion": result["category_suggestion"],
        "tags_suggestion": result["tags_suggestion"],
        "seo_title_suggestion": result["seo_title_suggestion"],
        "seo_description_suggestion": result["seo_description_suggestion"],
        "image_alt_suggestions": result["image_alt_suggestions"],
        "missing_information": result["missing_information"],
        "explanations": result["explanations"],
    }


def _evaluate_quality_guidance(product: dict, evidence: dict | None = None) -> dict:
    try:
        from app.agent_guides.dispatcher import get_guidance_dispatcher
        return get_guidance_dispatcher().evaluate_product(product, evidence=evidence)
    except Exception:
        return {}


async def prepare_description_proposal(
    product: dict,
    evidence: dict | None = None,
    store_profile: dict | None = None,
    active_rules: list[str] | None = None,
    relevant_memories: list[dict] | None = None,
    prompt_context: str | None = None,
    improvement_type: str | None = None,
    target_fields: list[str] | None = None,
    message: str | None = None,
    shop_domain: str | None = None,
    seo_mode: str | None = None,
) -> dict:
    """
    Prepare a product proposal using validated evidence and specific target fields.

    Supports distinct workflows:
    - image inspection and improvement
    - description improvement
    - SEO improvement
    - tags and product type improvement
    - combined full improvement

    This function does not update Shopify. It only prepares a pending
    proposal for later individual merchant approval.
    """

    if not isinstance(evidence, dict):
        evidence = {}

    _seo_fail_reason = None

    # Determine which fields to target based on improvement_type
    effective_improvement = (improvement_type or "").strip().lower()
    fields_to_change = set(target_fields or [])

    if effective_improvement == "image":
        fields_to_change = {"media"}
    elif effective_improvement == "description":
        fields_to_change = {"descriptionHtml"}
    elif effective_improvement == "seo":
        fields_to_change = {"seo"}
    elif effective_improvement == "title":
        fields_to_change = {"title"}
    elif effective_improvement == "tags":
        fields_to_change = {"tags"}
    elif effective_improvement == "tags_and_type":
        fields_to_change = {"tags", "productType"}
    elif effective_improvement in {"image_and_description", "image_description"}:
        fields_to_change = {"descriptionHtml", "media"}
    elif effective_improvement in {"description_and_seo", "description_seo"}:
        fields_to_change = {"descriptionHtml", "seo"}
    elif effective_improvement in {"combined", "all", "improve_all", "improve_all_issues"}:
        fields_to_change = set(target_fields) if target_fields else {"descriptionHtml", "seo", "tags", "title", "media"}
    elif not fields_to_change:
        msg_lower = (message or "").lower()
        if re.search(r"\b(all issues|all catalog fields|all fields|everything|improve all)\b", msg_lower):
            fields_to_change = {"descriptionHtml", "seo", "tags", "title", "media"}
        elif re.search(r"\b(description|descriptions|copy|writeup)\b", msg_lower) and not re.search(r"\b(seo|meta|all|everything)\b", msg_lower):
            fields_to_change = {"descriptionHtml"}
        elif re.search(r"\b(seo|meta|search engine)\b", msg_lower) and not re.search(r"\b(description|descriptions|copy|writeup|all|everything)\b", msg_lower):
            fields_to_change = {"seo"}
        elif re.search(r"\b(titles?|headline|product name)\b", msg_lower) and not re.search(r"\b(?:meta|seo)\b", msg_lower):
            fields_to_change = {"title"}
        elif re.search(r"\b(image|images|photos?|pictures?)\b", msg_lower):
            fields_to_change = {"media"}
        elif re.search(r"\btags?\b", msg_lower) and not re.search(r"\bmeta\b", msg_lower):
            fields_to_change = {"tags"}
        else:
            fields_to_change = {"descriptionHtml", "seo"}

    # Strict intent safeguards: keep field workflows strictly separated
    msg_lower = (message or "").lower()
    if re.search(r"\b(description|descriptions|copy|writeup)\b", msg_lower) and not re.search(r"\b(seo|meta|all|everything|all issues)\b", msg_lower):
        fields_to_change.discard("seo")
        fields_to_change.discard("media")
        fields_to_change.discard("title")
        fields_to_change.discard("tags")
    if re.search(r"\b(seo|meta|search engine)\b", msg_lower) and not re.search(r"\b(description|descriptions|copy|writeup|all|everything|all issues)\b", msg_lower):
        fields_to_change.discard("descriptionHtml")
        fields_to_change.discard("media")
        fields_to_change.discard("title")
        fields_to_change.discard("tags")
    if re.search(r"\b(image|images|photos?|pictures?)\b", msg_lower) and not re.search(r"\b(description|descriptions|copy|seo|all|everything|all issues)\b", msg_lower):
        fields_to_change.discard("descriptionHtml")
        fields_to_change.discard("seo")
        fields_to_change.discard("title")
        fields_to_change.discard("tags")
    if re.search(r"\b(titles?|headline|product name)\b", msg_lower) and not re.search(r"\b(?:meta|seo)\b", msg_lower) and not re.search(r"\b(description|descriptions|copy|seo|all|everything|all issues)\b", msg_lower):
        fields_to_change.discard("descriptionHtml")
        fields_to_change.discard("seo")
        fields_to_change.discard("media")
        fields_to_change.discard("tags")
    if re.search(r"\btags?\b", msg_lower) and not re.search(r"\bmeta\b", msg_lower) and not re.search(r"\b(description|descriptions|copy|seo|all|everything|all issues)\b", msg_lower):
        fields_to_change.discard("descriptionHtml")
        fields_to_change.discard("seo")
        fields_to_change.discard("media")
        fields_to_change.discard("title")

    # Conflict detection between title and description
    from app.agent.workflows.product_matcher import detect_title_description_conflict
    conflict = detect_title_description_conflict(product.get("title"), product.get("descriptionHtml"))
    if conflict.get("conflict") and "descriptionHtml" in fields_to_change:
        current_seo = product.get("seo") or {}
        current_values = {
            "title": product.get("title") or "",
            "descriptionHtml": product.get("descriptionHtml") or "",
            "productType": product.get("productType") or "",
            "tags": product.get("tags") or [],
            "seo_title": current_seo.get("title") or "",
            "seo_description": current_seo.get("description") or "",
        }
        return {
            "status": "needs_information",
            "approval_status": "needs_information",
            "lifecycle_status": "needs_information",
            "product_id": product.get("id"),
            "product_title": product.get("title"),
            "proposed_updates": {},
            "current_values": current_values,
            "missing_information": [conflict["reason"]],
            "field_reasons": {"conflict": conflict["reason"]},
            "reason": conflict["reason"],
            "is_updated": False,
        }

    # Quality check: evaluate whether requested fields are already good/excellent
    from app.agent_guides.description.evaluator import DescriptionEvaluator
    from app.agent_guides.seo.evaluator import SeoEvaluator
    from app.agent_guides.title.evaluator import TitleEvaluator

    desc_eval = DescriptionEvaluator.evaluate(product, evidence=evidence)
    seo_eval = SeoEvaluator.evaluate(product)
    title_eval = TitleEvaluator.evaluate(product)

    is_force_rewrite = bool(
        message and re.search(r"\b(rewrite|replace|regenerate|redo|force)\b", message, re.IGNORECASE)
    )

    already_good_explanations = []

    # Preserve already good description
    if "descriptionHtml" in fields_to_change and not is_force_rewrite:
        if desc_eval.get("is_already_good") or desc_eval.get("status") in {"good", "excellent"}:
            fields_to_change.discard("descriptionHtml")
            already_good_explanations.append(
                f"Existing description is already {desc_eval['status'].upper()} ({desc_eval.get('word_count', 0)} words) and meets quality standards."
            )

    # Preserve already good SEO
    if "seo" in fields_to_change and not is_force_rewrite:
        if seo_eval.get("is_already_good") or not seo_eval.get("needs_improvement"):
            fields_to_change.discard("seo")
            already_good_explanations.append(
                "Existing SEO title and description are already well-optimized."
            )

    # Preserve already good title
    if "title" in fields_to_change and not is_force_rewrite:
        if not title_eval.get("needs_improvement") or title_eval.get("status") in {"good", "ok"}:
            fields_to_change.discard("title")
            already_good_explanations.append(
                "Existing product title is well-formatted and meets retail standards."
            )

    # Preserve healthy images when not missing, unless explicitly requested to improve/change/suggest image
    is_explicit_image_request = effective_improvement == "image" or bool(
        message and re.search(r"\b(image|photo|picture|media|photography)\b", message, re.IGNORECASE)
    )
    existing_images = (product.get("images") or {}).get("nodes", [])
    has_featured = bool((product.get("featuredImage") or {}).get("url"))
    if "media" in fields_to_change and not is_force_rewrite and not is_explicit_image_request:
        if (len(existing_images) > 0 or has_featured) and not product.get("images_missing"):
            fields_to_change.discard("media")
            already_good_explanations.append(
                f"Product already has existing product photography ({len(existing_images)} images)."
            )

    # Preserve healthy tags: same minimum (3) the catalog audit uses, so audit and Improve All agree
    current_tags_count = len(product.get("tags") or [])
    if "tags" in fields_to_change and not is_force_rewrite:
        if current_tags_count >= 3:
            fields_to_change.discard("tags")
            already_good_explanations.append(
                f"Product already has {current_tags_count} relevant tags."
            )

    # Check Shopify standard category readiness when requested
    if "category" in fields_to_change and not is_force_rewrite:
        from app.metafield_enrichment.category import is_uncategorized
        if "category" in product and not is_uncategorized(product.get("category")):
            fields_to_change.discard("category")
            already_good_explanations.append("Product already has a Shopify category.")

    # Check image alt text readiness when requested
    if "alt_text" in fields_to_change and not is_force_rewrite:
        img_nodes = (product.get("images") or {}).get("nodes") or []
        media_nodes = (product.get("media") or {}).get("nodes") or []
        has_missing_alt = any(
            isinstance(n, dict) and not str(n.get("altText") or "").strip()
            for n in img_nodes
        )
        if not img_nodes and media_nodes:
            has_missing_alt = any(
                isinstance(n, dict)
                and (n.get("image") or {}).get("url")
                and not str(n.get("alt") or (n.get("image") or {}).get("altText") or "").strip()
                for n in media_nodes
            )
        if not has_missing_alt:
            fields_to_change.discard("alt_text")
            already_good_explanations.append("All product images already have alt text.")

    if not fields_to_change:
        current_seo = product.get("seo") or {}
        current_tags = product.get("tags") or []
        featured_img = product.get("featuredImage") or {}
        existing_images = (product.get("images") or {}).get("nodes", [])
        first_img = existing_images[0] if existing_images else {}
        current_img_url = featured_img.get("url") or first_img.get("url") or ""
        current_img_alt = featured_img.get("altText") or first_img.get("altText") or ""
        current_values = {
            "title": product.get("title") or "",
            "descriptionHtml": product.get("descriptionHtml") or "",
            "productType": product.get("productType") or "",
            "tags": current_tags,
            "seo_title": current_seo.get("title") or "",
            "seo_description": current_seo.get("description") or "",
            "media": {
                "url": current_img_url,
                "altText": current_img_alt,
            },
        }
        return {
            "status": "already_good",
            "approval_status": "already_good",
            "lifecycle_status": "completed",
            "product_id": product.get("id"),
            "product_title": product.get("title"),
            "improvement_type": effective_improvement or "general",
            "target_fields": [],
            "current_values": current_values,
            "proposed_updates": {},
            "before_and_after": {},
            "missing_information": [],
            "explanations": already_good_explanations or [
                f"Product '{product.get('title')}' already meets readiness standards. No changes are necessary."
            ],
            "field_reasons": {},
            "evidence": {
                "validation_status": "shopify_data_only",
                "product_identity_match": True,
                "verified_facts": [{"fact": f"Product {product.get('title')} meets readiness standards", "source": "Shopify product record"}],
                "uncertain_facts": [],
                "missing_information": [],
                "conflicts": [],
            },
            "quality_guidance": _evaluate_quality_guidance(product, evidence),
            "is_already_good": True,
        }

    if "descriptionHtml" not in fields_to_change and "tags" not in fields_to_change and (
        "seo" not in fields_to_change or fields_to_change == {"seo"}
    ):
        suggestions = _empty_suggestions()
    else:
        suggestions = await generate_product_suggestions(
            product,
            evidence=evidence,
            store_profile=store_profile,
            active_rules=active_rules,
            relevant_memories=relevant_memories,
            prompt_context=prompt_context,
        )

    current_seo = product.get("seo") or {}
    current_tags = product.get("tags") or []
    featured_img = product.get("featuredImage") or {}
    existing_images = (product.get("images") or {}).get("nodes", [])
    first_img = existing_images[0] if existing_images else {}
    current_img_url = featured_img.get("url") or first_img.get("url") or ""
    current_img_alt = featured_img.get("altText") or first_img.get("altText") or ""

    current_values = {
        "title": product.get("title") or "",
        "descriptionHtml": product.get("descriptionHtml") or "",
        "productType": product.get("productType") or "",
        "tags": current_tags,
        "seo_title": current_seo.get("title") or "",
        "seo_description": current_seo.get("description") or "",
        "media": {
            "url": current_img_url,
            "altText": current_img_alt,
        },
    }

    verified_shopify_facts = [
        {
            "fact": f"Shopify product title: {current_values['title']}",
            "source": "Shopify product record",
        }
    ]
    if current_values["descriptionHtml"]:
        verified_shopify_facts.append({
            "fact": "Existing Shopify product description",
            "source": "Shopify product record",
        })
    if current_img_url:
        verified_shopify_facts.append({
            "fact": f"Existing Shopify product image: {current_img_url}",
            "source": "Shopify product media",
        })

    shopify_only_draft = (
        evidence.get("validation_status") == "shopify_data_only"
    )

    proposed_updates = {}
    field_reasons = {}

    # 1. Description improvement
    if "descriptionHtml" in fields_to_change:
        new_description = suggestions.get("description_suggestion", "")
        if not new_description and evidence.get("validation_status") != "insufficient_evidence":
            try:
                from app.agent_guides.description.generator import DescriptionGenerator
                desc_res = await DescriptionGenerator.generate_proposal(
                    product,
                    evidence=evidence,
                    store_profile=store_profile,
                    active_rules=active_rules,
                    message=message,
                )
                if desc_res.get("is_updated") and desc_res.get("proposed_value"):
                    new_description = desc_res["proposed_value"]
            except Exception:
                pass

        _used_general_knowledge = False
        if shopify_only_draft:
            try:
                from app.agent_guides.description.rich_writer import generate_rich_description
                _rich_html = await generate_rich_description(
                    product, message=message, store_profile=store_profile, active_rules=active_rules
                )
                if _rich_html and is_meaningful_description_improvement(
                    current_values.get("descriptionHtml") or "", _rich_html
                ):
                    new_description = _rich_html
                    _used_general_knowledge = True
            except Exception:
                pass

        if new_description:
            new_description_html = (
                new_description
                if new_description.strip().startswith("<")
                else format_rich_description_html(new_description)
            )
            is_meaningful = is_meaningful_description_improvement(
                current_values.get("descriptionHtml") or "",
                new_description,
            )
            if new_description_html and new_description_html != current_values["descriptionHtml"] and is_meaningful:
                proposed_updates["descriptionHtml"] = new_description_html
                field_reasons["descriptionHtml"] = (
                    ("AI-drafted from the Shopify product record plus general product knowledge. Please review before approving." if _used_general_knowledge else "AI-drafted using only facts present in the Shopify product record.")
                    if shopify_only_draft
                    else "Uses the existing description and validated, product-matched facts only."
                )
            elif not is_meaningful and new_description:
                # Discard trivial fallback so it is never presented as a meaningful improvement
                missing_info_list = suggestions.get("missing_information")
                if not isinstance(missing_info_list, list):
                    missing_info_list = []
                    suggestions["missing_information"] = missing_info_list
                note = "Current description is too brief to improve safely without additional verified product details (e.g. features, dimensions, or materials)."
                if note not in missing_info_list:
                    missing_info_list.append(note)

    _kw_mode = False  # unified-patch3
    # 2. SEO improvement
    seo_metadata = {}
    keyword_research = {}
    if "seo" in fields_to_change:
        import re as _re_seo
        _explicit_mode = (seo_mode or "").strip().lower()
        if _explicit_mode in ("standard", "trending"):
            seo_trending = _explicit_mode == "trending"
        else:
            seo_trending = bool(
                message
                and _re_seo.search(r"\btrend(?:ing|s)?\s+keywords?\b|\bkeyword\s+research\b", message, _re_seo.IGNORECASE)
            )
        seo_updates = {}
        _seo_fail_reason = None
        _seo_validation_failed = False  # unified-patch4
        _kw_mode = bool(
            (message and _re_seo.search(r"\bresearched\s+keywords?\b", message, _re_seo.IGNORECASE))
            or effective_improvement in {"combined", "all", "improve_all", "improve_all_issues"}
        )  # unified-patch3
        validated_sugg = validate_seo_and_title_fields(
            product,
            seo_title=suggestions.get("seo_title_suggestion"),
            seo_description=suggestions.get("seo_description_suggestion"),
        )
        seo_title = validated_sugg.get("seo_title")
        if seo_title and seo_title != current_values["seo_title"]:
            seo_updates["title"] = seo_title
            field_reasons["seo_title"] = (
                f"AI-drafted ({len(seo_title)} chars) using verified facts present in the Shopify product record."
                if shopify_only_draft
                else f"Fills missing SEO title ({len(seo_title)} chars) using verified product details."
            )
        seo_description = validated_sugg.get("seo_description")
        if seo_description and seo_description != current_values["seo_description"]:
            seo_updates["description"] = seo_description
            field_reasons["seo_description"] = (
                f"AI-drafted ({len(seo_description)} chars) using verified facts present in the Shopify product record."
                if shopify_only_draft
                else f"Reuses existing verified details ({len(seo_description)} chars) within optimal search length."
            )
        _seo_fail_reason = None
        _seo_validation_failed = False
        if (
            "seo" in fields_to_change
            and evidence.get("validation_status") != "insufficient_evidence"
        ):
            try:
                from app.agent_guides.seo.generator import SeoGenerator
                combined_msg = "\n".join(part for part in [message, prompt_context] if part) or None
                effective_store = shop_domain or (store_profile.get("shop_domain") if isinstance(store_profile, dict) else None)
                seo_res = await SeoGenerator.generate_proposal(
                    product,
                    evidence=evidence,
                    store_profile=store_profile,
                    active_rules=active_rules,
                    message=combined_msg,
                    shop_domain=effective_store,
                    **({"seo_mode": _explicit_mode} if _explicit_mode in ("standard", "trending") else {}),
                )
                if seo_res.get("is_updated") and seo_res.get("proposed_updates"):
                    guide_updates = seo_res["proposed_updates"]
                    guide_seo = guide_updates.get("seo") or {}
                    for k, v in guide_seo.items():
                        if v:
                            seo_updates[k] = v
                    if guide_updates.get("descriptionHtml") and "descriptionHtml" in fields_to_change and "descriptionHtml" not in proposed_updates:
                        proposed_updates["descriptionHtml"] = guide_updates["descriptionHtml"]
                    if guide_updates.get("tags") and "tags" in fields_to_change and "tags" not in proposed_updates:
                        proposed_updates["tags"] = guide_updates["tags"]
                    field_reasons.update(seo_res.get("field_reasons", {}))
                if seo_res.get("seo_metadata"):
                    seo_metadata = seo_res["seo_metadata"]
                if seo_res.get("validation_failed") or (not seo_res.get("is_updated") and seo_res.get("reason")):  # unified-patch4
                    _seo_fail_reason = seo_res.get("reason")
                    _seo_validation_failed = bool(seo_res.get("validation_failed"))
                if seo_res.get("missing_information"):
                    _seo_missing_list = suggestions.get("missing_information")
                    if not isinstance(_seo_missing_list, list):
                        _seo_missing_list = []
                        suggestions["missing_information"] = _seo_missing_list
                    for _m_item in seo_res["missing_information"]:
                        if _m_item and _m_item not in _seo_missing_list:
                            _seo_missing_list.append(_m_item)
                if seo_res.get("keyword_research"):
                    keyword_research = seo_res["keyword_research"]
            except Exception:
                import logging as _logging_seo
                _logging_seo.getLogger("uvicorn.error").exception("SEO generation failed for product %s", product.get("id"))
                if fields_to_change == {"seo"}:
                    raise
        if "seo" in fields_to_change and not seo_updates:
            # Combined requests must say why SEO is missing, never drop it silently
            _seo_missing = suggestions.get("missing_information")
            if not isinstance(_seo_missing, list):
                _seo_missing = []
                suggestions["missing_information"] = _seo_missing
            _seo_note = "SEO title and meta description could not be generated for this product; use Improve SEO to retry." + (" Reason: " + str(_seo_fail_reason) if _seo_fail_reason else "")  # unified-patch4
            if _seo_note not in _seo_missing:
                _seo_missing.append(_seo_note)
        if seo_updates:
            final_seo_check = validate_seo_and_title_fields(
                product,
                seo_title=seo_updates.get("title"),
                seo_description=seo_updates.get("description"),
            )
            if "title" in seo_updates and not final_seo_check.get("seo_title"):
                seo_updates.pop("title", None)
            elif "title" in seo_updates:
                seo_updates["title"] = final_seo_check["seo_title"]
            if "description" in seo_updates and not final_seo_check.get("seo_description"):
                seo_updates.pop("description", None)
            elif "description" in seo_updates:
                seo_updates["description"] = final_seo_check["seo_description"]
        if seo_updates:
            proposed_updates["seo"] = seo_updates
            try:
                from app.agent_guides.seo.rubric import card_shape, evaluate_proposal_seo

                _kr = keyword_research if isinstance(keyword_research, dict) else {}
                _rubric_eval = evaluate_proposal_seo(
                    product,
                    proposed_updates,
                    primary_keyword=_kr.get("primary_keyword") or "",
                    supporting_keywords=_kr.get("supporting_keywords") or [],
                )
                _score = card_shape(_rubric_eval, product_id=product.get("id"))
                seo_metadata = {
                    **(seo_metadata or {}),
                    "seo_score": _score,
                    "seo_mode": _explicit_mode if _explicit_mode in ("standard", "trending") else ("trending" if seo_trending else "standard"),
                }
            except Exception:
                pass

        # 2b. Complete SEO: a weak description is improved with the researched keyword
        if (
            _SEO_IMPROVES_DESCRIPTION
            and "descriptionHtml" not in fields_to_change
            and "descriptionHtml" not in proposed_updates
        ):
            _desc_state = {"state": "retained", "reason": "", "max": 17}
            try:
                from app.agent_guides.seo.rubric import _description_items

                _kr2 = keyword_research if isinstance(keyword_research, dict) else {}
                _pk = str(_kr2.get("primary_keyword") or "").strip()
                _eff_seo_mode = (seo_metadata or {}).get("seo_mode") or ("trending" if seo_trending else "standard")
                _sk_cap = 4 if _eff_seo_mode == "trending" else 1
                _sk = [str(k) for k in (_kr2.get("supporting_keywords") or []) if k][:_sk_cap]
                _cur_html = current_values.get("descriptionHtml") or ""
                _before = sum(i["earned"] for i in _description_items(_cur_html, _pk))
                _desc_state["before"] = round(_before, 1)
                from app.agent_guides.seo.score import _has_phrase as _has_pk_phrase
                _cur_has_pk = bool(_pk) and _has_pk_phrase(re.sub(r"<[^>]*>", " ", _cur_html), _pk)
                if not _pk:
                    _desc_state["reason"] = "No researched primary keyword was available, so the description was left unchanged."
                elif evidence.get("validation_status") == "insufficient_evidence":
                    _desc_state["reason"] = "Not enough verified product evidence to draft a description; existing description kept."
                elif _before >= _SEO_DESCRIPTION_PASS_POINTS and _cur_has_pk:
                    _desc_state["reason"] = "Existing description already passes the description checks; left unchanged."
                else:
                    from app.agent_guides.description.rich_writer import generate_rich_description

                    _new_html = await generate_rich_description(
                        product,
                        message=message,
                        store_profile=store_profile,
                        active_rules=active_rules,
                        target_keywords=[_pk, *_sk],
                        facts_only=_SEO_DESCRIPTION_FACTS_ONLY,
                    )
                    if not _new_html:
                        _desc_state["reason"] = "A safe description could not be drafted from the verified product facts; existing description kept."
                    else:
                        _after = sum(i["earned"] for i in _description_items(_new_html, _pk))
                        _plain_new = re.sub(r"<[^>]*>", " ", _new_html)
                        if _after > _before and is_meaningful_description_improvement(_cur_html, _plain_new):
                            proposed_updates["descriptionHtml"] = _new_html
                            field_reasons["descriptionHtml"] = (
                                f"AI-drafted to use the researched keyword and raise the description score from {_before:g} to {_after:g} of 17. "
                                + (
                                    "Uses only the Shopify product record."
                                    if _SEO_DESCRIPTION_FACTS_ONLY
                                    else "Uses the Shopify product record plus general product knowledge; please review before approving."
                                )
                            )
                            _desc_state.update(state="generated", after=round(_after, 1), reason="")
                        else:
                            _desc_state["reason"] = "The drafted description did not improve the description score; existing description kept."
            except Exception as _desc_exc:
                _desc_state["reason"] = "Description step failed (%s); existing description kept." % type(_desc_exc).__name__
            seo_metadata = {**(seo_metadata or {}), "description_status": _desc_state}

    # 2c. Researched keywords: a drafted description must use the researched primary keyword  # unified-patch3
    if _kw_mode and isinstance(keyword_research, dict) and keyword_research.get("primary_keyword") and "descriptionHtml" in proposed_updates:
        try:
            from app.agent_guides.description.rich_writer import generate_rich_description as _grd_kw
            from app.agent_guides.seo.score import _has_phrase as _has_kw_phrase

            _pk3 = str(keyword_research.get("primary_keyword") or "").strip()
            _sk3 = [str(k) for k in (keyword_research.get("supporting_keywords") or []) if k][:5]
            _txt3 = re.sub(r"<[^>]*>", " ", str(proposed_updates.get("descriptionHtml") or ""))
            if _pk3 and not _has_kw_phrase(_txt3, _pk3) and evidence.get("validation_status") != "insufficient_evidence":
                _new3 = await _grd_kw(
                    product,
                    message=message,
                    store_profile=store_profile,
                    active_rules=active_rules,
                    target_keywords=[_pk3, *_sk3],
                    facts_only=_SEO_DESCRIPTION_FACTS_ONLY,
                )
                _new3_txt = re.sub(r"<[^>]*>", " ", str(_new3 or ""))
                if _new3 and _has_kw_phrase(_new3_txt, _pk3) and is_meaningful_description_improvement(current_values.get("descriptionHtml") or "", _new3_txt):
                    proposed_updates["descriptionHtml"] = _new3
                    field_reasons["descriptionHtml"] = "Redrafted to use the researched primary keyword naturally." + (
                        " Uses only the Shopify product record." if _SEO_DESCRIPTION_FACTS_ONLY
                        else " Uses the Shopify product record plus general product knowledge; please review before approving."
                    )
        except Exception:
            pass
    # 3. Tags & Product Type improvement
    if "tags" in fields_to_change:
        raw_tags = suggestions.get("tags_suggestion") or []
        combined_tags = suggest_store_aligned_tags(
            product,
            store_profile=store_profile,
            raw_suggested_tags=raw_tags,
        )
        # Keep the keyword-researched tags from the SEO step instead of overwriting them
        _guide_tags = proposed_updates.get('tags')
        if isinstance(_guide_tags, list) and _guide_tags:
            combined_tags = list(combined_tags)
            _have = {str(t).strip().lower() for t in combined_tags}
            for _t in _guide_tags:
                _ts = str(_t).strip()
                if _ts and _ts.lower() not in _have:
                    combined_tags.append(_ts)
                    _have.add(_ts.lower())
            combined_tags = combined_tags[:12]
        if "seo" in fields_to_change and isinstance(keyword_research, dict):
            from app.agent_guides.seo.generator import _KEYWORD_RULES, _trim_tags_to_kw_limit
            _tag_mode = "trending" if ((seo_metadata or {}).get("seo_mode") == "trending" or seo_trending) else "standard"
            _tag_kws = [
                str(k)
                for k in [keyword_research.get("primary_keyword"), *(keyword_research.get("supporting_keywords") or [])]
                if k
            ]
            if _tag_kws:
                combined_tags = _trim_tags_to_kw_limit(combined_tags, _tag_kws, _KEYWORD_RULES[_tag_mode]["tags"][1])
        if sorted(combined_tags) != sorted(current_tags):
            proposed_updates["tags"] = combined_tags
            field_reasons["tags"] = "Enriched tags based on verified Shopify product category, type, and store vocabulary."

    if "productType" in fields_to_change:
        suggested_type = suggestions.get("product_type_suggestion")
        if suggested_type and suggested_type != current_values["productType"]:
            proposed_updates["productType"] = suggested_type
            field_reasons["productType"] = "Standardized product type based on catalog classification."

    # 3b. Product Title improvement
    if "title" in fields_to_change:
        from app.agent_guides.title.suggester import TitleSuggester
        title_res = await TitleSuggester.suggest_proposal(
            product,
            evidence=evidence,
            store_profile=store_profile,
            keyword_research=keyword_research if isinstance(keyword_research, dict) else None,  # unified-patch2
        )
        if title_res.get("is_updated") and title_res.get("proposed_value"):
            proposed_updates["title"] = title_res["proposed_value"]
            field_reasons["title"] = title_res["reason"]

    # 4. Product Image Improvement
    if "media" in fields_to_change:
        from app.agent.image_service import prepare_product_image_proposal
        image_result = await prepare_product_image_proposal(
            product,
            message=message,
            verified_facts=verified_shopify_facts,
        )
        if image_result.get("url"):
            proposed_updates["media"] = {
                "url": image_result["url"],
                "altText": image_result["altText"],
            }
            field_reasons["media"] = image_result["reason"]
        else:
            # Prompt-only image workflow: prompt generated without static or external image generation API
            field_reasons["media"] = (
                image_result.get("reason")
                or "AI prompt generated for external product photography."
            )

    is_image_only = effective_improvement == "image" or fields_to_change == {"media"}
    has_extras_only = bool(fields_to_change & {"media", "category", "alt_text"}) and not (fields_to_change - {"media", "category", "alt_text"})
    if not proposed_updates and not is_image_only and not has_extras_only:
        _missing_info_list = [str(m).strip() for m in (suggestions.get("missing_information") or []) if str(m).strip()]
        _exact_reason = _seo_fail_reason or (_missing_info_list[0] if _missing_info_list else None)
        if "seo" in fields_to_change and _exact_reason:
            import logging as _logging_no_upd
            _logging_no_upd.getLogger("uvicorn.error").warning(
                "No SEO proposal prepared for product %s (%s): %s",
                product.get("id"),
                product.get("title"),
                _exact_reason,
            )
            _no_upd_status = "validation_failed" if _seo_validation_failed else "needs_information"
            return {
                "product_id": product["id"],
                "product_title": product.get("title"),
                "improvement_type": effective_improvement or "seo",
                "target_fields": list(fields_to_change),
                "current_values": current_values,
                "proposed_updates": {},
                "before_and_after": {},
                "missing_information": _missing_info_list or [_exact_reason],
                "explanations": already_good_explanations + (suggestions.get("explanations") or []),
                "field_reasons": field_reasons,
                "seo_metadata": seo_metadata or {},
                "keyword_research": keyword_research or {},
                "validation_failed": _seo_validation_failed,
                "reason": _exact_reason,
                "approval_status": _no_upd_status,
                "lifecycle_status": _no_upd_status,
                "status": "failed" if _seo_validation_failed else "needs_information",
                "is_updated": False,
            }
        _missing_req = [
            f_name for f_name, f_val in (
                ("title", product.get("title")),
                ("description", product.get("descriptionHtml")),
                ("vendor", product.get("vendor")),
                ("productType", product.get("productType")),
            ) if not str(f_val or "").strip()
        ]
        _missing_detail = (
            f"Missing product fields: {', '.join(_missing_req)}."
            if _missing_req
            else (_exact_reason or "No safe field changes can be prepared from the available verified information.")
        )
        raise ValueError(_missing_detail)

    # Before-and-after comparison summary
    before_and_after = {}
    if "media" in fields_to_change and "image_result" in locals() and image_result.get("generation_prompt"):
        gen_prompt_str = image_result.get("generation_prompt", "")
        before_and_after["media"] = {
            "before": current_values.get("media", {}),
            "prompt": gen_prompt_str,
        }
    for f_name, proposed_val in proposed_updates.items():
        if f_name == "seo":
            before_and_after["seo_title"] = {
                "before": current_values.get("seo_title", ""),
                "after": proposed_val.get("title", current_values.get("seo_title", "")),
            }
            before_and_after["seo_description"] = {
                "before": current_values.get("seo_description", ""),
                "after": proposed_val.get("description", current_values.get("seo_description", "")),
            }
        elif f_name == "media":
            before_and_after["media"] = {
                "before": current_values.get("media", {}),
                "after": proposed_val,
            }
        else:
            before_and_after[f_name] = {
                "before": current_values.get(f_name, ""),
                "after": proposed_val,
            }

    ret_prompt = image_result.get("generation_prompt", "") if "image_result" in locals() else ""
    return {
        "product_id": product["id"],
        "product_title": product.get("title"),
        "improvement_type": effective_improvement or "general",
        "target_fields": ["media"] if is_image_only else (list(fields_to_change) if has_extras_only else list(proposed_updates.keys())),
        "current_values": current_values,
        "proposed_updates": proposed_updates,
        "before_and_after": before_and_after,
        "generation_prompt": ret_prompt,
        "prompt": ret_prompt,
        "is_read_only": is_image_only,
        "prompt_status": "Prompt Generated" if is_image_only else None,
        "missing_information": suggestions.get(
            "missing_information",
            [],
        ),
        "explanations": already_good_explanations + suggestions.get(
            "explanations",
            [],
        ),
        "field_reasons": field_reasons,
        "evidence": {
            "validation_status": evidence.get(
                "validation_status",
                "not_provided",
            ),
            "product_identity_match": evidence.get(
                "product_identity_match",
                False,
            ),
            "verified_facts": [
                *(
                    evidence.get("verified_facts")
                    if isinstance(evidence.get("verified_facts"), list)
                    else []
                ),
                *verified_shopify_facts,
            ],
            "uncertain_facts": evidence.get(
                "uncertain_facts",
                [],
            ),
            "missing_information": evidence.get(
                "missing_information",
                [],
            ),
            "conflicts": evidence.get(
                "conflicts",
                [],
            ),
        },
        "quality_guidance": _evaluate_quality_guidance(product, evidence),
        "seo_metadata": seo_metadata or {},
        "keyword_research": keyword_research or {},
        "requires_separate_approval": bool((seo_metadata or {}).get("requires_separate_approval")),
        "validation_warnings": (seo_metadata or {}).get("validation_warnings") or [],
        "validation_failed": bool("seo" in fields_to_change and _seo_fail_reason and not proposed_updates),
        "reason": _seo_fail_reason if ("seo" in fields_to_change and _seo_fail_reason and not proposed_updates) else None,
        "approval_status": "prompt_generated" if is_image_only else "pending",
        "lifecycle_status": "prompt_generated" if is_image_only else "pending",
    }
