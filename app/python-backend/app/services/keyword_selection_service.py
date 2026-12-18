"""
Keyword Analysis and Selection Service.

Evaluates discovered keyword ideas from Google Trends, Google Autocomplete, and
Shopify product facts using a transparent scoring model:
- Product relevance (token overlap with title, productType, category, tags, collections)
- Trend evidence (Google Trends rising/top status & real interest score when present)
- Multi-provider corroboration (Trends + Autocomplete)
- Commercial / transactional search intent

Filters out irrelevant trending topics, duplicates, and unsupported claims.
Never fabricates search volume, CPC, competition, or trend percentages.
"""

from __future__ import annotations

import re
from typing import Any

from app.agent_guides.seo.qualifiers import (
    build_product_identity_profile,
    check_keyword_class_conflict,
)
from app.services.keyword_research_service import (
    STATUS_SHOPIFY_ONLY,
    STATUS_UNAVAILABLE,
    classify_keyword_intents,
    extract_latin_tokens,
    is_keyword_language_valid,
)

_STOPWORDS = {
    "a", "an", "and", "the", "for", "with", "in", "on", "of", "to", "by", "or",
    "is", "are", "from", "at", "online", "best", "buy", "shop", "store",
}

_COMMERCIAL_INTENT_TOKENS = {
    "buy", "price", "shop", "online", "sale", "delivery", "order", "plant",
    "plants", "pot", "pots", "planter", "planters", "seed", "seeds", "indoor",
    "outdoor", "live", "nursery",
}

_INFORMATIONAL_ONLY_PREFIXES = (
    "how to ", "how many ", "what is ", "what are ", "why does ",
    "when to ", "can you ", "are there ", "is there ", "do you ", "does ",
    "where to get ",
)

_NON_PRODUCT_INTENT_TOKENS = {
    "lipstick", "mascara", "makeup", "cosmetic", "cosmetics", "county",
    "drawing", "sketch", "wallpaper", "images", "image", "photo", "photos",
    "picture", "pictures", "diagram", "meaning", "definition", "lyrics",
    "song", "songs", "movie", "movies", "video", "videos", "cricket", "score",
    "iphone", "phone", "phones", "mobile", "smartphone", "radio", "radios",
    "television", "tv", "laptop", "tablet", "charger", "cable", "bluetooth",
    "speaker", "headphone", "headphones", "earphone", "earphones", "app", "apps",
    "game", "games", "ringtone", "pdf", "wikipedia", "meme", "memes",
    "herb", "shrub", "acnh", "name", "names", "vastu", "plantation",
    "scientific", "botanical", "essay", "poem",
}


def _fallback_product_keywords(title: str, product_type: str) -> tuple[str | None, list[str]]:
    """Derive primary and supporting keywords from product name and type when no researched keywords match."""
    clean_title = re.sub(r"\s+", " ", (title or "").strip())
    clean_type = re.sub(r"\s+", " ", (product_type or "").strip())
    if not clean_title and not clean_type:
        return None, []
    if clean_title and clean_type and clean_type.casefold() not in clean_title.casefold():
        primary = f"{clean_title} {clean_type}"
        supporting = [clean_type]
    else:
        primary = clean_title or clean_type
        supporting = [clean_type] if clean_type and clean_type.casefold() != primary.casefold() else []
    return primary, supporting


def _tokenize(text: str) -> set[str]:
    tokens = re.findall(r"[^\W_]+", (text or "").casefold())
    return {t for t in tokens if len(t) >= 2 and t not in _STOPWORDS}


def _intent_score(keyword: str, intents: list[str] | None = None) -> float:
    kw_lower = keyword.casefold()
    intent_set = set(intents or [])
    if "transactional" in intent_set:
        return 0.22
    if "commercial" in intent_set:
        return 0.18
    if kw_lower.startswith(_INFORMATIONAL_ONLY_PREFIXES):
        return 0.01
    if intent_set & {"local", "seasonal"}:
        return 0.10
    tokens = set(re.findall(r"[^\W_]+", kw_lower))
    if tokens & _COMMERCIAL_INTENT_TOKENS:
        return 0.12
    return 0.04


def _trend_evidence_score(idea: dict[str, Any]) -> float:
    score = 0.0
    if idea.get("source") == "google_trends" or "Google Trends" in (idea.get("providers") or []):
        score += 0.12
    if idea.get("is_rising"):
        score += 0.10
    interest = idea.get("trend_interest")
    if isinstance(interest, (int, float)) and interest > 0:
        score += min(0.10, (float(interest) / 100.0) * 0.10)
    if len(idea.get("providers") or []) >= 2:
        score += 0.06
    return score


def select_keywords_for_product(
    product: dict[str, Any],
    research_result: dict[str, Any] | None,
    *,
    max_supporting: int = 4,
    max_long_tail: int = 3,
    identity_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Score, filter, and select primary, supporting, and long-tail keywords from
    researched Google Trends / Autocomplete candidates, preserving real evidence.
    """
    title = str(product.get("title") or "").strip()
    product_type = str(product.get("productType") or "").strip()
    category = str(((product.get("category") or {}).get("fullName") or "")).strip()
    tags = [str(t).strip() for t in (product.get("tags") or []) if str(t).strip()]
    collections = (research_result or {}).get("collections") or []

    profile = identity_profile or build_product_identity_profile(product, collections=collections)
    title_tokens = _tokenize(title)
    identity_tokens = (
        title_tokens
        | set(profile.get("class_tokens") or set())
        | _tokenize(product_type)
        | _tokenize(category)
        | _tokenize(" ".join(tags))
        | _tokenize(" ".join(str(c) for c in collections))
    )
    corpus_tokens = identity_tokens | set(profile.get("allowed_tokens") or set())

    if not research_result or not research_result.get("available") or not research_result.get("keyword_ideas"):
        raw_status = (research_result or {}).get("research_status") or (research_result or {}).get("status")
        status = raw_status if raw_status in {STATUS_SHOPIFY_ONLY, STATUS_UNAVAILABLE} else STATUS_SHOPIFY_ONLY
        fb_primary, fb_supporting = _fallback_product_keywords(title, product_type)
        return {
            "research_available": False,
            "research_status": status,
            "is_cached": bool((research_result or {}).get("is_cached") or (research_result or {}).get("cache_hit")),
            "research_freshness": (research_result or {}).get("research_freshness") or "Fallback",
            "research_reason": (research_result or {}).get("reason") or "External keyword research was unavailable; using product name and type.",
            "providers_used": (research_result or {}).get("providers_used") or ["Shopify Product Record"],
            "source": (research_result or {}).get("source") or "Shopify Product Record",
            "country": (research_result or {}).get("country") or "IN",
            "language": (research_result or {}).get("language") or "en",
            "retrieved_at": (research_result or {}).get("retrieved_at"),
            "interest_summary": (research_result or {}).get("interest_summary"),
            "primary_keyword": fb_primary,
            "supporting_keywords": fb_supporting,
            "long_tail_keywords": [],
            "intent_summary": {},
            "selected_keywords_with_evidence": [],
            "rejected_keywords": [],
            "evidence_completeness": profile.get("evidence_completeness"),
            "selection_rationale": "External trend and autocomplete research was unavailable; using product name and type.",
        }

    scored_candidates: list[dict[str, Any]] = []
    seen_norm: set[str] = set()
    rejected_keywords: list[dict[str, str]] = []
    target_language = str(research_result.get("language") or "en").strip().lower()
    allowed_latin_tokens = extract_latin_tokens(
        title,
        product.get("vendor"),
        product_type,
        category,
        tags,
        collections,
    )

    for idea in research_result.get("keyword_ideas") or []:
        kw = str(idea.get("keyword") or "").strip()
        if not kw:
            continue
        kw_norm = re.sub(r"\s+", " ", kw.casefold()).strip()
        if kw_norm in seen_norm:
            continue
        seen_norm.add(kw_norm)

        if not is_keyword_language_valid(
            kw,
            language=target_language,
            allowed_latin_tokens=allowed_latin_tokens,
        ):
            rejected_keywords.append({"keyword": kw, "reason": "language_mismatch"})
            continue

        kw_tokens = _tokenize(kw)
        if not kw_tokens:
            continue

        # Product relevance gate: require overlap with core product title/identity tokens
        # and reject obvious off-topic or non-commercial modifiers not in the product record.
        off_topic = kw_tokens & (_NON_PRODUCT_INTENT_TOKENS - corpus_tokens)
        if off_topic:
            rejected_keywords.append({"keyword": kw, "reason": f"off_topic:{','.join(sorted(off_topic))}"})
            continue
        class_conflict = check_keyword_class_conflict(kw, profile)
        if class_conflict:
            rejected_keywords.append({"keyword": kw, "reason": class_conflict})
            continue

        title_overlap = len(kw_tokens & title_tokens)
        identity_overlap = len(kw_tokens & identity_tokens)
        corpus_overlap = len(kw_tokens & corpus_tokens)

        if title_tokens and title_overlap == 0 and identity_overlap < 2:
            rejected_keywords.append({"keyword": kw, "reason": "no_product_relevance"})
            continue

        relevance = (
            (0.45 * (title_overlap / max(1, len(title_tokens))))
            + (0.25 * (identity_overlap / max(1, len(kw_tokens))))
            + (0.10 * (corpus_overlap / max(1, len(kw_tokens))))
        )

        exact_title_bonus = (
            0.12
            if title and kw_norm == re.sub(r"\s+", " ", title.casefold()).strip()
            else (0.05 if title and title.casefold() in kw_norm else 0.0)
        )
        trend_sc = _trend_evidence_score(idea)
        intents = idea.get("intents") or classify_keyword_intents(kw, country=research_result.get("country") or "IN")
        intent_sc = _intent_score(kw, intents)
        total_score = round(relevance + exact_title_bonus + trend_sc + intent_sc, 4)

        providers = list(idea.get("providers") or [idea.get("provider") or "Google Autocomplete"])
        scored_candidates.append({
            "keyword": kw,
            "score": total_score,
            "word_count": len(kw_norm.split()),
            "intents": intents,
            "intent": idea.get("intent") or intents[0],
            "is_commercial": bool(set(intents) & {"commercial", "transactional"}),
            "is_trivia_question": kw_norm.startswith(_INFORMATIONAL_ONLY_PREFIXES),
            "source": idea.get("source") or "google_autocomplete",
            "providers": providers,
            "trend_type": idea.get("trend_type"),
            "is_rising": bool(idea.get("is_rising")),
            "trend_interest": idea.get("trend_interest"),
            "rising_value": idea.get("rising_value"),
        })

    if not scored_candidates:
        fb_primary, fb_supporting = _fallback_product_keywords(title, product_type)
        return {
            "research_available": False,
            "research_status": STATUS_SHOPIFY_ONLY,
            "research_reason": "External keyword suggestions did not match the product's verified Shopify identity; using product name and type.",
            "providers_used": research_result.get("providers_used") or ["Shopify Product Record"],
            "source": research_result.get("source") or "Shopify Product Record",
            "country": research_result.get("country") or "IN",
            "language": research_result.get("language") or "en",
            "retrieved_at": research_result.get("retrieved_at"),
            "interest_summary": research_result.get("interest_summary"),
            "primary_keyword": fb_primary,
            "supporting_keywords": fb_supporting,
            "long_tail_keywords": [],
            "selected_keywords_with_evidence": [],
            "rejected_keywords": rejected_keywords,
            "selection_rationale": "Filtered out off-topic or ungrounded trending/autocomplete candidates; using product name and type.",
        }

    scored_candidates.sort(
        key=lambda c: (
            -(1 if c["is_commercial"] else 0),
            -c["score"],
            -(1 if c["is_rising"] else 0),
            -(c["trend_interest"] or 0),
            c["word_count"],
        )
    )

    # Prefer a close product match with commercial/transactional intent when available;
    # otherwise fall back to the highest-scoring non-trivia product match.
    non_trivia = [c for c in scored_candidates if not c["is_trivia_question"]]
    primary = (non_trivia[0] if non_trivia else scored_candidates[0])
    remaining = [c for c in scored_candidates if c["keyword"] != primary["keyword"]]

    commercial_supporting: list[dict[str, Any]] = []
    informational_list: list[dict[str, Any]] = []
    long_tail: list[dict[str, Any]] = []

    for cand in remaining:
        if cand["is_commercial"]:
            if len(commercial_supporting) < max_supporting:
                commercial_supporting.append(cand)
            elif cand["word_count"] >= 3 and len(long_tail) < max_long_tail:
                long_tail.append(cand)
        else:
            informational_list.append(cand)

    # Fill supporting keywords with commercial terms first, then long-tail / non-trivia
    # product matches up to max_supporting so trending mode can reach 4-5 supporting keywords.
    supporting = list(commercial_supporting)
    used_sup = {primary["keyword"], *(c["keyword"] for c in supporting)}
    if len(supporting) < max_supporting:
        for cand in remaining:
            if (
                cand["keyword"] not in used_sup
                and not cand["is_trivia_question"]
                and cand["word_count"] >= 3
            ):
                supporting.append(cand)
                used_sup.add(cand["keyword"])
                if len(supporting) >= max_supporting:
                    break
    if len(supporting) < max_supporting:
        for cand in informational_list:
            if cand["keyword"] not in used_sup and not cand["is_trivia_question"]:
                supporting.append(cand)
                used_sup.add(cand["keyword"])
                if len(supporting) >= max_supporting:
                    break

    if len(long_tail) < max_long_tail:
        used_lt = {primary["keyword"], *(c["keyword"] for c in supporting), *(c["keyword"] for c in long_tail)}
        for cand in remaining:
            if (
                cand["keyword"] not in used_lt
                and not cand["is_trivia_question"]
                and cand["word_count"] >= 3
                and len(long_tail) < max_long_tail
            ):
                long_tail.append(cand)
                used_lt.add(cand["keyword"])

    selected_all = [primary, *supporting, *long_tail]
    commercial_available = primary["is_commercial"] or len(commercial_supporting) > 0
    commercial_relevance_status = (
        "Commercial Keywords Available"
        if commercial_available
        else "Limited Commercial Evidence (Informational Only)"
    )

    primary_kw = primary["keyword"]
    provider_label = ", ".join(primary["providers"])
    trend_note = (
        "rising trend"
        if primary.get("is_rising")
        else (f"trend interest {primary['trend_interest']}/100" if isinstance(primary.get("trend_interest"), int) else "product-relevant search suggestion")
    )
    rationale = (
        f"Selected '{primary_kw}' as primary keyword (score {primary['score']}, "
        f"{trend_note}, {commercial_relevance_status}) from {provider_label}."
    )

    intent_summary: dict[str, list[str]] = {}
    for cand in selected_all + informational_list[:5]:
        for intent_key in (cand.get("intents") or [cand.get("intent") or "informational"]):
            bucket = intent_summary.setdefault(intent_key, [])
            if cand["keyword"] not in bucket:
                bucket.append(cand["keyword"])
    intent_distribution = {k: len(v) for k, v in intent_summary.items()}

    return {
        "research_available": True,
        "research_status": research_result.get("research_status") or research_result.get("status") or STATUS_SHOPIFY_ONLY,
        "is_cached": bool(research_result.get("is_cached") or research_result.get("cache_hit")),
        "research_freshness": research_result.get("research_freshness") or ("Cached" if research_result.get("cache_hit") else "Live"),
        "research_reason": research_result.get("reason"),
        "providers_used": research_result.get("providers_used") or [],
        "source": research_result.get("source") or provider_label,
        "country": research_result.get("country") or "IN",
        "language": research_result.get("language") or "en",
        "retrieved_at": research_result.get("retrieved_at"),
        "interest_summary": research_result.get("interest_summary"),
        "primary_keyword": primary_kw,
        "supporting_keywords": [c["keyword"] for c in supporting],
        "commercial_supporting_keywords": [c["keyword"] for c in commercial_supporting],
        "informational_keywords": [c["keyword"] for c in informational_list[:5]],
        "long_tail_keywords": [c["keyword"] for c in long_tail],
        "commercial_keywords_available": commercial_available,
        "commercial_relevance_status": commercial_relevance_status,
        "intent_summary": intent_summary,
        "intent_distribution": intent_distribution,
        "selected_keywords_with_evidence": selected_all,
        "rejected_keywords": rejected_keywords,
        "evidence_completeness": profile.get("evidence_completeness"),
        "selection_rationale": rationale,
    }
