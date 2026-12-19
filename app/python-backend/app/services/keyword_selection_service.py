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
    _stem,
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


_SEO_TITLE_MAX_LEN = 60
_SEO_TITLE_SEPARATOR = " | "
_PRIMARY_MIN_WORDS = 2
_PRIMARY_MAX_WORDS = 4

_PRICE_DISCOUNT_TOKENS = {
    "price", "prices", "cost", "cheap", "cheapest", "discount", "discounts",
    "deal", "deals", "offer", "offers", "sale", "lowest", "budget",
    "affordable", "wholesale", "mrp", "rate",
}

_PRICE_QUESTION_TOKENS = _PRICE_DISCOUNT_TOKENS | {
    "how", "what", "why", "when", "where", "which", "who",
    "vs", "review", "reviews", "meaning", "near",
}

_TRAILING_COMMERCIAL_MODIFIERS = {
    "price", "prices", "cost", "buy", "online", "shop", "order", "sale", "best", "cheap",
    "cheapest", "discount", "discounts", "offer", "offers", "affordable", "budget",
    "near", "me", "for", "in", "at", "delivery", "store", "deal", "deals", "rate", "mrp",
}

_GENERIC_TRANSACTIONAL_WORDS = {
    "buy", "shop", "order", "online", "store", "delivery", "shipping",
}


def is_price_or_discount_phrase(keyword: str) -> bool:
    """Return True if a phrase contains price, cheap, discount, or deal-style terms."""
    toks = set(re.findall(r"[a-z0-9]+", (keyword or "").casefold()))
    return bool(toks & _PRICE_DISCOUNT_TOKENS)


def are_all_qualifiers_grounded(
    keyword: str,
    facts_corpus: str,
    corpus_tokens: set[str] | None = None,
    allowed_stems: set[str] | None = None,
) -> bool:
    """Return True only if every qualifier/content word in `keyword` is grounded in product data.

    Generic and store-agnostic: no product, material, or category word lists.
    """
    raw_words = re.findall(r"[a-z0-9]+", (keyword or "").casefold())
    content_words = [
        w for w in raw_words
        if len(w) >= 2 and w not in _STOPWORDS and w not in _GENERIC_TRANSACTIONAL_WORDS
    ]
    if not content_words:
        return False
    c_tokens = corpus_tokens if corpus_tokens is not None else _tokenize(facts_corpus)
    c_stems = {_stem(t) for t in c_tokens} | set(allowed_stems or set())
    if facts_corpus:
        f_toks = set(re.findall(r"[a-z0-9]+", facts_corpus.casefold()))
        c_tokens = c_tokens | f_toks
        c_stems = c_stems | {_stem(t) for t in f_toks}
    for w in content_words:
        if w in c_tokens or _stem(w) in c_stems:
            continue
        return False
    return True


def _compute_title_budget(
    vendor: str,
    *,
    title_limit: int = _SEO_TITLE_MAX_LEN,
    separator: str = _SEO_TITLE_SEPARATOR,
) -> int:
    """Derive max primary keyword length from real SEO title budget (limit - brand - separator)."""
    clean_vendor = (vendor or "").strip()
    if clean_vendor:
        return max(20, title_limit - len(clean_vendor) - len(separator))
    return title_limit


def _extract_numeric_tokens(text: str) -> tuple[set[str], set[str]]:
    """Return (bare_numbers, number_unit_pairs) found in text via generic regex (no unit lists)."""
    low = re.sub(r"\s+", " ", (text or "").casefold())
    bare_nums = set(re.findall(r"\b\d+(?:\.\d+)?\b", low))
    num_units: set[str] = set()
    for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*([a-z]+)\b", low):
        num_units.add(f"{m.group(1)} {m.group(2)}")
        num_units.add(f"{m.group(1)}{m.group(2)}")
    for m in re.finditer(r"\b(\d+(?:\.\d+)?)([a-z]+)\b", low):
        bare_nums.add(m.group(1))
        num_units.add(f"{m.group(1)}{m.group(2)}")
        num_units.add(f"{m.group(1)} {m.group(2)}")
    return bare_nums, num_units


def _has_unverified_numeric_claim(keyword: str, facts_corpus: str) -> bool:
    """Reject a keyword if it contains any number or number+unit not present in product data."""
    kw_nums, kw_units = _extract_numeric_tokens(keyword)
    if not kw_nums and not kw_units:
        return False
    corpus_nums, corpus_units = _extract_numeric_tokens(facts_corpus)
    if not kw_nums.issubset(corpus_nums):
        return True
    # Only fail a unit pair if the exact number appears with an alpha unit absent from corpus
    low_kw = re.sub(r"\s+", " ", (keyword or "").casefold())
    for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*([a-z]+)\b", low_kw):
        num, unit = m.group(1), m.group(2)
        if unit in _STOPWORDS or unit in _TRAILING_COMMERCIAL_MODIFIERS:
            continue
        if f"{num}{unit}" not in corpus_units and f"{num} {unit}" not in corpus_units:
            return True
    return False


def _has_head_noun_conflict(
    keyword: str,
    profile: dict[str, Any],
    corpus_tokens: set[str],
) -> str | None:
    """Reject a candidate whose head noun or immediate subtype modifier contradicts the product."""
    if not profile.get("supported_language", True):
        return None
    head_stems: set[str] = set()
    for key in ("title_head_noun_term", "product_type_head_noun_term", "head_noun_term"):
        val = str(profile.get(key) or "").strip()
        if val:
            head_stems.add(_stem(val))
    head_stems |= set(profile.get("class_stems") or set())
    if not head_stems:
        return None

    corpus_stems = {_stem(t) for t in corpus_tokens} | set(profile.get("allowed_stems") or set())
    raw_words = re.findall(r"[a-z0-9]+", (keyword or "").casefold())
    # Strip trailing generic transactional/stop words to find the noun phrase head
    core = list(raw_words)
    while core and (core[-1] in _STOPWORDS or core[-1] in _TRAILING_COMMERCIAL_MODIFIERS):
        core.pop()
    if not core:
        return None

    last = core[-1]
    last_stem = _stem(last)
    if last_stem in head_stems:
        # Check immediate modifier before the head noun (e.g. "nose" in "nose ring" vs "ring")
        if len(core) >= 2:
            prev = core[-2]
            prev_stem = _stem(prev)
            if (
                prev not in _STOPWORDS
                and prev not in _TRAILING_COMMERCIAL_MODIFIERS
                and prev not in corpus_tokens
                and prev_stem not in corpus_stems
            ):
                return f"head_noun_conflict:{prev} {last}"
        return None

    # Candidate ends in a completely different noun not grounded in product data
    if last not in corpus_tokens and last_stem not in corpus_stems:
        return f"head_noun_mismatch:{last}"
    return None


def _is_price_or_question(keyword: str, is_trivia_question: bool) -> bool:
    if is_trivia_question or "?" in (keyword or ""):
        return True
    toks = set(re.findall(r"[a-z0-9]+", (keyword or "").casefold()))
    return bool(toks & _PRICE_QUESTION_TOKENS)


def _is_primary_eligible(
    keyword: str,
    *,
    title_budget: int,
    is_trivia_question: bool,
    allow_single_word: bool = False,
) -> bool:
    kw_clean = re.sub(r"\s+", " ", (keyword or "").strip())
    if not kw_clean or len(kw_clean) > title_budget:
        return False
    wc = len(kw_clean.split())
    min_w = 1 if allow_single_word else _PRIMARY_MIN_WORDS
    if wc < min_w or wc > _PRIMARY_MAX_WORDS:
        return False
    if _is_price_or_question(kw_clean, is_trivia_question):
        return False
    return True


def _build_product_candidates(
    title: str,
    product_type: str,
    tags: list[str],
    category: str,
    *,
    title_budget: int,
    profile: dict[str, Any],
) -> list[str]:
    """Build valid 2-4 word keyword candidates from the product's own data within title_budget."""
    candidates: list[str] = []
    seen: set[str] = set()

    head_stems = {
        _stem(str(profile.get(k) or "").strip())
        for k in ("title_head_noun_term", "product_type_head_noun_term", "head_noun_term")
        if str(profile.get(k) or "").strip()
    } | set(profile.get("class_stems") or set())

    def _add(phrase: str) -> None:
        cleaned = re.sub(r"\s+", " ", (phrase or "").strip(" -|:,;"))
        if not cleaned or len(cleaned) > title_budget:
            return
        words = cleaned.split()
        if not (1 <= len(words) <= _PRIMARY_MAX_WORDS):
            return
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            candidates.append(cleaned)

    clean_title = re.sub(r"\s+", " ", (title or "").strip())
    head_title = re.split(r"\s+[-|:–—]\s+", clean_title)[0].strip() if clean_title else ""
    t_words = [w for w in head_title.split() if re.search(r"[A-Za-z0-9]", w)]

    # 1. Exact cleaned title head if it fits 2-4 words and budget
    if _PRIMARY_MIN_WORDS <= len(t_words) <= _PRIMARY_MAX_WORDS:
        _add(" ".join(t_words))

    # 2. Contiguous 2-4 word windows from the product title (prefer head-noun windows)
    for size in (4, 3, 2):
        if len(t_words) >= size:
            for i in range(len(t_words) - size + 1):
                chunk = " ".join(t_words[i : i + size])
                chunk_stems = {_stem(w) for w in re.findall(r"[a-z0-9]+", chunk.casefold())}
                if not head_stems or (chunk_stems & head_stems):
                    _add(chunk)

    # 3. Title + product_type if type isn't already in title
    clean_type = re.sub(r"\s+", " ", (product_type or "").strip())
    if clean_type and head_title and clean_type.casefold() not in head_title.casefold():
        _add(f"{head_title} {clean_type}")
        if t_words:
            _add(f"{t_words[0]} {clean_type}")

    # 4. Tags and leaf category combined with head noun when helpful
    head_term = str(profile.get("title_head_noun_term") or profile.get("head_noun_term") or "").strip()
    if category and category.casefold() != "uncategorized":
        leaf = category.split(">")[-1].strip()
        if leaf:
            _add(leaf)
            if head_term and _stem(head_term) not in {_stem(w) for w in re.findall(r"[a-z0-9]+", leaf.casefold())}:
                _add(f"{head_term} {leaf}")
    for tag in tags[:5]:
        clean_tag = re.sub(r"\s+", " ", (tag or "").strip())
        if clean_tag and not _has_unverified_numeric_claim(clean_tag, f"{title} {product_type} {category}"):
            _add(clean_tag)

    # 5. Fallback single-word title/type only if nothing else was generated
    if not candidates:
        if t_words:
            _add(t_words[0])
        elif clean_type:
            _add(clean_type)

    return candidates


def _fallback_product_keywords(
    title: str,
    product_type: str,
    *,
    title_budget: int = _SEO_TITLE_MAX_LEN,
) -> tuple[str | None, list[str]]:
    """Derive primary and supporting keywords from product name and type when no researched keywords match."""
    clean_title = re.sub(r"\s+", " ", (title or "").strip())
    clean_type = re.sub(r"\s+", " ", (product_type or "").strip())
    if not clean_title and not clean_type:
        return None, []
    head_title = re.split(r"\s+[-|:–—]\s+", clean_title)[0].strip() if clean_title else ""
    if head_title and clean_type and clean_type.casefold() not in head_title.casefold():
        combined = f"{head_title} {clean_type}"
        primary = combined if (len(combined) <= title_budget and len(combined.split()) <= _PRIMARY_MAX_WORDS) else head_title
        supporting = [clean_type]
    else:
        primary = head_title or clean_type
        supporting = [clean_type] if clean_type and clean_type.casefold() != primary.casefold() else []
    if primary and (len(primary) > title_budget or len(primary.split()) > _PRIMARY_MAX_WORDS):
        words = primary.split()
        kept: list[str] = []
        for w in words:
            cand = " ".join([*kept, w])
            if len(cand) <= title_budget and len(kept) < _PRIMARY_MAX_WORDS:
                kept.append(w)
            else:
                break
        if kept:
            primary = " ".join(kept)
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
    vendor = str(product.get("vendor") or "").strip()
    product_type = str(product.get("productType") or "").strip()
    category = str(((product.get("category") or {}).get("fullName") or "")).strip()
    tags = [str(t).strip() for t in (product.get("tags") or []) if str(t).strip()]
    collections = (research_result or {}).get("collections") or []
    title_budget = _compute_title_budget(vendor)

    raw_desc_html = str(product.get("descriptionHtml") or "")
    plain_desc = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", raw_desc_html)).strip()
    variant_titles = [
        str(v.get("title")).strip()
        for v in ((product.get("variants") or {}).get("nodes") or [])
        if isinstance(v, dict) and v.get("title") and str(v.get("title")).strip().casefold() not in {"default", "default title"}
    ]
    raw_mf = product.get("metafields")
    mf_nodes = raw_mf.get("nodes", []) if isinstance(raw_mf, dict) else (raw_mf if isinstance(raw_mf, list) else [])
    mf_vals = [str(m.get("value")).strip() for m in mf_nodes if isinstance(m, dict) and m.get("value")]
    facts_corpus = " ".join(
        p for p in (title, vendor, product_type, category, " ".join(tags), " ".join(str(c) for c in collections), plain_desc, " ".join(variant_titles), " ".join(mf_vals)) if p
    )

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
        fb_primary, fb_supporting = _fallback_product_keywords(title, product_type, title_budget=title_budget)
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
        if _has_unverified_numeric_claim(kw, facts_corpus):
            rejected_keywords.append({"keyword": kw, "reason": "unverified_numeric_claim"})
            continue
        head_conflict = _has_head_noun_conflict(kw, profile, corpus_tokens)
        if head_conflict:
            rejected_keywords.append({"keyword": kw, "reason": head_conflict})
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

        is_trivia = kw_norm.startswith(_INFORMATIONAL_ONLY_PREFIXES)
        is_price_disc = is_price_or_discount_phrase(kw)
        all_grounded = are_all_qualifiers_grounded(
            kw,
            facts_corpus,
            corpus_tokens=corpus_tokens,
            allowed_stems=set(profile.get("allowed_stems") or set()),
        )
        if not all_grounded:
            rejected_keywords.append({"keyword": kw, "reason": "ungrounded_qualifier"})
        if is_price_disc:
            rejected_keywords.append({"keyword": kw, "reason": "price_or_discount_phrase"})
        primary_eligible = (
            all_grounded
            and not is_price_disc
            and _is_primary_eligible(
                kw,
                title_budget=title_budget,
                is_trivia_question=is_trivia,
            )
        )
        copy_eligible = all_grounded and not is_price_disc and not is_trivia
        providers = list(idea.get("providers") or [idea.get("provider") or "Google Autocomplete"])
        scored_candidates.append({
            "keyword": kw,
            "score": total_score,
            "word_count": len(kw_norm.split()),
            "intents": intents,
            "intent": idea.get("intent") or intents[0],
            "is_commercial": bool(set(intents) & {"commercial", "transactional"}),
            "is_trivia_question": is_trivia,
            "is_price_or_discount": is_price_disc,
            "all_qualifiers_grounded": all_grounded,
            "copy_eligible": copy_eligible,
            "primary_eligible": primary_eligible,
            "is_price_or_question": _is_price_or_question(kw, is_trivia),
            "source": idea.get("source") or "google_autocomplete",
            "providers": providers,
            "trend_type": idea.get("trend_type"),
            "is_rising": bool(idea.get("is_rising")),
            "trend_interest": idea.get("trend_interest"),
            "rising_value": idea.get("rising_value"),
            "from_product_data": False,
        })

    # Build product-data candidates (title, productType, tags, category) and rank them
    # using keyword research evidence so the primary is always grounded and fits SEO title.
    product_data_candidates = _build_product_candidates(
        title, product_type, tags, category, title_budget=title_budget, profile=profile,
    )
    for prod_kw in product_data_candidates:
        prod_norm = re.sub(r"\s+", " ", prod_kw.casefold()).strip()
        if prod_norm in seen_norm:
            continue
        prod_tokens = _tokenize(prod_kw)
        if not prod_tokens:
            continue
        if _has_unverified_numeric_claim(prod_kw, facts_corpus):
            continue
        if _has_head_noun_conflict(prod_kw, profile, corpus_tokens):
            continue
        # Boost product candidate using matching valid researched keyword evidence
        research_boost = 0.0
        matched_providers: list[str] = ["Shopify Product Record"]
        matched_rising = False
        matched_interest: int | None = None
        for rc in scored_candidates:
            rc_tokens = _tokenize(rc["keyword"])
            if not rc_tokens:
                continue
            ov = len(prod_tokens & rc_tokens) / max(1, len(prod_tokens))
            if ov >= 0.75:
                research_boost = max(research_boost, min(0.20, rc["score"] * 0.25))
                if rc.get("is_rising"):
                    matched_rising = True
                ti = rc.get("trend_interest")
                if isinstance(ti, int) and (matched_interest is None or ti > matched_interest):
                    matched_interest = ti
                for p in rc.get("providers") or []:
                    if p not in matched_providers:
                        matched_providers.append(p)
        title_ov = len(prod_tokens & title_tokens) / max(1, len(title_tokens)) if title_tokens else 0.0
        identity_ov = len(prod_tokens & identity_tokens) / max(1, len(prod_tokens))
        exact_title_bonus = (
            0.12 if title and prod_norm == re.sub(r"\s+", " ", title.casefold()).strip() else 0.0
        )
        prod_score = round((0.45 * title_ov) + (0.25 * identity_ov) + exact_title_bonus + research_boost, 4)
        seen_norm.add(prod_norm)
        scored_candidates.append({
            "keyword": prod_kw,
            "score": prod_score,
            "word_count": len(prod_norm.split()),
            "intents": ["commercial"],
            "intent": "commercial",
            "is_commercial": False,
            "is_trivia_question": False,
            "is_price_or_discount": False,
            "all_qualifiers_grounded": True,
            "copy_eligible": True,
            "primary_eligible": _is_primary_eligible(
                prod_kw,
                title_budget=title_budget,
                is_trivia_question=False,
                allow_single_word=(len(product_data_candidates) == 1),
            ),
            "is_price_or_question": False,
            "source": "product_data",
            "providers": matched_providers,
            "trend_type": None,
            "is_rising": matched_rising,
            "trend_interest": matched_interest,
            "rising_value": None,
            "from_product_data": True,
        })

    if not scored_candidates:
        fb_primary, fb_supporting = _fallback_product_keywords(title, product_type, title_budget=title_budget)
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
            -(1 if c.get("primary_eligible") else 0),
            -(1 if c.get("from_product_data") else 0),
            -(1 if c["is_commercial"] else 0),
            -c["score"],
            -(1 if c["is_rising"] else 0),
            -(c["trend_interest"] or 0),
            abs(c["word_count"] - 3),
        )
    )

    # Pick primary strictly from eligible (2-4 words, fits SEO title budget, no price/question/trivia).
    # Long-tail, question, and price-style phrases are routed to supporting / long_tail / FAQ below.
    eligible_primary = [c for c in scored_candidates if c.get("primary_eligible")]
    if eligible_primary:
        primary = eligible_primary[0]
    else:
        fb_primary, _ = _fallback_product_keywords(title, product_type, title_budget=title_budget)
        primary_kw_fb = fb_primary or scored_candidates[0]["keyword"]
        primary = {
            "keyword": primary_kw_fb,
            "score": 0.5,
            "word_count": len(primary_kw_fb.split()),
            "intents": ["commercial"],
            "intent": "commercial",
            "is_commercial": False,
            "is_trivia_question": False,
            "primary_eligible": True,
            "is_price_or_question": False,
            "source": "product_data",
            "providers": ["Shopify Product Record"],
            "trend_type": None,
            "is_rising": False,
            "trend_interest": None,
            "rising_value": None,
            "from_product_data": True,
        }
    remaining = [c for c in scored_candidates if c["keyword"].casefold() != primary["keyword"].casefold()]

    commercial_supporting: list[dict[str, Any]] = []
    informational_list: list[dict[str, Any]] = []
    long_tail: list[dict[str, Any]] = []
    research_only: list[dict[str, Any]] = []

    for cand in remaining:
        # Ungrounded qualifiers or price/discount phrases stay in research panel ONLY
        # and are never promoted to supporting_keywords / tags / copy.
        if not cand.get("all_qualifiers_grounded", True) or cand.get("is_price_or_discount", False):
            research_only.append(cand)
            continue
        if cand.get("is_trivia_question"):
            informational_list.append(cand)
        elif cand.get("is_price_or_question") or cand["word_count"] > _PRIMARY_MAX_WORDS or len(cand["keyword"]) > title_budget:
            if len(long_tail) < max_long_tail:
                long_tail.append(cand)
            else:
                informational_list.append(cand)
        elif cand["is_commercial"]:
            if len(commercial_supporting) < max_supporting:
                commercial_supporting.append(cand)
            elif cand["word_count"] >= 3 and len(long_tail) < max_long_tail:
                long_tail.append(cand)
        else:
            informational_list.append(cand)

    # Fill supporting keywords ONLY with grounded, non-price/discount, non-trivia candidates.
    supporting = list(commercial_supporting)
    used_sup = {primary["keyword"].casefold(), *(c["keyword"].casefold() for c in supporting)}
    if len(supporting) < max_supporting:
        for cand in remaining:
            if (
                cand["keyword"].casefold() not in used_sup
                and cand.get("copy_eligible", True)
                and not cand.get("is_price_or_question")
                and cand["word_count"] >= 2
            ):
                supporting.append(cand)
                used_sup.add(cand["keyword"].casefold())
                if len(supporting) >= max_supporting:
                    break
    if len(supporting) < max_supporting:
        for cand in informational_list:
            if cand["keyword"].casefold() not in used_sup and cand.get("copy_eligible", True):
                supporting.append(cand)
                used_sup.add(cand["keyword"].casefold())
                if len(supporting) >= max_supporting:
                    break

    if len(long_tail) < max_long_tail:
        used_lt = {
            primary["keyword"].casefold(),
            *(c["keyword"].casefold() for c in supporting),
            *(c["keyword"].casefold() for c in long_tail),
        }
        for cand in remaining:
            if (
                cand["keyword"].casefold() not in used_lt
                and cand.get("copy_eligible", True)
                and cand["word_count"] >= 3
                and len(long_tail) < max_long_tail
            ):
                long_tail.append(cand)
                used_lt.add(cand["keyword"].casefold())

    def _dedupe_ci(items: list[str]) -> list[str]:
        out: list[str] = []
        seen_ci: set[str] = set()
        for item in items:
            s = re.sub(r"\s+", " ", str(item or "").strip())
            key = s.casefold()
            if s and key not in seen_ci:
                seen_ci.add(key)
                out.append(s)
        return out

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
            if cand["keyword"].casefold() not in {b.casefold() for b in bucket}:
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
        "supporting_keywords": _dedupe_ci([c["keyword"] for c in supporting]),
        "commercial_supporting_keywords": _dedupe_ci([c["keyword"] for c in commercial_supporting]),
        "informational_keywords": _dedupe_ci([c["keyword"] for c in informational_list])[:5],
        "long_tail_keywords": _dedupe_ci([c["keyword"] for c in long_tail]),
        "research_only_keywords": _dedupe_ci([c["keyword"] for c in research_only]),
        "commercial_keywords_available": commercial_available,
        "commercial_relevance_status": commercial_relevance_status,
        "intent_summary": intent_summary,
        "intent_distribution": intent_distribution,
        "selected_keywords_with_evidence": selected_all,
        "rejected_keywords": rejected_keywords,
        "evidence_completeness": profile.get("evidence_completeness"),
        "selection_rationale": rationale,
    }
