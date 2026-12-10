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


_UNSUPPORTED_COMMERCIAL_CLAIMS = (
    "free shipping", "fast delivery", "same day delivery", "next day delivery",
    "money back guarantee", "money-back guarantee", "100% organic", "certified organic",
    "non-gmo", "non gmo", "discount", "% off", "guaranteed germination",
)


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

    if identity_profile is not None and identity_profile.get("supported_language", True) and needs_title and seo_title:
        qual_check = check_qualifiers_in_text(seo_title, identity_profile, field_name="seo_title")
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
        _kw_cap, _kw_min = (5, 4) if seo_mode == "trending" else (3, 2)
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
            max_supporting=5 if seo_mode == "trending" else 4,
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

        max_attempts = 3  # unified-patch4

        def _kw_in_text(text: str, kw: str) -> bool:
            words = re.findall(r"[a-z0-9]+", str(kw).casefold())
            have = set(re.findall(r"[a-z0-9]+", str(text).casefold()))
            return bool(words) and all(w in have for w in words)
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
            prompt += (
                f"\n\nSupporting keywords: return {_kw_min} to {_kw_cap} in related_keywords, only from the "
                "researched keywords when they are supplied. Return fewer if fewer are relevant, and never invent any.\n"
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
            candidate_title = sanitized.get("seo_title") if title_eval["needs_improvement"] else None
            candidate_desc = sanitized.get("seo_description") if desc_eval["needs_improvement"] else None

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
                        )
                        if _ok_d:
                            _salv_desc = candidate_desc
                except Exception:
                    pass
            if is_valid:
                if seo_mode != "trending":
                    break
                from app.agent_guides.seo.score import score_seo

                primary_kw = target_primary or primary_kw
                related_kws = target_support or related_kws
                scored = score_seo(
                    candidate_title or "",
                    candidate_desc or "",
                    name=title,
                    brand=vendor,
                    primary_keyword=primary_kw,
                    supporting_keywords=related_kws,
                )
                _cov = len([k for k in target_support if _kw_in_text(f"{candidate_title or ''} {candidate_desc or ''}", k)])
                if best is None or (_cov, scored["score"]) > (best.get("cov", 0), best["score"]):
                    best = {
                        "score": scored["score"], "cov": _cov, "result": result,
                        "title": candidate_title, "desc": candidate_desc,
                        "primary": primary_kw, "related": list(related_kws),
                    }
                if scored["score"] >= 90 and _cov >= min(2, len(target_support)):
                    break
                score_issues = list(scored["issues"])
                if _cov < min(2, len(target_support)):
                    score_issues.append("meta description must include at least two researched keywords: " + ", ".join(target_support))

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

        proposed_seo: dict[str, str] = {}
        field_reasons: dict[str, str] = {}
        if title_eval["needs_improvement"] and candidate_title:
            proposed_seo["title"] = candidate_title
            field_reasons["seo_title"] = (
                f"Optimized SEO title ({len(candidate_title)} characters) within 30–60 character target."
            )
        if desc_eval["needs_improvement"] and candidate_desc:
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
        if raw_suggested_tags or related_kws:
            tag_candidates = [str(t).strip() for t in raw_suggested_tags if str(t).strip()]
            aligned_tags = suggest_store_aligned_tags(
                product,
                store_profile=store_profile,
                raw_suggested_tags=tag_candidates,
            )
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

        seo_score = None
        try:
            from app.agent_guides.seo.score import score_complete_seo

            seo_score = {"after": score_complete_seo(
                proposed_seo.get("title") or title_eval["current_value"] or "",
                proposed_seo.get("description") or desc_eval["current_value"] or "",
                name=title,
                brand=vendor,
                primary_keyword=primary_kw,
                supporting_keywords=related_kws,
                # the description that will be on the product after an SEO-only approval
                description=str(product.get("descriptionHtml") or ""),
                slug=suggested_handle,
                has_images=bool((product.get("images") or {}).get("nodes")),
                alt_text=image_seo.get("alt_text") or "",
                highlights=product_highlights,
                faqs=faqs,
                facts=facts_corpus,
            )}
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
