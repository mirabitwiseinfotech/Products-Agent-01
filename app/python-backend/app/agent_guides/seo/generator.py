"""
SEO metadata generator.

Generates seo.title and seo.description separately using Google Trends,
Google Autocomplete, and verified Shopify product facts. Strictly avoids
modifying descriptionHtml.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app.agent.gemini_client import generate_gemini_text
from app.agent.recommender import parse_ai_json
from app.agent_guides.seo.analyzer import SeoAnalyzer
from app.agent_guides.seo.qualifiers import (
    _token_stems,
    build_product_identity_profile,
    check_qualifiers_in_text,
    detect_product_name_synonym_replacement,
    extract_identity_profile_with_ai,
)

_PLACEHOLDER_TOKENS = {"tbd", "n/a", "na", "none", "null", "placeholder", "test product", "sample product", "todo"}


def _meaningfully_different(proposed: str, current: str) -> bool:
    prop_norm = re.sub(r"\s+", " ", (proposed or "").strip().casefold())
    curr_norm = re.sub(r"\s+", " ", (current or "").strip().casefold())
    if not prop_norm:
        return False
    if not curr_norm:
        return True
    if prop_norm == curr_norm:
        return False
    prop_tokens = set(re.findall(r"[a-z0-9]+", prop_norm))
    curr_tokens = set(re.findall(r"[a-z0-9]+", curr_norm))
    if not prop_tokens:
        return False
    if prop_tokens == curr_tokens and abs(len(prop_norm) - len(curr_norm)) <= 3:
        return False
    return True


def _contains_primary_keyword(text: str, primary_keyword: str) -> bool:
    if not primary_keyword:
        return True
    text_l = re.sub(r"\s+", " ", (text or "").casefold())
    kw_l = re.sub(r"\s+", " ", primary_keyword.casefold()).strip()
    if kw_l in text_l:
        return True
    kw_tokens = [t for t in re.findall(r"[a-z0-9]+", kw_l) if len(t) >= 2]
    if not kw_tokens:
        return True
    return all(tok in text_l for tok in kw_tokens)


_DANGLING_PHRASE_RE = re.compile(
    r"\b(?:for|with|and|or|to|of|in|on|by|from|the|a|an|its|their|your|our|known\s+for\s+its)\s*[.!?](?:\s|$)",
    re.IGNORECASE,
)


def _is_incomplete_sentence(text: str) -> bool:
    cleaned = (text or "").strip()
    if not cleaned:
        return True
    if cleaned.endswith("...") or cleaned.endswith("…"):
        return True
    if cleaned[-1] in {",", ";", ":", "-", "—", "/"}:
        return True
    if _DANGLING_PHRASE_RE.search(cleaned):
        return True
    return False


def _has_keyword_stuffing(text: str, primary_keyword: str) -> bool:
    if not text or not primary_keyword:
        return False
    kw_l = re.sub(r"\s+", " ", primary_keyword.casefold()).strip()
    if len(kw_l) < 3:
        return False
    occurrences = len(re.findall(re.escape(kw_l), re.sub(r"\s+", " ", text.casefold())))
    return occurrences > 2


def _clean_env_words(text: str, allow_indoor: bool, allow_outdoor: bool) -> str:
    """Remove disallowed indoor/outdoor words (and never allow both) cleanly."""
    if not text:
        return text
    has_in = bool(re.search(r"\bindoor\b", text, re.IGNORECASE))
    has_out = bool(re.search(r"\boutdoor\b", text, re.IGNORECASE))
    drop_in = has_in and not allow_indoor
    drop_out = has_out and not allow_outdoor
    if has_in and has_out and not drop_in and not drop_out:
        in_pos = re.search(r"\bindoor\b", text, re.IGNORECASE).start()
        out_pos = re.search(r"\boutdoor\b", text, re.IGNORECASE).start()
        if in_pos <= out_pos:
            drop_out = True
        else:
            drop_in = True
    cleaned = text
    if drop_in:
        cleaned = re.sub(r"\bindoor\b", "", cleaned, flags=re.IGNORECASE)
    if drop_out:
        cleaned = re.sub(r"\boutdoor\b", "", cleaned, flags=re.IGNORECASE)
    if drop_in or drop_out:
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
        cleaned = re.sub(r"\s*([|\-/])\s*\1+", r" \1 ", cleaned)
        cleaned = re.sub(r"^\s*[,|\-/]+\s*|\s*[,|\-/]+\s*$", "", cleaned).strip()
    return cleaned


_UNSUPPORTED_COMMERCIAL_CLAIMS = (
    "free shipping", "fast delivery", "same day delivery", "next day delivery",
    "money back guarantee", "money-back guarantee", "100% organic", "certified organic",
    "non-gmo", "non gmo", "discount", "% off", "guaranteed germination",
)


_KEYWORD_RULES: dict[str, dict[str, tuple[int, int]]] = {
    "standard": {
        "seo_title": (2, 2),
        "meta_description": (2, 3),
        "description": (1, 2),
        "tags": (2, 2),
    },
    "trending": {
        "seo_title": (3, 3),
        "meta_description": (3, 4),
        "description": (4, 5),
        "tags": (4, 5),
    },
}


def _trim_tags_to_kw_limit(tags_list: list[str], target_kws: list[str], max_kw: int) -> list[str]:
    """Keep tags without exceeding max_kw distinct matched target keywords."""
    if not target_kws or max_kw <= 0:
        return tags_list
    kept: list[str] = []
    matched_so_far: set[str] = set()
    for tag in tags_list:
        t = str(tag or "").strip()
        if not t:
            continue
        t_hits = {k.casefold() for k in _matched_keywords(t, target_kws)}
        if len(matched_so_far | t_hits) <= max_kw:
            kept.append(t)
            matched_so_far |= t_hits
    return kept


def _matched_keywords(text: str, keywords: list[str]) -> list[str]:
    """Return unique keywords actually matched in text via phrase or token matching."""
    from app.agent_guides.seo.rubric import _has_phrase, _has_tokens

    matched: list[str] = []
    seen: set[str] = set()
    for kw in keywords:
        k = str(kw or "").strip()
        if not k or k.casefold() in seen:
            continue
        if _has_phrase(text, k) or _has_tokens(text, k):
            matched.append(k)
            seen.add(k.casefold())
    return matched


async def _regenerate_short_field(
    field_key: str,
    *,
    product_title: str,
    vendor: str,
    current_value: str,
    target_keywords: list[str],
    min_kw: int,
    max_kw: int,
    facts_corpus: str,
) -> Any:
    """Regenerate a single SEO field once when real text matching is outside [min_kw, max_kw]."""
    kw_list = ", ".join(target_keywords[:max_kw])
    extra_kws = [k for k in target_keywords[max_kw:] if k]
    omit_note = f" Do NOT include these extra keywords: {', '.join(extra_kws)}." if extra_kws else ""
    count_phrase = f"exactly {min_kw}" if min_kw == max_kw else f"{min_kw} to {max_kw}"
    if field_key == "seo_title_suggestion":
        spec = (
            f"Write ONE Shopify SEO title (30-60 characters) for '{product_title}' "
            f"(brand: '{vendor or 'N/A'}') that naturally includes {count_phrase} "
            f"of these exact keywords: {kw_list}.{omit_note} "
            f"Keep '{product_title}' as one unbroken phrase (keywords before or after, never inside; if too long to fit, shorten using whole words in their original order). "
            "Do not stack keywords side by side; join them into a readable phrase or leave one out. "
            "Do not say indoor or outdoor unless the product facts say so, and never both. "
            "Never use internal wording such as 'verified'. "
            "If a keyword does not read naturally, leave it out. "
            "Return JSON: {\"seo_title_suggestion\": \"...\"}"
        )
    elif field_key == "seo_description_suggestion":
        spec = (
            f"Write ONE complete Shopify meta description (120-155 characters, ending with a period) "
            f"for '{product_title}' (brand: '{vendor or 'N/A'}') that naturally includes {count_phrase} "
            f"of these exact keywords: {kw_list}.{omit_note} Include an action verb (Shop, Buy, Discover). "
            f"Keep '{product_title}' as one unbroken phrase (keywords before or after, never inside). "
            "Do not say indoor or outdoor unless the product facts say so, and never both. "
            "Never use internal wording such as 'verified'. "
            "If a keyword does not read naturally, leave it out. "
            "Return JSON: {\"seo_description_suggestion\": \"...\"}"
        )
    elif field_key == "product_description_suggestion":
        spec = (
            f"Rewrite this Shopify product description in clean HTML (<p>, <ul>, <li>) for '{product_title}' "
            f"so it naturally includes {count_phrase} of these exact keywords: {kw_list}.{omit_note} "
            f"Use ONLY verified facts: {facts_corpus[:700]}. "
            f"Current draft: {current_value[:500]}. "
            f"Return JSON: {{\"product_description_suggestion\": \"...\"}}"
        )
    else:
        spec = (
            f"Return {count_phrase} Shopify product tags for '{product_title}' "
            f"that include {count_phrase} of these researched keywords: {kw_list}.{omit_note} "
            f"Return JSON: {{\"suggested_tags\": [\"...\"]}}"
        )
    try:
        raw = await generate_gemini_text(spec)
        parsed = parse_ai_json(raw)
        if isinstance(parsed, dict):
            return parsed.get(field_key)
    except Exception:
        return None
    return None


def validate_seo_proposal(
    *,
    seo_title: str | None,
    seo_description: str | None,
    current_title: str,
    current_description: str,
    needs_title: bool,
    needs_description: bool,
    primary_keyword: str,
    facts_corpus: str = "",
    identity_profile: dict[str, Any] | None = None,
    product_title: str = "",
    own_text_corpus: str | None = None,
) -> tuple[bool, list[str]]:
    """
    Phase 5 SEO validation:
    - SEO title: 30-60 characters (never silently truncated)
    - Meta description: 120-155 characters (never silently truncated)
    - No empty placeholders, incomplete sentences, keyword stuffing, or unsupported claims
    - Primary keyword included naturally
    - Meaningful difference from existing SEO
    """
    errors: list[str] = []
    corpus_l = (facts_corpus or "").casefold()

    if needs_title:
        t = (seo_title or "").strip()
        if not t or t.casefold() in _PLACEHOLDER_TOKENS:
            errors.append("SEO title is empty or a placeholder.")
        else:
            if not (30 <= len(t) <= 60):
                errors.append(f"SEO title length ({len(t)}) must be between 30 and 60 characters; rewrite naturally.")
            if not _meaningfully_different(t, current_title):
                errors.append("SEO title does not differ meaningfully from existing SEO title.")
            if _has_keyword_stuffing(t, primary_keyword):
                errors.append("SEO title contains repetitive keyword stuffing.")

    if needs_description:
        d = (seo_description or "").strip()
        if not d or d.casefold() in _PLACEHOLDER_TOKENS:
            errors.append("Meta description is empty or a placeholder.")
        else:
            if not (120 <= len(d) <= 155):
                errors.append(f"Meta description length ({len(d)}) must be between 120 and 155 characters; rewrite naturally.")
            if _is_incomplete_sentence(d):
                errors.append("Meta description appears incomplete or truncated.")
            if not _meaningfully_different(d, current_description):
                errors.append("Meta description does not differ meaningfully from existing SEO description.")
            if _has_keyword_stuffing(d, primary_keyword):
                errors.append("Meta description contains repetitive keyword stuffing.")

    combined = f"{seo_title or ''} {seo_description or ''}"
    combined_l = combined.casefold()
    for claim in _UNSUPPORTED_COMMERCIAL_CLAIMS:
        if claim in combined_l and claim not in corpus_l:
            errors.append(f"Unsupported claim '{claim}' is not verified in Shopify product data.")

    clean_prod = re.sub(r"\s+", " ", (product_title or "").strip())
    if clean_prod:
        prod_l = clean_prod.casefold()
        prod_words = re.findall(r"[a-z0-9]+", prod_l)
        if needs_title and seo_title:
            t_norm = re.sub(r"\s+", " ", seo_title.strip()).casefold()
            if len(clean_prod) <= 40:
                if prod_l not in t_norm:
                    errors.append(f"Product name '{clean_prod}' must appear as one unbroken phrase in seo_title.")
            elif prod_words:
                t_words = re.findall(r"[a-z0-9]+", t_norm)
                matched_in_order = 0
                idx = 0
                for tw in t_words:
                    while idx < len(prod_words) and prod_words[idx] != tw:
                        idx += 1
                    if idx < len(prod_words):
                        matched_in_order += 1
                        idx += 1
                if matched_in_order < min(2, len(prod_words)):
                    errors.append(f"seo_title must keep whole words from '{clean_prod}' in their original order.")
        if needs_description and seo_description and len(clean_prod) <= 55 and len(prod_words) >= 2:
            d_norm = re.sub(r"\s+", " ", seo_description.strip()).casefold()
            d_words = set(re.findall(r"[a-z0-9]+", d_norm))
            if all(w in d_words for w in prod_words) and prod_l not in d_norm:
                errors.append(f"Product name '{clean_prod}' must not be split in seo_description.")

    if re.search(r"\bverified\b", combined_l) and not re.search(r"\bverified\b", (product_title or "").casefold()):
        errors.append("Customer-facing SEO text must not contain internal wording such as 'verified'.")

    own_l = (own_text_corpus if own_text_corpus is not None else corpus_l).casefold()
    has_indoor_src = bool(re.search(r"\bindoor\b", own_l))
    has_outdoor_src = bool(re.search(r"\boutdoor\b", own_l))
    has_indoor_out = bool(re.search(r"\bindoor\b", combined_l))
    has_outdoor_out = bool(re.search(r"\boutdoor\b", combined_l))
    if has_indoor_out and has_outdoor_out:
        errors.append("Generated SEO must not use both 'indoor' and 'outdoor'.")
    elif has_indoor_out and not has_indoor_src:
        errors.append("Generated SEO uses 'indoor' which is not in the product's title or existing description.")
    elif has_outdoor_out and not has_outdoor_src:
        errors.append("Generated SEO uses 'outdoor' which is not in the product's title or existing description.")

    if identity_profile is not None and identity_profile.get("supported_language", True) and needs_title and seo_title:
        forbidden_qual_stems: set[str] = set()
        if not has_indoor_src:
            forbidden_qual_stems.add("indoor")
        if not has_outdoor_src:
            forbidden_qual_stems.add("outdoor")
        if has_indoor_src and has_outdoor_src:
            forbidden_qual_stems.update({"indoor", "outdoor"})
        if not re.search(r"\bverified\b", (product_title or "").casefold()):
            forbidden_qual_stems.add("verified")
        qual_check = check_qualifiers_in_text(
            seo_title,
            identity_profile,
            field_name="seo_title",
            forbidden_stems=forbidden_qual_stems,
        )
        errors.extend(qual_check["errors"])
        head_stem = identity_profile.get("head_noun_stem") or ""
        class_stems = identity_profile.get("class_stems") or set()
        title_stems = _token_stems(seo_title)
        if head_stem and head_stem not in title_stems and not (title_stems & class_stems):
            errors.append(
                f"Product head noun '{identity_profile.get('head_noun_term')}' was replaced or omitted from seo_title."
            )

    if not errors and primary_keyword:
        if not _contains_primary_keyword(combined, primary_keyword):
            errors.append(f"Primary keyword '{primary_keyword}' is missing from generated SEO.")

    return (len(errors) == 0, errors)


class SeoGenerator:
    """Generates focused SEO titles and meta descriptions using verified facts and trend research."""

    @classmethod
    async def generate_proposal(
        cls,
        product: dict[str, Any],
        *,
        evidence: dict[str, Any] | None = None,
        store_profile: dict[str, Any] | None = None,
        active_rules: list[str] | None = None,
        message: str | None = None,
        shop_domain: str | None = None,
        force_refresh_research: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        analysis = SeoAnalyzer.analyze(product)
        seo_mode = str(kwargs.get("seo_mode") or "").strip().lower()
        if seo_mode not in ("trending", "standard"):
            seo_mode = "trending" if (
                message and re.search(r"\btrend(?:ing|s)?\s+keywords?\b|\bkeyword\s+research\b", message, re.IGNORECASE)
            ) else "standard"
        _kw_cap, _kw_min = (5, 4) if seo_mode == "trending" else (2, 1)
        eval_res = analysis["evaluation"]
        title_eval = eval_res["title_evaluation"]
        desc_eval = eval_res["description_evaluation"]

        # length_rule: rewrite any field the SEO score would mark as too short or too long
        if not 30 <= len((title_eval.get("current_value") or "").strip()) <= 60:
            title_eval = {**title_eval, "needs_improvement": True}
        if not 120 <= len((desc_eval.get("current_value") or "").strip()) <= 155:
            desc_eval = {**desc_eval, "needs_improvement": True}

        if seo_mode == "trending":
            title_eval = {**title_eval, "needs_improvement": True}
            desc_eval = {**desc_eval, "needs_improvement": True}

        # always_meta: every request proposes a new meta description
        desc_eval = {**desc_eval, "needs_improvement": True}

        title = product.get("title") or ""
        vendor = product.get("vendor") or ""
        product_type = product.get("productType") or ""
        category = (product.get("category") or {}).get("fullName") or ""
        tags = product.get("tags") or []
        raw_desc = re.sub(r"<[^>]*>", " ", str(product.get("descriptionHtml") or ""))
        existing_desc = re.sub(r"\s+", " ", raw_desc).strip()[:500]

        from app.agent.recommender import (
            _extract_verified_metafields,
            build_verified_product_facts,
            extract_verified_product_attributes,
            is_meaningful_description_improvement,
            suggest_store_aligned_tags,
            validate_seo_and_title_fields,
        )
        from app.agent.system_instructions import build_seo_instructions
        from app.services.keyword_research_service import (
            STATUS_UNAVAILABLE,
            research_product_keywords,
        )
        from app.services.keyword_selection_service import select_keywords_for_product

        force_refresh = force_refresh_research or seo_mode == "trending" or bool(  # unified-patch2
            message and re.search(r"\b(refresh|fresh|re-?research|latest)\b", message, re.IGNORECASE)
        )
        try:
            raw_research = await research_product_keywords(
                product,
                store_domain=shop_domain,
                force_refresh=force_refresh,
            )
        except Exception as exc:
            raw_research = {
                "status": STATUS_UNAVAILABLE,
                "research_status": STATUS_UNAVAILABLE,
                "available": False,
                "providers_used": ["Shopify Product Record"],
                "source": "Shopify Product Record",
                "country": "IN",
                "language": "en",
                "keyword_ideas": [],
                "reason": f"Keyword research failed ({type(exc).__name__}).",
            }

        identity_profile = build_product_identity_profile(
            product,
            collections=raw_research.get("collections") or [],
        )
        if identity_profile.get("supported_language", True) and identity_profile.get("uncertain"):
            identity_profile = await extract_identity_profile_with_ai(product, identity_profile)

        selection = select_keywords_for_product(
            product, raw_research, identity_profile=identity_profile,
            max_supporting=5 if seo_mode == "trending" else 2,
        )

        own_text = f"{title} {vendor}".casefold()
        retailers = [
            r for r in (
                "amazon", "flipkart", "blinkit", "bunnings", "meesho", "ikea", "walmart",
                "ebay", "myntra", "zepto", "bigbasket", "instamart", "swiggy",
            )
            if r not in own_text
        ]

        def _allowed(item: Any) -> bool:
            text = item.get("keyword") if isinstance(item, dict) else item
            words = set(re.findall(r"[a-z0-9]+", str(text or "").casefold()))
            return not words.intersection(retailers)

        selection = dict(selection)
        for key in (
            "selected_keywords_with_evidence", "supporting_keywords", "long_tail_keywords",
            "commercial_supporting_keywords", "informational_keywords",
        ):
            if isinstance(selection.get(key), list):
                selection[key] = [k for k in selection[key] if _allowed(k)]
        if selection.get("primary_keyword") and not _allowed(selection["primary_keyword"]):
            selection["primary_keyword"] = next(iter(selection.get("supporting_keywords") or []), "")
        supplied_candidates = selection.get("selected_keywords_with_evidence") or []
        supplied_kw_map = {
            str(item["keyword"]).casefold(): str(item["keyword"])
            for item in supplied_candidates
            if item.get("keyword")
        }

        # keyword_rule: rewrite a description that misses the researched keywords
        original_desc_needed = desc_eval["needs_improvement"]
        from app.agent_guides.seo.score import _has_all_tokens, _has_phrase

        current_meta = desc_eval.get("current_value") or ""
        main_kw = selection.get("primary_keyword") or ""
        others = [k for k in (selection.get("supporting_keywords") or []) if k.casefold() != main_kw.casefold()]
        if main_kw and others and (
            not _has_phrase(current_meta, main_kw)
            or not any(_has_all_tokens(current_meta, k) for k in others)
        ):
            desc_eval = {**desc_eval, "needs_improvement": True}

        verified_attributes = extract_verified_product_attributes(product)
        facts_corpus = " ".join([
            title,
            vendor,
            product_type,
            category,
            " ".join(str(t) for t in tags),
            existing_desc,
            " ".join(verified_attributes.get("pack_quantity_or_size") or []),
            " ".join(verified_attributes.get("variant_options") or []),
        ])

        seo_context: dict[str, Any] = {
            "product_title": title,
            "vendor": vendor,
            "product_type": product_type,
            "category": category,
            "collections": raw_research.get("collections") or [],
            "existing_description": existing_desc,
            "current_seo_title": title_eval["current_value"],
            "current_seo_description": desc_eval["current_value"],
            "tags": tags[:8],
            "verified_product_facts": build_verified_product_facts(product),
            "verified_attributes": verified_attributes,
            "existing_images": [
                {"altText": img.get("altText") or ""}
                for img in ((product.get("images") or {}).get("nodes") or [])[:3]
                if isinstance(img, dict)
            ],
            "keyword_research_available": selection["research_available"],
            "keyword_research_status": selection["research_status"],
            "research_freshness": selection.get("research_freshness") or "Fallback",
            "is_cached": bool(selection.get("is_cached")),
            "research_providers": selection.get("providers_used") or [],
            "intent_summary": selection.get("intent_summary") or {},
            "intent_distribution": selection.get("intent_distribution") or {},
            "commercial_keywords_available": bool(selection.get("commercial_keywords_available")),
            "commercial_relevance_status": selection.get("commercial_relevance_status") or "Limited Commercial Evidence (Informational Only)",
            "informational_keywords": selection.get("informational_keywords") or [],
            "country": selection.get("country") or "IN",
            "language": selection.get("language") or "en",
        }
        if selection["research_available"] and supplied_candidates:
            seo_context["researched_keywords"] = [
                {
                    "keyword": item.get("keyword"),
                    "intent": item.get("intent"),
                    "intents": item.get("intents") or [item.get("intent") or "informational"],
                    "providers": item.get("providers"),
                    "trend_type": item.get("trend_type"),
                    "is_rising": item.get("is_rising"),
                    "trend_interest": item.get("trend_interest"),
                }
                for item in supplied_candidates[:10]
            ]
            seo_context["recommended_primary_keyword"] = selection.get("primary_keyword")
            seo_context["recommended_supporting_keywords"] = selection.get("supporting_keywords") or []
            seo_context["recommended_long_tail_keywords"] = selection.get("long_tail_keywords") or []
            seo_context["seasonal_local_evidence"] = [
                item.get("keyword")
                for item in supplied_candidates
                if set(item.get("intents") or []) & {"seasonal", "local"}
            ][:6]
        else:
            seo_context["researched_keywords"] = []

        seo_context["required_qualifiers"] = [
            q["term"] for q in (identity_profile.get("required_qualifiers") or []) if q.get("hard")
        ][:3]
        seo_context["evidence_completeness"] = identity_profile.get("evidence_completeness")
        seo_context["uncertain"] = bool(identity_profile.get("uncertain"))

        metafields = _extract_verified_metafields(product)
        if metafields:
            seo_context["metafields"] = metafields
        if store_profile and isinstance(store_profile, dict):
            profile_summary = {
                k: store_profile.get(k)
                for k in ("brand_voice", "tone", "writing_style", "target_audience", "business_type", "niche")
                if store_profile.get(k)
            }
            if profile_summary:
                seo_context["store_profile"] = profile_summary
        if active_rules:
            seo_context["merchant_guidelines"] = active_rules
        if message and message.strip():
            seo_context["merchant_request_context"] = message.strip()

        seo_context["seo_mode"] = seo_mode
        catalog_profile = kwargs.get("catalog_profile")
        if isinstance(catalog_profile, dict) and catalog_profile:
            seo_context["store_profile"] = {**(seo_context.get("store_profile") or {}), "catalog": catalog_profile}

        # Generate + validate with 1 automatic retry if validation fails
        validation_errors: list[str] = []
        result: dict[str, Any] = {}
        candidate_title: str | None = None
        candidate_desc: str | None = None
        primary_kw = selection.get("primary_keyword") or ""
        related_kws: list[str] = []

        own_text = f"{title} {existing_desc}".casefold()
        allow_indoor = bool(re.search(r"\bindoor\b", own_text))
        allow_outdoor = bool(re.search(r"\boutdoor\b", own_text))

        max_attempts = 3  # unified-patch4

        best: dict[str, Any] | None = None
        _salv_title = None  # unified-patch4
        _salv_desc = None
        score_issues: list[str] = []
        target_primary = selection.get("primary_keyword") or ""
        target_support = [
            k for k in (selection.get("supporting_keywords") or [])
            if k.casefold() != target_primary.casefold()
        ][:_kw_cap]

        for attempt in range(max_attempts):
            attempt_ctx = dict(seo_context)
            if attempt > 0 and validation_errors:
                attempt_ctx["previous_validation_errors"] = validation_errors

            prompt = build_seo_instructions(attempt_ctx)
            _rules = _KEYWORD_RULES["trending" if seo_mode == "trending" else "standard"]
            _rule_targets = ", ".join(k for k in [target_primary, *target_support] if k)
            prompt += (
                f"\n\nSupporting keywords: return {_kw_min} to {_kw_cap} in related_keywords, only from the "
                "researched keywords when they are supplied. Return fewer if fewer are relevant, and never invent any.\n"
                f"PER-FIELD KEYWORD TARGETS ({seo_mode} mode, from [{_rule_targets}]):\n"
                f"- seo_title_suggestion: {_rules['seo_title'][0]}-{_rules['seo_title'][1]} keywords\n"
                f"- seo_description_suggestion: {_rules['meta_description'][0]}-{_rules['meta_description'][1]} keywords\n"
                f"- product_description_suggestion: {_rules['description'][0]}-{_rules['description'][1]} keywords\n"
                f"- suggested_tags: {_rules['tags'][0]}-{_rules['tags'][1]} keywords\n"
                "STRICT SEO RULES:\n"
                f"- Keep the product name '{title}' exactly as written, as one unbroken phrase. Keywords may go before or after it, never inside it. If the full product name cannot fit within the 60-character SEO title limit, use a shortened name made of whole words in their original order.\n"
                "- In SEO titles, do not stack keywords side by side; join them into a readable phrase or leave one out.\n"
                "- Do not say indoor or outdoor unless the product's own title or existing description says so, and never both.\n"
                "- Never include internal wording such as 'verified' in customer-facing text.\n"
                "- If a keyword does not read naturally, leave it out.\n"
            )
            if seo_mode == "trending":
                prompt += (
                    "\n\nQUALITY TARGET (keep the same JSON format):\n"
                    "- Rewrite BOTH the SEO title and the meta description.\n"
                    f"- Primary keyword: '{target_primary}'. Use this exact phrase at the start of the title "
                    "and once in the meta description.\n"
                    # natural_rule
                    f"- Meta description: include at least two of these researched keywords, as the full phrase or with all of its words, in natural sentences and only where true for the product: {', '.join(target_support) or 'none available (skip this rule)'}.\n"
                    "- Write for a shopper: describe the product using verified facts. Never list search phrases "
                    "one after another, and use the full primary keyword only once in the description.\n"
                    "- The title must be a complete phrase, not ending in a cut-off or repeated product name.\n"
                    "- Title 30-60 characters. Meta description 120-155 characters, ending with a full stop.\n"
                    f"- Include the brand '{vendor}'. Use an action word such as Shop, Buy or Discover.\n"
                    "- No keyword stuffing, repeated title words, or unverified claims (price, offers, delivery).\n"
                )
                if score_issues:
                    prompt += "Fix these problems from the previous attempt: " + "; ".join(score_issues) + "\n"
            try:
                raw = await generate_gemini_text(prompt)
            except Exception:
                if best:
                    break
                raise
            try:
                parsed = parse_ai_json(raw)
            except Exception:
                parsed = {}

            if not isinstance(parsed, dict) or not parsed:
                validation_errors = ["Gemini returned an empty or invalid JSON response."]
                continue

            result = parsed

            # Enforce keyword selection strictly from supplied research when available
            if supplied_kw_map:
                gemini_primary = str(result.get("primary_keyword") or "").strip()
                if gemini_primary.casefold() in supplied_kw_map:
                    primary_kw = supplied_kw_map[gemini_primary.casefold()]
                else:
                    primary_kw = selection.get("primary_keyword") or ""

                gemini_related = result.get("related_keywords") if isinstance(result.get("related_keywords"), list) else []
                filtered_related = [
                    supplied_kw_map[str(rk).strip().casefold()]
                    for rk in gemini_related
                    if str(rk).strip().casefold() in supplied_kw_map
                    and supplied_kw_map[str(rk).strip().casefold()].casefold() != primary_kw.casefold()
                ]
                if len(filtered_related) < _kw_min:
                    for fallback_kw in (selection.get("supporting_keywords") or []) + (selection.get("long_tail_keywords") or []):
                        if fallback_kw.casefold() != primary_kw.casefold() and fallback_kw not in filtered_related:
                            filtered_related.append(fallback_kw)
                        if len(filtered_related) >= _kw_cap:
                            break
                related_kws = list(dict.fromkeys(filtered_related))[:_kw_cap]
            else:
                primary_kw = str(result.get("primary_keyword") or "").strip() or (title.lower() if title else "")
                raw_rel = result.get("related_keywords") if isinstance(result.get("related_keywords"), list) else []
                related_kws = [str(k).strip() for k in raw_rel if str(k).strip() and str(k).strip().casefold() != primary_kw.casefold()][:_kw_cap]

            raw_title = (result.get("seo_title_suggestion") or "").strip().strip('"\'')
            if raw_title and len(raw_title) < 30 and vendor and vendor.lower() not in raw_title.lower():
                cand = f"{raw_title} | {vendor}"
                if len(cand) <= 60:
                    raw_title = cand
            if raw_title and len(raw_title) < 30 and product_type and product_type.lower() not in raw_title.lower():
                cand = f"{raw_title} - {product_type}"
                if len(cand) <= 60:
                    raw_title = cand
            raw_desc = (result.get("seo_description_suggestion") or "").strip().strip('"\'')

            sanitized = validate_seo_and_title_fields(
                product,
                seo_title=raw_title if title_eval["needs_improvement"] else None,
                seo_description=raw_desc if desc_eval["needs_improvement"] else None,
                truncate_long_values=False,
            )
            candidate_title = _clean_env_words(sanitized.get("seo_title") or "", allow_indoor, allow_outdoor) if title_eval["needs_improvement"] and sanitized.get("seo_title") else None
            candidate_desc = _clean_env_words(sanitized.get("seo_description") or "", allow_indoor, allow_outdoor) if desc_eval["needs_improvement"] and sanitized.get("seo_description") else None

            is_valid, validation_errors = validate_seo_proposal(
                seo_title=candidate_title,
                seo_description=candidate_desc,
                current_title=title_eval["current_value"],
                current_description=desc_eval["current_value"],
                needs_title=title_eval["needs_improvement"],
                needs_description=desc_eval["needs_improvement"],
                primary_keyword=primary_kw,
                facts_corpus=facts_corpus,
                identity_profile=identity_profile,
                product_title=title,
                own_text_corpus=own_text,
            )
            if not is_valid:  # unified-patch4: keep any field that is valid on its own
                try:
                    if title_eval["needs_improvement"] and candidate_title and _salv_title is None:
                        _ok_t, _ = validate_seo_proposal(
                            seo_title=candidate_title,
                            seo_description=None,
                            current_title=title_eval["current_value"],
                            current_description=desc_eval["current_value"],
                            needs_title=True,
                            needs_description=False,
                            primary_keyword=primary_kw,
                            facts_corpus=facts_corpus,
                            identity_profile=identity_profile,
                            product_title=title,
                            own_text_corpus=own_text,
                        )
                        if _ok_t:
                            _salv_title = candidate_title
                    if desc_eval["needs_improvement"] and candidate_desc and _salv_desc is None:
                        _ok_d, _ = validate_seo_proposal(
                            seo_title=None,
                            seo_description=candidate_desc,
                            current_title=title_eval["current_value"],
                            current_description=desc_eval["current_value"],
                            needs_title=False,
                            needs_description=True,
                            primary_keyword=primary_kw,
                            facts_corpus=facts_corpus,
                            identity_profile=identity_profile,
                            product_title=title,
                            own_text_corpus=own_text,
                        )
                        if _ok_d:
                            _salv_desc = candidate_desc
                except Exception:
                    pass
            if is_valid:
                if seo_mode != "trending":
                    break
                from app.agent_guides.seo.rubric import evaluate_proposal_seo

                primary_kw = target_primary or primary_kw
                related_kws = target_support or related_kws
                scored = evaluate_proposal_seo(
                    product,
                    {
                        "seo": {
                            "title": candidate_title or "",
                            "description": candidate_desc or "",
                        }
                    },
                    primary_keyword=primary_kw,
                    supporting_keywords=related_kws,
                    facts_corpus=facts_corpus,
                )
                _cov = len(_matched_keywords(f"{candidate_title or ''} {candidate_desc or ''}", target_support))
                if best is None or (_cov, scored["score"]) > (best.get("cov", 0), best["score"]):
                    best = {
                        "score": scored["score"], "cov": _cov, "result": result,
                        "title": candidate_title, "desc": candidate_desc,
                        "primary": primary_kw, "related": list(related_kws),
                    }
                if scored["score"] >= 90 and _cov >= min(3, len(target_support)):
                    break
                score_issues = list(scored["issues"])
                if _cov < min(3, len(target_support)):
                    score_issues.append("meta description must include at least three researched keywords: " + ", ".join(target_support))

        if best:
            result, candidate_title, candidate_desc = best["result"], best["title"], best["desc"]
            primary_kw, related_kws = best["primary"], best["related"]
            validation_errors = []

        _partial_note = None  # unified-patch4
        if validation_errors and not best and (_salv_title or _salv_desc):
            _partial_note = "; ".join(str(e) for e in validation_errors)
            candidate_title = _salv_title
            candidate_desc = _salv_desc
            validation_errors = []
        validation_warnings: list[str] = []
        if _partial_note:  # unified-patch4
            validation_warnings.append("Part of the generated SEO text was not accepted and was left unchanged: " + _partial_note)
        if not identity_profile.get("supported_language", True):
            validation_warnings.append("unsupported_language")
        elif identity_profile.get("uncertain"):
            validation_warnings.append("classification_uncertain")
        if title_eval["needs_improvement"] and candidate_title:
            soft_check = check_qualifiers_in_text(candidate_title, identity_profile, field_name="seo_title")
            validation_warnings.extend(soft_check["warnings"])

        identity_check = detect_product_name_synonym_replacement(
            candidate_title or "",
            identity_profile,
        )
        requires_separate_approval = bool(identity_check["requires_separate_approval"])
        validation_warnings.extend(identity_check["warnings"])

        if validation_errors:
            logging.getLogger("uvicorn.error").warning(
                "SEO validation failed for %r: %s | title=%r | meta=%r",
                title, validation_errors, candidate_title, candidate_desc,
            )
            _kr_fail_extra = {  # unified-patch4: keep the researched keywords even when validation fails
                "seo_mode": seo_mode,
                "research_freshness": selection.get("research_freshness") or "Fallback",
                "is_cached": bool(selection.get("is_cached")),
                "primary_keyword": target_primary or primary_kw,
                "supporting_keywords": target_support or related_kws,
                "commercial_supporting_keywords": selection.get("commercial_supporting_keywords") or [],
                "informational_keywords": selection.get("informational_keywords") or [],
                "long_tail_keywords": selection.get("long_tail_keywords") or [],
                "commercial_keywords_available": bool(selection.get("commercial_keywords_available")),
                "commercial_relevance_status": selection.get("commercial_relevance_status") or "Limited Commercial Evidence (Informational Only)",
                "intent_summary": selection.get("intent_summary") or {},
                "intent_distribution": selection.get("intent_distribution") or {},
                "rejected_keywords": selection.get("rejected_keywords") or [],
            }
            return {
                "field": "seo",
                "status": "validation_failed",
                "proposed_updates": {},
                "field_reasons": {},
                "is_updated": False,
                "validation_failed": True,
                "validation_errors": validation_errors,
                "reason": "Generated SEO failed validation: " + "; ".join(validation_errors),
                "keyword_research": {**_kr_fail_extra,
                    "research_available": selection["research_available"],
                    "research_status": selection["research_status"],
                    "research_reason": selection.get("research_reason"),
                    "providers_used": selection.get("providers_used") or [],
                    "source": selection.get("source"),
                    "country": selection.get("country") or "IN",
                    "language": selection.get("language") or "en",
                    "retrieved_at": selection.get("retrieved_at"),
                },
            }

        # Validate per-field keyword counts by real text matching; regenerate or trim if outside [min, max]
        _mode_rules = _KEYWORD_RULES["trending" if seo_mode == "trending" else "standard"]
        _all_target_kws = [k for k in [primary_kw, *related_kws] if k]

        def _within_improvement(old_cnt: int, new_cnt: int, kw_min: int, kw_max: int) -> bool:
            eff_min = min(kw_min, len(_all_target_kws))
            if eff_min <= new_cnt <= kw_max:
                return True
            if old_cnt < eff_min:
                return new_cnt > old_cnt and new_cnt <= kw_max
            if old_cnt > kw_max:
                return eff_min <= new_cnt < old_cnt
            return False

        if _all_target_kws:
            _t_min, _t_max = _mode_rules["seo_title"]
            _t_cnt = len(_matched_keywords(candidate_title, _all_target_kws)) if candidate_title else 0
            if title_eval["needs_improvement"] and candidate_title and (_t_cnt < min(_t_min, len(_all_target_kws)) or _t_cnt > _t_max):
                _regen_t = await _regenerate_short_field(
                    "seo_title_suggestion",
                    product_title=title,
                    vendor=vendor,
                    current_value=candidate_title,
                    target_keywords=_all_target_kws,
                    min_kw=min(_t_min, len(_all_target_kws)),
                    max_kw=_t_max,
                    facts_corpus=facts_corpus,
                )
                if isinstance(_regen_t, str) and _regen_t.strip():
                    _san_t = validate_seo_and_title_fields(product, seo_title=_regen_t.strip().strip('"\''), truncate_long_values=False)
                    _cand_t = _clean_env_words(_san_t.get("seo_title") or "", allow_indoor, allow_outdoor) if _san_t.get("seo_title") else None
                    if _cand_t:
                        _ok_t, _ = validate_seo_proposal(
                            seo_title=_cand_t,
                            seo_description=None,
                            current_title=title_eval["current_value"],
                            current_description=desc_eval["current_value"],
                            needs_title=True,
                            needs_description=False,
                            primary_keyword=primary_kw,
                            facts_corpus=facts_corpus,
                            identity_profile=identity_profile,
                            product_title=title,
                            own_text_corpus=own_text,
                        )
                        if _ok_t and _within_improvement(_t_cnt, len(_matched_keywords(_cand_t, _all_target_kws)), _t_min, _t_max):
                            candidate_title = _cand_t

            _m_min, _m_max = _mode_rules["meta_description"]
            _m_cnt = len(_matched_keywords(candidate_desc, _all_target_kws)) if candidate_desc else 0
            if desc_eval["needs_improvement"] and candidate_desc and (_m_cnt < min(_m_min, len(_all_target_kws)) or _m_cnt > _m_max):
                _regen_d = await _regenerate_short_field(
                    "seo_description_suggestion",
                    product_title=title,
                    vendor=vendor,
                    current_value=candidate_desc,
                    target_keywords=_all_target_kws,
                    min_kw=min(_m_min, len(_all_target_kws)),
                    max_kw=_m_max,
                    facts_corpus=facts_corpus,
                )
                if isinstance(_regen_d, str) and _regen_d.strip():
                    _san_d = validate_seo_and_title_fields(product, seo_description=_regen_d.strip().strip('"\''), truncate_long_values=False)
                    _cand_d = _clean_env_words(_san_d.get("seo_description") or "", allow_indoor, allow_outdoor) if _san_d.get("seo_description") else None
                    if _cand_d:
                        _ok_d, _ = validate_seo_proposal(
                            seo_title=None,
                            seo_description=_cand_d,
                            current_title=title_eval["current_value"],
                            current_description=desc_eval["current_value"],
                            needs_title=False,
                            needs_description=True,
                            primary_keyword=primary_kw,
                            facts_corpus=facts_corpus,
                            identity_profile=identity_profile,
                            product_title=title,
                            own_text_corpus=own_text,
                        )
                        if _ok_d and _within_improvement(_m_cnt, len(_matched_keywords(_cand_d, _all_target_kws)), _m_min, _m_max):
                            candidate_desc = _cand_d

        proposed_seo: dict[str, str] = {}
        field_reasons: dict[str, str] = {}
        if title_eval["needs_improvement"] and candidate_title:
            candidate_title = _clean_env_words(candidate_title, allow_indoor, allow_outdoor)
            if not (30 <= len(candidate_title) <= 60):
                _t_retry = await _regenerate_short_field(
                    "seo_title_suggestion",
                    product_title=title,
                    vendor=vendor,
                    current_value=candidate_title,
                    target_keywords=_all_target_kws or ([primary_kw] if primary_kw else []),
                    min_kw=1,
                    max_kw=2,
                    facts_corpus=own_text,
                )
                if isinstance(_t_retry, str) and _t_retry.strip():
                    _t_clean = _clean_env_words(_t_retry.strip().strip('"\''), allow_indoor, allow_outdoor)
                    if 30 <= len(_t_clean) <= 60:
                        candidate_title = _t_clean
            if 30 <= len(candidate_title) <= 60:
                proposed_seo["title"] = candidate_title
                field_reasons["seo_title"] = (
                    f"Optimized SEO title ({len(candidate_title)} characters) within 30–60 character target."
                )
        if desc_eval["needs_improvement"] and candidate_desc:
            candidate_desc = _clean_env_words(candidate_desc, allow_indoor, allow_outdoor)
            if not (120 <= len(candidate_desc) <= 155):
                _d_retry = await _regenerate_short_field(
                    "seo_description_suggestion",
                    product_title=title,
                    vendor=vendor,
                    current_value=candidate_desc,
                    target_keywords=_all_target_kws or ([primary_kw] if primary_kw else []),
                    min_kw=1,
                    max_kw=2,
                    facts_corpus=own_text,
                )
                if isinstance(_d_retry, str) and _d_retry.strip():
                    _d_clean = _clean_env_words(_d_retry.strip().strip('"\''), allow_indoor, allow_outdoor)
                    if 120 <= len(_d_clean) <= 155:
                        candidate_desc = _d_clean
            if 120 <= len(candidate_desc) <= 155:
                proposed_seo["description"] = candidate_desc
                field_reasons["seo_description"] = (
                    f"Formatted search engine meta description ({len(candidate_desc)} characters) within 120–155 character target."
                )

        raw_slug = re.sub(r"[^a-z0-9]+", "-", (title or "product").lower()).strip("-")
        suggested_handle = str(result.get("suggested_handle") or "").strip().lower()
        suggested_handle = re.sub(r"[^a-z0-9]+", "-", suggested_handle).strip("-") or raw_slug

        is_updated = len(proposed_seo) > 0
        keyword_explanation = (
            str(result.get("keyword_selection_explanation") or "").strip()
            or selection.get("selection_rationale")
            or f"Selected '{primary_kw}' based on verified product attributes."
        )
        evidence_summary = (
            str(result.get("product_evidence_summary") or "").strip()
            or f"Grounded in Shopify product title '{title}'"
            + (f", type '{product_type}'" if product_type else "")
            + (f", and vendor '{vendor}'" if vendor else "")
            + "."
        )
        if is_updated:
            field_reasons["seo_keywords"] = (
                f"Primary target keyword: '{primary_kw}'. "
                f"Supporting search terms: {', '.join(related_kws)}. "
                f"Rationale: {keyword_explanation} "
                f"Suggested URL handle: '{suggested_handle}' (URL handle is suggested for merchant reference and will not be changed automatically)."
            )

        primary_evidence = next(
            (
                item
                for item in supplied_candidates
                if item.get("keyword", "").casefold() == primary_kw.casefold()
            ),
            None,
        )
        trend_interest = primary_evidence.get("trend_interest") if primary_evidence else None
        is_rising = bool(primary_evidence.get("is_rising")) if primary_evidence else False
        rising_value = primary_evidence.get("rising_value") if primary_evidence else None

        proposed_updates_out: dict[str, Any] = {}
        if proposed_seo:
            proposed_updates_out["seo"] = proposed_seo

        # Optional enriched product description (only if valid, grounded, and meaningfully better)
        raw_prod_desc = str(result.get("product_description_suggestion") or "").strip()
        if _all_target_kws:
            _d_min, _d_max = _mode_rules["description"]
            _plain_d_chk = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", raw_prod_desc)).strip()
            _d_cnt = len(_matched_keywords(_plain_d_chk, _all_target_kws)) if _plain_d_chk else 0
            if not _plain_d_chk or _d_cnt < min(_d_min, len(_all_target_kws)) or _d_cnt > _d_max:
                _regen_pd = await _regenerate_short_field(
                    "product_description_suggestion",
                    product_title=title,
                    vendor=vendor,
                    current_value=raw_prod_desc or existing_desc,
                    target_keywords=_all_target_kws,
                    min_kw=min(_d_min, len(_all_target_kws)),
                    max_kw=_d_max,
                    facts_corpus=facts_corpus,
                )
                if isinstance(_regen_pd, str) and _regen_pd.strip():
                    _regen_plain = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", _regen_pd)).strip()
                    if _within_improvement(_d_cnt, len(_matched_keywords(_regen_plain, _all_target_kws)), _d_min, _d_max):
                        raw_prod_desc = _regen_pd.strip()
        if raw_prod_desc and not _is_incomplete_sentence(re.sub(r"<[^>]*>", " ", raw_prod_desc).strip()):
            plain_prop_desc = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", raw_prod_desc)).strip()
            if (
                len(plain_prop_desc.split()) >= 25
                and plain_prop_desc.casefold() not in _PLACEHOLDER_TOKENS
                and is_meaningful_description_improvement(existing_desc, plain_prop_desc)
            ):
                if "<" not in raw_prod_desc:
                    raw_prod_desc = f"<p>{raw_prod_desc}</p>"
                proposed_updates_out["descriptionHtml"] = raw_prod_desc
                field_reasons["descriptionHtml"] = (
                    f"Keyword-optimized product description integrating '{primary_kw}' using verified Shopify facts."
                )

        # Optional keyword-aligned tags
        raw_suggested_tags = result.get("suggested_tags") if isinstance(result.get("suggested_tags"), list) else []
        if raw_suggested_tags or related_kws or _all_target_kws:
            tag_candidates = [str(t).strip() for t in raw_suggested_tags if str(t).strip()]
            if _all_target_kws:
                _tag_min, _tag_max = _mode_rules["tags"]
                _matched_tags = _matched_keywords(" ".join(tag_candidates), _all_target_kws)
                if len(_matched_tags) < min(_tag_min, len(_all_target_kws)):
                    _regen_tags = await _regenerate_short_field(
                        "suggested_tags",
                        product_title=title,
                        vendor=vendor,
                        current_value=", ".join(tag_candidates),
                        target_keywords=_all_target_kws,
                        min_kw=min(_tag_min, len(_all_target_kws)),
                        max_kw=_tag_max,
                        facts_corpus=facts_corpus,
                    )
                    if isinstance(_regen_tags, list) and _regen_tags:
                        _cand_tags = [str(t).strip() for t in _regen_tags if str(t).strip()]
                        if len(_matched_keywords(" ".join(_cand_tags), _all_target_kws)) >= len(_matched_tags):
                            tag_candidates = _cand_tags
            aligned_tags = suggest_store_aligned_tags(
                product,
                store_profile=store_profile,
                raw_suggested_tags=tag_candidates,
            )
            if _all_target_kws:
                _tag_min, _tag_max = _mode_rules["tags"]
                if len(_matched_keywords(" ".join(aligned_tags), _all_target_kws)) > _tag_max:
                    aligned_tags = _trim_tags_to_kw_limit(aligned_tags, _all_target_kws, _tag_max)
            if sorted(aligned_tags) != sorted(str(t) for t in tags):
                proposed_updates_out["tags"] = aligned_tags
                field_reasons["tags"] = "Suggested Shopify tags aligned with product attributes and researched keywords."

        # Product highlights, Image SEO suggestions, FAQs, and Seasonal/Local opportunities
        raw_highlights = result.get("product_highlights") if isinstance(result.get("product_highlights"), list) else []
        product_highlights = [str(h).strip() for h in raw_highlights if str(h).strip() and str(h).strip().casefold() not in _PLACEHOLDER_TOKENS][:6]

        raw_img_seo = result.get("image_seo") if isinstance(result.get("image_seo"), dict) else {}
        default_filename = f"{suggested_handle or raw_slug}.jpg"
        image_seo = {
            "alt_text": str(raw_img_seo.get("alt_text") or "").strip() or (f"{title} by {vendor}" if vendor else title),
            "filename": re.sub(r"[^a-z0-9._-]+", "-", str(raw_img_seo.get("filename") or default_filename).strip().lower()).strip("-") or default_filename,
            "keywords": [
                str(k).strip()
                for k in (raw_img_seo.get("keywords") if isinstance(raw_img_seo.get("keywords"), list) else [])
                if str(k).strip()
            ][:5] or ([primary_kw] + related_kws[:2] if primary_kw else []),
            "notice": "Image SEO suggestions only; product images are not uploaded or replaced automatically.",
        }

        raw_faqs = result.get("faqs") if isinstance(result.get("faqs"), list) else []
        faqs = [
            {
                "question": str(f.get("question") or "").strip(),
                "answer": str(f.get("answer") or "").strip(),
            }
            for f in raw_faqs
            if isinstance(f, dict) and str(f.get("question") or "").strip() and str(f.get("answer") or "").strip()
        ][:5]

        raw_opp = result.get("seasonal_local_opportunities") if isinstance(result.get("seasonal_local_opportunities"), list) else []
        seasonal_local_opportunities = [
            {
                "opportunity": str(o.get("opportunity") or "").strip(),
                "keywords": [str(k).strip() for k in (o.get("keywords") or []) if str(k).strip()][:5],
                "note": str(o.get("note") or "").strip(),
            }
            for o in raw_opp
            if isinstance(o, dict) and str(o.get("opportunity") or "").strip()
        ][:4]

        keyword_research_payload = {
            "seo_mode": seo_mode,
            "research_available": selection["research_available"],
            "research_status": selection["research_status"],
            "research_freshness": selection.get("research_freshness") or "Fallback",
            "is_cached": bool(selection.get("is_cached")),
            "research_reason": selection.get("research_reason"),
            "providers_used": selection.get("providers_used") or [],
            "source": selection.get("source"),
            "country": selection.get("country") or "IN",
            "language": selection.get("language") or "en",
            "retrieved_at": selection.get("retrieved_at"),
            "primary_keyword": primary_kw,
            "supporting_keywords": related_kws,
            "commercial_supporting_keywords": selection.get("commercial_supporting_keywords") or [],
            "informational_keywords": selection.get("informational_keywords") or [],
            "long_tail_keywords": selection.get("long_tail_keywords") or [],
            "commercial_keywords_available": bool(selection.get("commercial_keywords_available")),
            "commercial_relevance_status": selection.get("commercial_relevance_status") or "Limited Commercial Evidence (Informational Only)",
            "intent_summary": selection.get("intent_summary") or {},
            "intent_distribution": selection.get("intent_distribution") or {},
            "trend_interest": trend_interest,
            "is_rising": is_rising,
            "rising_value": rising_value,
            "interest_summary": selection.get("interest_summary"),
            "selected_keywords_with_evidence": supplied_candidates,
            "selection_rationale": keyword_explanation,
            "evidence_summary": evidence_summary,
            "verified_attributes": verified_attributes,
            "missing_recommended_attributes": verified_attributes.get("missing_recommended_attributes") or [],
            "rejected_keywords": selection.get("rejected_keywords") or [],
        }

        from app.agent.proposals.score_stages import compute_keyword_counts

        _keyword_counts = compute_keyword_counts(
            product,
            proposed_updates_out,
            primary_keyword=primary_kw,
            supporting_keywords=related_kws,
        )
        if seo_mode == "trending" and _keyword_counts and _keyword_counts.get("description", 0) < 4:
            logging.getLogger(__name__).warning(
                "Trending SEO description matched %d keywords (< 3 required by trending rule): product=%s matched=%s",
                _keyword_counts.get("description", 0),
                product.get("id") or title,
                (_keyword_counts.get("matched_keywords") or {}).get("description"),
            )

        seo_score = None
        try:
            from app.agent_guides.seo.rubric import card_shape, evaluate_proposal_seo

            _rubric_res = evaluate_proposal_seo(
                product,
                proposed_updates_out,
                primary_keyword=primary_kw,
                supporting_keywords=related_kws,
                facts_corpus=facts_corpus,
            )
            seo_score = card_shape(_rubric_res, product_id=product.get("id"))
        except Exception:
            seo_score = None
        seo_meta = {
            "seo_mode": seo_mode,
            "primary_keyword": primary_kw,
            "related_keywords": related_kws,
            "supporting_keywords": related_kws,
            "commercial_supporting_keywords": selection.get("commercial_supporting_keywords") or [],
            "informational_keywords": selection.get("informational_keywords") or [],
            "long_tail_keywords": selection.get("long_tail_keywords") or [],
            "commercial_keywords_available": bool(selection.get("commercial_keywords_available")),
            "commercial_relevance_status": selection.get("commercial_relevance_status") or "Limited Commercial Evidence (Informational Only)",
            "intent_summary": selection.get("intent_summary") or {},
            "intent_distribution": selection.get("intent_distribution") or {},
            "suggested_handle": suggested_handle,
            "handle_notice": "Suggested URL handle only; live Shopify product URL handle is not modified automatically.",
            "product_highlights": product_highlights,
            "image_seo": image_seo,
            "faqs": faqs,
            "faq_schema_installed": False,
            "faq_schema_note": "FAQ structured data (JSON-LD) is recommended for your theme; schema is not auto-installed.",
            "seasonal_local_opportunities": seasonal_local_opportunities,
            "research_available": selection["research_available"],
            "research_status": selection["research_status"],
            "research_freshness": selection.get("research_freshness") or "Fallback",
            "is_cached": bool(selection.get("is_cached")),
            "research_reason": selection.get("research_reason"),
            "providers_used": selection.get("providers_used") or [],
            "research_source": selection.get("source"),
            "country": selection.get("country") or "IN",
            "language": selection.get("language") or "en",
            "retrieved_at": selection.get("retrieved_at"),
            "trend_interest": trend_interest,
            "is_rising": is_rising,
            "rising_value": rising_value,
            "selection_rationale": keyword_explanation,
            "evidence_summary": evidence_summary,
            "verified_attributes": verified_attributes,
            "missing_recommended_attributes": verified_attributes.get("missing_recommended_attributes") or [],
            "identity_qualifiers": [
                {"term": q["term"], "signals": list(q["signals"]), "hard": bool(q["hard"])}
                for q in (identity_profile.get("required_qualifiers") or [])
            ],
            "evidence_completeness": identity_profile.get("evidence_completeness"),
            "uncertain": bool(identity_profile.get("uncertain")),
            "requires_separate_approval": requires_separate_approval,
            "validation_warnings": validation_warnings,
            "keyword_counts": _keyword_counts,
        }

        return {
            "field": "seo",
            "status": "improved" if is_updated else "unchanged",
            "proposed_updates": proposed_updates_out if is_updated else {},
            "field_reasons": field_reasons,
            "seo_metadata": {**seo_meta, "seo_score": seo_score, "seo_mode": seo_mode},
            "keyword_research": keyword_research_payload,
            "is_updated": is_updated,
            "evidence_completeness": identity_profile.get("evidence_completeness"),
            "uncertain": bool(identity_profile.get("uncertain")),
            "requires_separate_approval": requires_separate_approval,
            "validation_warnings": validation_warnings,
            "current_values": {
                "seo_title": title_eval["current_value"],
                "seo_description": desc_eval["current_value"],
            },
        }
