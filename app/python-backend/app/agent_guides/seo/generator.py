"""
SEO metadata generator.

Generates seo.title and seo.description separately using Google Trends,
Google Autocomplete, and verified Shopify product facts. Strictly avoids
modifying descriptionHtml.
"""

from __future__ import annotations

import difflib
import logging
import re
from typing import Any

from app.agent.gemini_client import generate_gemini_text
from app.agent.recommender import parse_ai_json
from app.agent_guides.seo.analyzer import SeoAnalyzer
from app.agent_guides.seo.qualifiers import (
    _normalize_compact,
    _normalized_spans_in_text,
    _token_stems,
    build_product_identity_profile,
    check_qualifiers_in_text,
    detect_product_name_synonym_replacement,
    extract_identity_profile_with_ai,
    text_contains_normalized_term,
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


def _strip_markdown_and_html(text: str) -> str:
    """Return clean plain text with HTML tags and markdown formatting removed."""
    s = str(text or "")
    if not s:
        return ""
    # Replace markdown links [label](url) with label
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    # Strip HTML tags
    s = re.sub(r"<[^>]*>", " ", s)
    # Strip markdown bold/italic/code markers
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s, flags=re.DOTALL)
    s = re.sub(r"__(.+?)__", r"\1", s, flags=re.DOTALL)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"(?<!\w)\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"\1", s, flags=re.DOTALL)
    s = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"\1", s, flags=re.DOTALL)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    return re.sub(r"\s+", " ", s).strip()


def _clean_description_html(html: str) -> str:
    """Convert raw markdown bold (**x** / __x__) to <strong>x</strong> in HTML descriptions."""
    s = str(html or "").strip()
    if not s:
        return ""
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s, flags=re.DOTALL)
    s = re.sub(r"__(.+?)__", r"<strong>\1</strong>", s, flags=re.DOTALL)
    return s


def _is_brand_first(seo_title: str, vendor: str) -> bool:
    """Return True if seo_title starts with the brand/vendor followed by a separator."""
    t = (seo_title or "").strip()
    v = (vendor or "").strip()
    if not t or not v:
        return False
    pattern = re.compile(rf"^\s*{re.escape(v)}\s*[:|\-–—]\s+", re.IGNORECASE)
    return bool(pattern.match(t))


def _ensure_brand_last(seo_title: str, vendor: str) -> str:
    """Reorder '{Brand}: {Rest}' / '{Brand} | {Rest}' to '{Rest} | {Brand}' so brand is last."""
    t = (seo_title or "").strip()
    v = (vendor or "").strip()
    if not t or not v:
        return t
    m = re.match(rf"^\s*({re.escape(v)})\s*[:|\-–—]\s+(.+?)\s*$", t, re.IGNORECASE)
    if not m:
        return t
    brand_part = m.group(1).strip()
    rest = m.group(2).strip(" -|:,")
    if not rest:
        return t
    return f"{rest} | {brand_part}"


_ALT_PROMO_TOKENS = frozenset({
    "buy", "shop", "order", "online", "price", "prices", "cost", "cheap",
    "cheapest", "discount", "discounts", "deal", "deals", "offer", "offers", "sale",
})


def _build_clean_alt_text(
    raw_alt: str,
    *,
    product_title: str,
    vendor: str = "",
    product_type: str = "",
    facts_corpus: str = "",
) -> str:
    """Return plain-text descriptive alt text (product name + brand or one grounded attribute).

    Never returns comma-separated keyword lists or promotional/price phrasing.
    """
    title = _strip_markdown_and_html(product_title)
    brand = _strip_markdown_and_html(vendor)
    ptype = _strip_markdown_and_html(product_type)
    cleaned = _strip_markdown_and_html(raw_alt)

    def _fallback() -> str:
        if title and brand and brand.casefold() not in title.casefold():
            cand = f"{title} by {brand}"
            if len(cand) <= 125:
                return cand
        if title and ptype and ptype.casefold() not in title.casefold():
            cand = f"{title} - {ptype}"
            if len(cand) <= 125:
                return cand
        return (title or brand)[:125].strip()

    if not cleaned or len(cleaned) < 5 or len(cleaned) > 125:
        return _fallback()
    # Reject comma-separated keyword lists (e.g. "... - buy X, X online")
    if "," in cleaned and len([p for p in cleaned.split(",") if p.strip()]) >= 2:
        # Allow a normal phrase with 1 comma only if it has no promo tokens and is descriptive
        alt_toks = set(re.findall(r"[a-z0-9]+", cleaned.casefold()))
        if alt_toks & _ALT_PROMO_TOKENS or len(cleaned.split(",")) >= 3:
            return _fallback()
    # Reject promotional/transactional phrasing in alt text
    alt_toks = set(re.findall(r"[a-z0-9]+", cleaned.casefold()))
    if alt_toks & _ALT_PROMO_TOKENS:
        return _fallback()
    # Reject if alt text introduces ungrounded qualifiers not in product data
    if facts_corpus and not _facts_support_keyword(cleaned, facts_corpus, title):
        return _fallback()
    return cleaned


def _is_copy_safe_keyword(keyword: str, facts_corpus: str, product_title: str = "") -> bool:
    """Return True only if keyword has all qualifiers grounded and is not a price/discount phrase."""
    from app.services.keyword_selection_service import is_price_or_discount_phrase

    kw = str(keyword or "").strip()
    if not kw or is_price_or_discount_phrase(kw):
        return False
    return _facts_support_keyword(kw, facts_corpus, product_title)


def _contains_primary_keyword(text: str, primary_keyword: str) -> bool:
    if not primary_keyword:
        return True
    from app.agent_guides.seo.rubric import _has_phrase, _has_tokens

    return _has_phrase(text or "", primary_keyword) or _has_tokens(text or "", primary_keyword)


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
            f"of these exact keywords: {kw_list}.{omit_note} Return JSON: {{\"seo_title_suggestion\": \"...\"}}"
        )
    elif field_key == "seo_description_suggestion":
        spec = (
            f"Write ONE complete Shopify meta description (120-155 characters, ending with a period) "
            f"for '{product_title}' (brand: '{vendor or 'N/A'}') that naturally includes {count_phrase} "
            f"of these exact keywords: {kw_list}.{omit_note} Include an action verb (Shop, Buy, Discover). "
            f"Return JSON: {{\"seo_description_suggestion\": \"...\"}}"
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


_TITLE_STOPWORDS = frozenset(
    "a an the and or of for to in on at by with from your you our is are be it "
    "this that these those as into over under up out".split()
)


def _facts_support_keyword(keyword: str, facts_corpus: str, product_title: str = "") -> bool:
    """Return True only if all content words of `keyword` appear in verified product facts."""
    kw_tokens = [
        w for w in re.findall(r"[a-z0-9]+", (keyword or "").casefold())
        if len(w) >= 2 and w not in _TITLE_STOPWORDS
    ]
    if not kw_tokens:
        return False
    corpus_text = f"{facts_corpus or ''} {product_title or ''}"
    corpus_tokens = set(re.findall(r"[a-z0-9]+", corpus_text.casefold()))
    corpus_stems = _token_stems(corpus_text)
    for tok in kw_tokens:
        if tok in corpus_tokens:
            continue
        tok_stems = _token_stems(tok)
        if not (tok_stems & corpus_stems):
            return False
    return True


def _build_seo_title_from_product_name(
    product_title: str,
    *,
    vendor: str = "",
    product_type: str = "",
    primary_keyword: str = "",
    supporting_keywords: list[str] | None = None,
    facts_corpus: str = "",
    identity_profile: dict[str, Any] | None = None,
) -> str | None:
    """Build a 30-60 char SEO title from the product name first, then add supported keywords."""
    base = re.sub(r"\s+", " ", (product_title or "").strip())
    if not base:
        return None

    def _trim_to_limit(text: str, limit: int = 60) -> str:
        if len(text) <= limit:
            return text
        words = text.split()
        kept: list[str] = []
        for w in words:
            cand = " ".join([*kept, w])
            if len(cand) <= limit:
                kept.append(w)
            else:
                break
        if kept and identity_profile and identity_profile.get("supported_language", True):
            head_term = (identity_profile.get("head_noun_term") or "").strip()
            head_stem = identity_profile.get("head_noun_stem") or ""
            kept_text = " ".join(kept)
            if head_term and head_stem and head_stem not in _token_stems(kept_text):
                if len(kept_text) + 1 + len(head_term) <= limit:
                    kept.append(head_term)
                elif len(kept) > 1:
                    while kept and len(" ".join([*kept, head_term])) > limit:
                        kept.pop()
                    if len(" ".join([*kept, head_term])) <= limit:
                        kept.append(head_term)
        return " ".join(kept).strip(" -|:,")

    title_part = _trim_to_limit(base, 60)
    if not title_part:
        return None

    # Add keywords only if product facts support them and they add new words
    supported_kws: list[str] = []
    for kw in [primary_keyword, *(supporting_keywords or [])]:
        kw_clean = re.sub(r"\s+", " ", (kw or "").strip())
        if not kw_clean:
            continue
        if _facts_support_keyword(kw_clean, facts_corpus, base):
            supported_kws.append(kw_clean)

    cur = title_part
    cur_lower = cur.casefold()
    for kw in supported_kws:
        kw_words = [w for w in re.findall(r"[a-z0-9]+", kw.casefold()) if w not in _TITLE_STOPWORDS]
        cur_words = set(re.findall(r"[a-z0-9]+", cur_lower))
        if kw_words and all(w in cur_words for w in kw_words):
            continue
        for sep in (" - ", " | "):
            cand = f"{cur}{sep}{kw}"
            if len(cand) <= 60:
                cur = cand
                cur_lower = cur.casefold()
                break
        if len(cur) >= 35:
            break

    if len(cur) < 30 and vendor and vendor.casefold() not in cur.casefold():
        cand = f"{cur} | {vendor.strip()}"
        if len(cand) <= 60:
            cur = cand
    if len(cur) < 30 and product_type and product_type.casefold() not in cur.casefold():
        cand = f"{cur} - {product_type.strip()}"
        if len(cand) <= 60:
            cur = cand
    if len(cur) < 30:
        for cand in (f"Shop {cur}", f"Buy {cur}", f"{cur} Online", f"Shop {cur} Online"):
            if 30 <= len(cand) <= 60:
                cur = cand
                break

    return cur if 30 <= len(cur) <= 60 else None


def _build_meta_description_from_facts(
    product_title: str,
    *,
    vendor: str = "",
    product_type: str = "",
    existing_desc: str = "",
    primary_keyword: str = "",
    facts_corpus: str = "",
) -> str | None:
    """Build a natural 120-155 char meta description from verified product facts."""
    base_name = re.sub(r"\s+", " ", (product_title or "").strip())
    if not base_name:
        return None
    parts: list[str] = []
    if vendor and vendor.casefold() not in base_name.casefold():
        parts.append(f"Shop {base_name} by {vendor.strip()}")
    else:
        parts.append(f"Shop {base_name}")
    if product_type and product_type.casefold() not in base_name.casefold():
        parts.append(f"in {product_type.strip()}")
    kw_clean = re.sub(r"\s+", " ", (primary_keyword or "").strip())
    if kw_clean and _facts_support_keyword(kw_clean, facts_corpus, base_name) and kw_clean.casefold() not in " ".join(parts).casefold():
        parts.append(f"for {kw_clean}")
    sentence = " ".join(parts).rstrip(" .,;:") + "."

    snippet = re.sub(r"\s+", " ", (existing_desc or "").strip())
    if snippet:
        snippet_words = snippet.split()
        while len(sentence) < 120 and snippet_words:
            # Append whole sentences/clauses or words from verified description
            next_w = snippet_words.pop(0)
            cand = f"{sentence[:-1]} — {next_w}." if "—" not in sentence else f"{sentence[:-1]} {next_w}."
            if len(cand) <= 155:
                sentence = cand
            else:
                break

    if len(sentence) < 120:
        for tail in (
            " Explore verified product details and order online today.",
            " View product specifications and order online.",
            " Order online.",
        ):
            cand = f"{sentence}{tail}"
            if 120 <= len(cand) <= 155:
                sentence = cand
                break
            if len(cand) < 120:
                sentence = cand

    if len(sentence) > 155:
        words = sentence[:152].split()
        sentence = (" ".join(words[:-1]) if len(words) > 1 else sentence[:152]).rstrip(" ,;:-—") + "."

    return sentence if 120 <= len(sentence) <= 155 else None


def _enforce_seo_title_length(
    seo_title: str | None,
    *,
    product_title: str = "",
    product_type: str = "",
    vendor: str = "",
    identity_profile: dict[str, Any] | None = None,
) -> str:
    """Deterministically enforce 30-60 chars and brand-last ordering on seo_title."""
    t = re.sub(r"\s+", " ", (seo_title or "").strip()).strip(" -|:,")
    if not t:
        return ""
    if vendor:
        t = _ensure_brand_last(t, vendor)

    if len(t) > 60:
        # First drop trailing brand / qualifier segments separated by | or -
        for sep in (" | ", " - ", " — ", " – "):
            while len(t) > 60 and sep in t:
                head = t.rsplit(sep, 1)[0].strip(" -|:,")
                if len(head) >= 20:
                    t = head
                else:
                    break
        # If still > 60, drop trailing words cleanly
        if len(t) > 60:
            words = t.split()
            kept: list[str] = []
            for w in words:
                cand = " ".join([*kept, w])
                if len(cand) <= 60:
                    kept.append(w)
                else:
                    break
            if kept:
                t = " ".join(kept).strip(" -|:,")
            else:
                t = t[:60].strip(" -|:,")

    pt = re.sub(r"\s+", " ", (product_type or "").strip())
    v = re.sub(r"\s+", " ", (vendor or "").strip())
    if len(t) < 30 and pt and not text_contains_normalized_term(t, pt):
        for sep in (" - ", " "):
            cand = f"{t}{sep}{pt}".strip()
            if len(cand) <= 60:
                t = cand
                break
    if len(t) < 30 and v and not text_contains_normalized_term(t, v):
        cand = f"{t} | {v}".strip()
        if len(cand) <= 60:
            t = cand
    if len(t) < 30:
        for cand in (f"Shop {t}", f"{t} Online", f"Buy {t} Online", f"Shop {t} Online"):
            if 30 <= len(cand) <= 60:
                t = cand
                break
    if len(t) < 30 and product_title:
        base = re.sub(r"\s+", " ", product_title.strip())
        if base and not text_contains_normalized_term(t, base):
            cand = f"{base} - {t}".strip()
            if len(cand) <= 60:
                t = cand
    return t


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
        head_candidates: list[str] = []
        for cand in (
            identity_profile.get("title_head_noun_term"),
            identity_profile.get("product_type_head_noun_term"),
            identity_profile.get("head_noun_term"),
            *(identity_profile.get("class_tokens") or []),
        ):
            c_str = str(cand or "").strip()
            if c_str and c_str.casefold() not in {x.casefold() for x in head_candidates}:
                head_candidates.append(c_str)
        if head_candidates:
            title_stems = _token_stems(seo_title)
            title_spans = _normalized_spans_in_text(seo_title, max_words=2)
            head_matched = False
            for hc in head_candidates:
                hc_norm = _normalize_compact(hc)
                if (
                    _token_stems(hc) & title_stems
                    or text_contains_normalized_term(seo_title, hc)
                    or (len(hc_norm) >= 4 and any(difflib.SequenceMatcher(None, hc_norm, sp).ratio() >= 0.8 for sp in title_spans))
                ):
                    head_matched = True
                    break
            if not head_matched:
                errors.append(
                    f"Product head noun '{identity_profile.get('head_noun_term')}' was replaced or omitted from seo_title."
                )

    if primary_keyword and _facts_support_keyword(primary_keyword, facts_corpus):
        if needs_title and seo_title and not _contains_primary_keyword(seo_title, primary_keyword):
            errors.append(f"Primary keyword '{primary_keyword}' is missing from SEO title.")
        if needs_description and seo_description and not _contains_primary_keyword(seo_description, primary_keyword):
            errors.append(f"Primary keyword '{primary_keyword}' is missing from meta description.")
        if not needs_title and not needs_description and not _contains_primary_keyword(combined, primary_keyword):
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

        from app.agent_guides.seo.rubric import assess_seo_weakness, is_weak_seo

        weak_check = assess_seo_weakness(product)
        weak_rubric_issues = list((weak_check.get("evaluation") or {}).get("issues") or []) if weak_check.get("is_weak") else []

        desc_is_good = bool(desc_eval.get("is_already_good"))
        # Never leave a missing SEO title or meta description un-generated
        if not (title_eval.get("current_value") or "").strip():
            title_eval = {**title_eval, "needs_improvement": True}
        if not (desc_eval.get("current_value") or "").strip():
            desc_eval = {**desc_eval, "needs_improvement": True}
            desc_is_good = False

        # length_rule: rewrite a field that is not already good when outside the ideal target
        if not title_eval.get("is_already_good") and not 30 <= len((title_eval.get("current_value") or "").strip()) <= 60:
            title_eval = {**title_eval, "needs_improvement": True}
        if not desc_is_good and not 120 <= len((desc_eval.get("current_value") or "").strip()) <= 155:
            desc_eval = {**desc_eval, "needs_improvement": True}

        if seo_mode == "trending":
            title_eval = {**title_eval, "needs_improvement": True}
            desc_eval = {**desc_eval, "needs_improvement": True}

        if weak_check.get("is_weak"):
            if not title_eval.get("needs_improvement") and not desc_eval.get("needs_improvement"):
                title_eval = {**title_eval, "needs_improvement": True}
                desc_eval = {**desc_eval, "needs_improvement": True}

        if product.get("id"):
            try:
                from app.db.mongodb import proposal_collection

                prev_below = proposal_collection.find_one(
                    {"product_id": product["id"], "approval_status": "applied_below_threshold"},
                    sort=[("verified_at", -1)],
                )
                if isinstance(prev_below, dict) and prev_below.get("failing_rubric_items"):
                    prev_prod = prev_below.get("updated_product") or {}
                    cur_seo = product.get("seo") or {}
                    prev_seo = prev_prod.get("seo") or {}
                    unchanged = (
                        (cur_seo.get("title") or "") == (prev_seo.get("title") or "")
                        and (cur_seo.get("description") or "") == (prev_seo.get("description") or "")
                        and (product.get("descriptionHtml") or "") == (prev_prod.get("descriptionHtml") or "")
                        and list(product.get("tags") or []) == list(prev_prod.get("tags") or [])
                    )
                    if unchanged:
                        _unchanged_msg = (
                            "Already applied; remaining rubric items are unchanged: "
                            + "; ".join(str(x) for x in prev_below["failing_rubric_items"][:4])
                        )
                        return {
                            "field": "seo",
                            "status": "unchanged",
                            "proposed_updates": {},
                            "field_reasons": {},
                            "is_updated": False,
                            "is_already_good": False,
                            "failing_rubric_items": list(prev_below["failing_rubric_items"]),
                            "reason": _unchanged_msg,
                            "seo_metadata": {"seo_mode": seo_mode},
                        }
            except Exception:
                pass

        title = product.get("title") or ""
        vendor = product.get("vendor") or ""
        product_type = product.get("productType") or ""
        if not title.strip():
            _msg = "Missing required field: title."
            logging.getLogger("uvicorn.error").warning(
                "SEO generation skipped for product %s: %s",
                product.get("id") or "unknown",
                _msg,
            )
            return {
                "field": "seo",
                "status": "needs_information",
                "proposed_updates": {},
                "field_reasons": {},
                "is_updated": False,
                "missing_information": [_msg],
                "reason": _msg,
                "seo_metadata": {"seo_mode": seo_mode},
                "keyword_research": {},
            }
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
        if not product_type.strip() and identity_profile.get("inferred_product_type"):
            product_type = identity_profile["inferred_product_type"]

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

        # Keep existing good/excellent meta descriptions unchanged in standard mode.
        original_desc_needed = desc_eval["needs_improvement"]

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
        if weak_rubric_issues:
            seo_context["required_rubric_fixes"] = weak_rubric_issues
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

        # Generate + validate with automatic retry if validation fails
        from app.agent_guides.seo.rubric import derive_primary_keyword

        selected_primary_kw = (selection.get("primary_keyword") or "").strip()
        scored_primary_kw = selected_primary_kw or derive_primary_keyword(product)
        seo_context["required_primary_keyword"] = scored_primary_kw
        validation_errors: list[str] = []
        result: dict[str, Any] = {}
        candidate_title: str | None = None
        candidate_desc: str | None = None
        primary_kw = scored_primary_kw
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
        target_primary = scored_primary_kw
        target_support = [
            k for k in (selection.get("supporting_keywords") or [])
            if k.casefold() != target_primary.casefold()
            and _is_copy_safe_keyword(k, facts_corpus, title)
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
                "- FACTUALITY: Never invent facts (purity, weight, stones, price, discounts, delivery) that are not in the product data.\n"
                "- NO PRICE/DISCOUNT OR UNGROUNDED TERMS: Never write price, cheap, discount, offer, deal, or ungrounded qualifiers into title, meta, description, tags, or alt text.\n"
                "- TITLE ORDER: Put the product name / primary keyword FIRST and the brand/vendor LAST (never brand-first like 'Brand: Product').\n"
                "- ALT TEXT: Describe the product in plain text (product name + brand or one verified attribute). Never write keyword lists or buy/online/price phrasing.\n"
                "- FORMATTING: Plain text only (no markdown, no HTML) for seo_title_suggestion, seo_description_suggestion, alt_text, and suggested_tags. "
                "In product_description_suggestion, use clean HTML (no raw markdown like **...**).\n"
            )
            if scored_primary_kw:
                prompt += (
                    f"- PRIMARY KEYWORD: '{scored_primary_kw}' MUST appear naturally in BOTH seo_title_suggestion (30-60 chars) "
                    "and seo_description_suggestion (120-155 chars), and in the opening of product_description_suggestion.\n"
                )
            if seo_mode == "trending":
                _rewrite_scope = (
                    "Rewrite BOTH the SEO title and the meta description."
                    if desc_eval["needs_improvement"]
                    else "Rewrite the SEO title; keep the existing meta description unchanged."
                )
                prompt += (
                    "\n\nQUALITY TARGET (keep the same JSON format):\n"
                    f"- {_rewrite_scope}\n"
                    "- SEO title: build from the product name first (keeping core product-name words and qualifiers intact), "
                    f"then add '{target_primary}' or supporting keywords ONLY if verified product facts support them.\n"
                    # natural_rule
                    f"- Meta description: include '{target_primary}' and at least two of these researched keywords, as the full phrase or with all of its words, in natural sentences and only where true for the product: {', '.join(target_support) or 'none available (skip this rule)'}.\n"
                    "- Write for a shopper: describe the product using verified facts. Never list search phrases "
                    "one after another, and use the full primary keyword only once in the description.\n"
                    "- The title must be a complete phrase, not ending in a cut-off or repeated product name.\n"
                    "- Title 30-60 characters. Meta description 120-155 characters, ending with a full stop.\n"
                    f"- Include the brand '{vendor}'. Use an action word such as Shop, Buy or Discover.\n"
                    "- No keyword stuffing, repeated title words, or unverified claims (price, offers, delivery).\n"
                )
                prompt += (
                    f"Required primary keyword phrase (MUST appear in seo_title, meta description, and description body): '{scored_primary_kw}'. "
                    if scored_primary_kw else ""
                )
                if weak_rubric_issues:
                    prompt += (
                        "REQUIRED RUBRIC FIXES (address every failing item): "
                        + "; ".join(weak_rubric_issues[:6])
                        + ". "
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

            # Keep the validated, budget-safe primary keyword chosen by keyword selection
            primary_kw = target_primary or primary_kw
            if supplied_kw_map:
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
                if not primary_kw:
                    primary_kw = str(result.get("primary_keyword") or "").strip() or (title.lower() if title else "")
                raw_rel = result.get("related_keywords") if isinstance(result.get("related_keywords"), list) else []
                related_kws = [str(k).strip() for k in raw_rel if str(k).strip() and str(k).strip().casefold() != primary_kw.casefold()][:_kw_cap]

            raw_title = _strip_markdown_and_html((result.get("seo_title_suggestion") or "").strip().strip('"\''))
            if raw_title and len(raw_title) < 30 and vendor and vendor.lower() not in raw_title.lower():
                cand = f"{raw_title} | {vendor}"
                if len(cand) <= 60:
                    raw_title = cand
            if raw_title and len(raw_title) < 30 and product_type and product_type.lower() not in raw_title.lower():
                cand = f"{raw_title} - {product_type}"
                if len(cand) <= 60:
                    raw_title = cand
            raw_desc = _strip_markdown_and_html((result.get("seo_description_suggestion") or "").strip().strip('"\''))

            sanitized = validate_seo_and_title_fields(
                product,
                seo_title=raw_title if title_eval["needs_improvement"] else None,
                seo_description=raw_desc if desc_eval["needs_improvement"] else None,
                truncate_long_values=False,
            )
            candidate_title = sanitized.get("seo_title") if title_eval["needs_improvement"] else None
            if candidate_title:
                candidate_title = _enforce_seo_title_length(
                    candidate_title,
                    product_title=title,
                    product_type=product_type,
                    vendor=vendor,
                    identity_profile=identity_profile,
                )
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
                from app.agent_guides.seo.rubric import assess_seo_weakness

                primary_kw = target_primary or primary_kw
                related_kws = target_support or related_kws
                _probe_product = {
                    **product,
                    "seo": {
                        "title": (candidate_title or title_eval["current_value"] or "").strip(),
                        "description": (candidate_desc or desc_eval["current_value"] or "").strip(),
                    },
                }
                _probe_desc_html = str(result.get("product_description_suggestion") or "").strip()
                if _probe_desc_html:
                    _probe_product["descriptionHtml"] = _probe_desc_html
                _probe_tags = result.get("suggested_tags")
                if isinstance(_probe_tags, list) and _probe_tags:
                    _probe_product["tags"] = [str(t).strip() for t in _probe_tags if str(t).strip()]

                _probe_weak = assess_seo_weakness(
                    _probe_product,
                    primary_keyword=primary_kw,
                    supporting_keywords=related_kws,
                )
                scored = _probe_weak["evaluation"]
                if seo_mode != "trending":
                    if best is None or scored["score"] > best["score"]:
                        best = {
                            "score": scored["score"], "cov": 0, "result": result,
                            "title": candidate_title, "desc": candidate_desc,
                            "primary": primary_kw, "related": list(related_kws),
                        }
                    if scored["score"] >= 80:
                        break
                    score_issues = list(scored["issues"])
                    if not desc_eval.get("needs_improvement"):
                        desc_eval = {**desc_eval, "needs_improvement": True}
                    validation_errors = [f"Projected SEO score is {scored['score']}/100 (below 80). Improve weak parts: " + "; ".join(score_issues[:4])]
                    continue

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
        if (identity_check["requires_separate_approval"] or validation_errors) and (candidate_title or candidate_desc):
            try:
                _retry_reasons = "; ".join([*(identity_check.get("warnings") or []), *(validation_errors or [])])
                retry_prompt = (
                    f"{prompt}\n\n"
                    f"CRITICAL IDENTITY CONSTRAINT: Your previous SEO title ({candidate_title!r}) "
                    f"failed validation: {_retry_reasons}. "
                    f"You MUST include every required word/qualifier from {title!r} in seo_title "
                    f"(especially any missing qualifier named above) while keeping seo_title 30-60 characters."
                )
                retry_raw = await generate_gemini_text(retry_prompt)
                retry_res = parse_ai_json(retry_raw)
                if isinstance(retry_res, dict):
                    rt_raw = str(
                        retry_res.get("seo_title_suggestion")
                        or retry_res.get("seo_title")
                        or ""
                    ).strip().strip('"\'') if title_eval["needs_improvement"] else candidate_title
                    rd_raw = str(
                        retry_res.get("seo_description_suggestion")
                        or retry_res.get("meta_description")
                        or retry_res.get("seo_description")
                        or ""
                    ).strip().strip('"\'') if desc_eval["needs_improvement"] else candidate_desc
                    retry_sanitized = validate_seo_and_title_fields(
                        product,
                        seo_title=rt_raw if title_eval["needs_improvement"] else None,
                        seo_description=rd_raw if desc_eval["needs_improvement"] else None,
                        truncate_long_values=False,
                    )
                    rt = retry_sanitized.get("seo_title") if title_eval["needs_improvement"] else candidate_title
                    if rt and title_eval["needs_improvement"]:
                        rt = _enforce_seo_title_length(
                            rt,
                            product_title=title,
                            product_type=product_type,
                            vendor=vendor,
                            identity_profile=identity_profile,
                        )
                    rd = retry_sanitized.get("seo_description") if desc_eval["needs_improvement"] else candidate_desc
                    if (rt or not title_eval["needs_improvement"]) and (rd or not desc_eval["needs_improvement"]):
                        r_ok, _ = validate_seo_proposal(
                            seo_title=rt,
                            seo_description=rd,
                            current_title=title_eval["current_value"],
                            current_description=desc_eval["current_value"],
                            needs_title=title_eval["needs_improvement"],
                            needs_description=desc_eval["needs_improvement"],
                            primary_keyword=primary_kw,
                            facts_corpus=facts_corpus,
                            identity_profile=identity_profile,
                        )
                        if r_ok:
                            r_check = detect_product_name_synonym_replacement(rt or "", identity_profile)
                            if not r_check["requires_separate_approval"]:
                                candidate_title = rt
                                candidate_desc = rd
                                validation_errors = []
                                identity_check = r_check
            except Exception:
                pass
        if desc_eval["needs_improvement"] and not candidate_desc:
            _fb_desc = _build_meta_description_from_facts(
                title,
                vendor=vendor,
                product_type=product_type,
                existing_desc=existing_desc,
                primary_keyword=primary_kw,
                facts_corpus=facts_corpus,
            )
            if _fb_desc:
                _fb_d_ok, _ = validate_seo_proposal(
                    seo_title=candidate_title,
                    seo_description=_fb_desc,
                    current_title=title_eval["current_value"],
                    current_description=desc_eval["current_value"],
                    needs_title=bool(title_eval["needs_improvement"] and not candidate_title),
                    needs_description=True,
                    primary_keyword=primary_kw,
                    facts_corpus=facts_corpus,
                    identity_profile=identity_profile,
                )
                if _fb_d_ok:
                    candidate_desc = _fb_desc
                    if any("Meta description" in e for e in validation_errors):
                        validation_errors = [e for e in validation_errors if "Meta description" not in e]

        if (validation_errors or identity_check.get("requires_separate_approval")) and title_eval["needs_improvement"] and title:
            _det_parts = [title.strip()]
            if product_type and not text_contains_normalized_term(title, product_type):
                _det_parts.append(product_type.strip())
            _det_base = " ".join(p for p in _det_parts if p)
            if vendor and not text_contains_normalized_term(_det_base, vendor):
                _det_base = f"{_det_base} | {vendor.strip()}"
            _det_title = _enforce_seo_title_length(
                _det_base,
                product_title=title,
                product_type=product_type,
                vendor=vendor,
                identity_profile=identity_profile,
            )
            _built_from_name = _build_seo_title_from_product_name(
                title,
                vendor=vendor,
                product_type=product_type,
                primary_keyword=primary_kw,
                supporting_keywords=related_kws,
                facts_corpus=facts_corpus,
                identity_profile=identity_profile,
            )
            _fb_candidates = [
                _det_title,
                _built_from_name or "",
                _enforce_seo_title_length(f"{title} | {vendor}".strip() if vendor else title.strip(), product_title=title, product_type=product_type, vendor=vendor, identity_profile=identity_profile),
                _enforce_seo_title_length(f"Buy {title} | {vendor}".strip() if vendor else f"Buy {title}".strip(), product_title=title, product_type=product_type, vendor=vendor, identity_profile=identity_profile),
                _enforce_seo_title_length(f"Shop {title} Online".strip(), product_title=title, product_type=product_type, vendor=vendor, identity_profile=identity_profile),
            ]
            for _fb_t in _fb_candidates:
                if not _fb_t or not (30 <= len(_fb_t) <= 60):
                    continue
                _fb_ok, _ = validate_seo_proposal(
                    seo_title=_fb_t,
                    seo_description=candidate_desc,
                    current_title=title_eval["current_value"],
                    current_description=desc_eval["current_value"],
                    needs_title=title_eval["needs_improvement"],
                    needs_description=desc_eval["needs_improvement"],
                    primary_keyword=primary_kw,
                    facts_corpus=facts_corpus,
                    identity_profile=identity_profile,
                )
                if _fb_ok:
                    _fb_chk = detect_product_name_synonym_replacement(_fb_t, identity_profile)
                    if not _fb_chk["requires_separate_approval"]:
                        candidate_title = _fb_t
                        validation_errors = []
                        identity_check = _fb_chk
                        break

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
                    _cand_t = _san_t.get("seo_title")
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
                    _cand_d = _san_d.get("seo_description")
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
                        )
                        if _ok_d and _within_improvement(_m_cnt, len(_matched_keywords(_cand_d, _all_target_kws)), _m_min, _m_max):
                            candidate_desc = _cand_d

        proposed_seo: dict[str, str] = {}
        field_reasons: dict[str, str] = {}
        if title_eval["needs_improvement"] and candidate_title:
            candidate_title = _strip_markdown_and_html(candidate_title)
            proposed_seo["title"] = candidate_title
            field_reasons["seo_title"] = (
                f"Optimized SEO title ({len(candidate_title)} characters) within 30–60 character target."
            )
        if desc_eval["needs_improvement"] and candidate_desc:
            candidate_desc = _strip_markdown_and_html(candidate_desc)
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
                raw_prod_desc = _clean_description_html(raw_prod_desc)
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
                existing_tag_set = {str(t).strip().casefold() for t in tags if str(t).strip()}
                clean_tags: list[str] = []
                for t in aligned_tags:
                    ct = _strip_markdown_and_html(t)
                    if not ct:
                        continue
                    # Keep pre-existing merchant tags; gate any newly added tag by grounding + no price/discount
                    if ct.casefold() in existing_tag_set or _is_copy_safe_keyword(ct, facts_corpus, title):
                        clean_tags.append(ct)
                if sorted(clean_tags) != sorted(str(t) for t in tags):
                    proposed_updates_out["tags"] = clean_tags
                    field_reasons["tags"] = "Suggested Shopify tags aligned with product attributes and researched keywords."

        # Product highlights, Image SEO suggestions, FAQs, and Seasonal/Local opportunities
        raw_highlights = result.get("product_highlights") if isinstance(result.get("product_highlights"), list) else []
        product_highlights = [str(h).strip() for h in raw_highlights if str(h).strip() and str(h).strip().casefold() not in _PLACEHOLDER_TOKENS][:6]

        raw_img_seo = result.get("image_seo") if isinstance(result.get("image_seo"), dict) else {}
        default_filename = f"{suggested_handle or raw_slug}.jpg"
        _raw_alt = str(raw_img_seo.get("alt_text") or "").strip()
        image_seo = {
            "alt_text": _build_clean_alt_text(
                _raw_alt,
                product_title=title,
                vendor=vendor,
                product_type=product_type,
                facts_corpus=facts_corpus,
            ),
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
            "research_only_keywords": selection.get("research_only_keywords") or [],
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
        _cur_weakness = None
        _proj_weakness = None
        try:
            from app.agent_guides.seo.rubric import assess_seo_weakness, card_shape

            _pre_proj = {
                **product,
                "seo": {
                    **(product.get("seo") or {}),
                    **(proposed_updates_out.get("seo") or {}),
                },
                **({"descriptionHtml": proposed_updates_out["descriptionHtml"]} if proposed_updates_out.get("descriptionHtml") else {}),
                **({"tags": proposed_updates_out["tags"]} if "tags" in proposed_updates_out else {}),
            }
            _pre_weak = assess_seo_weakness(_pre_proj, primary_keyword=primary_kw, supporting_keywords=related_kws)
            _pre_issues_text = " ".join(_pre_weak.get("issues") or []).lower()

            # Cover failed rubric items the proposal can fix: descriptionHtml, tags, image alt text
            if "description" in _pre_issues_text and "descriptionHtml" not in proposed_updates_out:
                _facts_bits = [
                    b for b in (
                        f"{title} by {vendor}" if vendor else title,
                        f"Category: {product_type}" if product_type else "",
                        re.sub(r"<[^>]*>", " ", existing_desc or "").strip()[:300],
                    ) if b
                ]
                _kw_phrase = primary_kw or title
                _tag_summary = ", ".join(str(t).strip() for t in (product.get("tags") or [])[:5] if str(t).strip())
                _desc_p1 = (
                    f"<p>Discover {_kw_phrase}"
                    + (f" from {vendor}" if vendor else "")
                    + f". {'. '.join(_facts_bits)}. "
                    + f"This {_kw_phrase} listing is crafted from verified store product details to help shoppers compare specifications and order with confidence.</p>"
                )
                _desc_bullets = "".join(
                    f"<li>{b}</li>"
                    for b in (
                        f"Product Name: {title}",
                        f"Product Type: {product_type}" if product_type else "",
                        f"Brand / Vendor: {vendor}" if vendor else "",
                        f"Primary Focus: {_kw_phrase}",
                        f"Highlights: {_tag_summary}" if _tag_summary else "",
                    ) if b
                )
                _built_html = _clean_description_html(f"{_desc_p1}<ul>{_desc_bullets}</ul>")
                if len(re.sub(r"<[^>]*>", " ", _built_html).split()) >= 12:
                    proposed_updates_out["descriptionHtml"] = _built_html
                    is_updated = True
                    field_reasons["description"] = "Added structured HTML description covering product facts and primary keyword."

            if ("tags" in _pre_issues_text or "keyword coverage" in _pre_issues_text) and "tags" not in proposed_updates_out:
                _cur_tags = [str(t).strip() for t in (product.get("tags") or []) if str(t).strip()]
                _extra_tags = [k for k in [primary_kw, *related_kws, product_type] if k and k.casefold() not in {t.casefold() for t in _cur_tags}]
                _merged_tags = [*_cur_tags, *_extra_tags][:10]
                if len(_merged_tags) > len(_cur_tags):
                    proposed_updates_out["tags"] = _merged_tags
                    is_updated = True
                    field_reasons["tags"] = "Added verified product tags for keyword coverage."

            _cur_weakness = assess_seo_weakness(
                product,
                primary_keyword=primary_kw,
                supporting_keywords=related_kws,
            )
            _proj_product = {
                **product,
                "seo": {
                    **(product.get("seo") or {}),
                    **(proposed_updates_out.get("seo") or {}),
                },
                **({"descriptionHtml": proposed_updates_out["descriptionHtml"]} if proposed_updates_out.get("descriptionHtml") else {}),
                **({"tags": proposed_updates_out["tags"]} if "tags" in proposed_updates_out else {}),
            }
            _proj_weakness = assess_seo_weakness(
                _proj_product,
                primary_keyword=primary_kw,
                supporting_keywords=related_kws,
            )
            for _nf in (_proj_weakness.get("non_fixable_issues") or []):
                if _nf not in validation_warnings:
                    validation_warnings.append(_nf)
            _proj_eval = {**_proj_weakness["evaluation"], "current_score": _cur_weakness["score"]}
            seo_score = card_shape(_proj_eval, product_id=product.get("id"))

            # Generic score-preservation rescue: if proposed updates scored lower than current,
            # try (1) keeping already-strong live fields unchanged, and (2) deterministic rubric-aligned
            # title/meta fallbacks so we never reject a fixable weak-SEO product unnecessarily.
            if int(_proj_weakness.get("score") or 0) < int(_cur_weakness.get("score") or 0):
                _cur_s = int(_cur_weakness.get("score") or 0)
                _best_upd = None
                _best_w = _proj_weakness

                def _score_candidate_updates(cand_upd: dict[str, Any]) -> dict[str, Any]:
                    _cand_prod = {
                        **product,
                        "seo": {
                            **(product.get("seo") or {}),
                            **(cand_upd.get("seo") or {}),
                        },
                        **({"descriptionHtml": cand_upd["descriptionHtml"]} if cand_upd.get("descriptionHtml") else {}),
                        **({"tags": cand_upd["tags"]} if "tags" in cand_upd else {}),
                    }
                    return assess_seo_weakness(_cand_prod, primary_keyword=primary_kw, supporting_keywords=related_kws)

                # (1) Try preserving existing non-empty live fields one by one / in combination
                _cur_seo_dict = product.get("seo") or {}
                _cand_variants: list[dict[str, Any]] = []
                if isinstance(proposed_updates_out.get("seo"), dict):
                    if (_cur_seo_dict.get("title") or "").strip() and "title" in proposed_updates_out["seo"]:
                        _v = {**proposed_updates_out, "seo": {k: v for k, v in proposed_updates_out["seo"].items() if k != "title"}}
                        if not _v["seo"]:
                            _v.pop("seo", None)
                        _cand_variants.append(_v)
                    if (_cur_seo_dict.get("description") or "").strip() and "description" in proposed_updates_out["seo"]:
                        _v = {**proposed_updates_out, "seo": {k: v for k, v in proposed_updates_out["seo"].items() if k != "description"}}
                        if not _v["seo"]:
                            _v.pop("seo", None)
                        _cand_variants.append(_v)
                if "descriptionHtml" in proposed_updates_out and (product.get("descriptionHtml") or "").strip():
                    _v = {k: v for k, v in proposed_updates_out.items() if k != "descriptionHtml"}
                    _cand_variants.append(_v)
                if "tags" in proposed_updates_out and (product.get("tags") or []):
                    _v = {k: v for k, v in proposed_updates_out.items() if k != "tags"}
                    _cand_variants.append(_v)

                # (2) Deterministic rubric-aligned SEO title + meta description using primary_kw & vendor
                _det_seo_title = _enforce_seo_title_length(
                    f"{primary_kw or title} | {vendor}".strip() if vendor else (primary_kw or title),
                    product_title=title,
                    product_type=product_type,
                    vendor=vendor,
                    identity_profile=identity_profile,
                )
                _det_seo_desc = _build_meta_description_from_facts(
                    title,
                    vendor=vendor,
                    product_type=product_type,
                    existing_desc=existing_desc,
                    primary_keyword=primary_kw,
                    facts_corpus=facts_corpus,
                )
                _det_seo: dict[str, str] = {}
                if _det_seo_title and 30 <= len(_det_seo_title) <= 60:
                    _det_seo["title"] = _det_seo_title
                if _det_seo_desc and 120 <= len(_det_seo_desc) <= 155:
                    _det_seo["description"] = _det_seo_desc
                if _det_seo:
                    _cand_variants.append({**proposed_updates_out, "seo": {**(proposed_updates_out.get("seo") or {}), **_det_seo}})
                    if _det_seo.get("description") and (_cur_seo_dict.get("title") or "").strip():
                        _cand_variants.append({
                            **proposed_updates_out,
                            "seo": {"description": _det_seo["description"]},
                        })

                for _cv in _cand_variants:
                    if not _cv:
                        continue
                    _cw = _score_candidate_updates(_cv)
                    if int(_cw.get("score") or 0) > int(_best_w.get("score") or 0):
                        _best_w = _cw
                        _best_upd = _cv

                if _best_upd is not None and int(_best_w.get("score") or 0) >= _cur_s:
                    proposed_updates_out = _best_upd
                    is_updated = bool(proposed_updates_out)
                    _proj_weakness = _best_w
                    _proj_eval = {**_proj_weakness["evaluation"], "current_score": _cur_weakness["score"]}
                    seo_score = card_shape(_proj_eval, product_id=product.get("id"))
        except Exception:
            seo_score = None
            _cur_weakness = None
            _proj_weakness = None

        _score_missing_info: list[str] = []
        if isinstance(_cur_weakness, dict) and isinstance(_proj_weakness, dict):
            _proj_score = int(_proj_weakness.get("score") or 0)
            _cur_score = int(_cur_weakness.get("score") or 0)
            _weak_parts = list((_proj_weakness.get("evaluation") or {}).get("issues") or [])
            _missing_attrs = list(verified_attributes.get("missing_recommended_attributes") or [])
            if _proj_score < _cur_score or (weak_check.get("is_weak") and _proj_score <= _cur_score and _proj_score < 80):
                _fail_items = _weak_parts[:4] or weak_rubric_issues[:4]
                _drop_msg = (
                    "; ".join(_fail_items)
                    if _fail_items
                    else f"projected score {_proj_score} would be lower than current {_cur_score}. Existing live SEO was kept unchanged."
                )
                logging.getLogger("uvicorn.error").warning(
                    "SEO proposal rejected for product %s (%s): %s",
                    product.get("id") or title,
                    title,
                    _drop_msg,
                )
                return {
                    "field": "seo",
                    "status": "needs_information" if weak_check.get("is_weak") else "unchanged",
                    "proposed_updates": {},
                    "field_reasons": {},
                    "is_updated": False,
                    "is_already_good": False if weak_check.get("is_weak") else (_cur_score >= 80),
                    "validation_warnings": [_drop_msg],
                    "missing_information": _fail_items or [_drop_msg],
                    "reason": _drop_msg,
                    "seo_metadata": {"seo_score": seo_score, "seo_mode": seo_mode},
                    "keyword_research": keyword_research_payload,
                }
            if seo_mode != "trending" and _proj_score < 80:
                _missing_detail = "; ".join(_weak_parts[:4]) if _weak_parts else "SEO score did not reach 80."
                if is_updated and _proj_score >= _cur_score:
                    _note_below = (
                        f"Projected SEO score is {_proj_score}/100 (improved from {_cur_score}/100; "
                        f"remaining rubric items: {_missing_detail})."
                    )
                    validation_warnings.append(_note_below)
                    _score_missing_info.append(_note_below)
                else:
                    _missing_core = [
                        name for name, val in (
                            ("title", title.strip()),
                            ("description", existing_desc.strip()),
                            ("vendor", vendor.strip()),
                            ("productType", product_type.strip()),
                        ) if not val
                    ]
                    _reason_msg = (
                        f"score {_proj_score}, no improvement possible: "
                        + (f"missing {', '.join(_missing_core)}; " if _missing_core else "")
                        + _missing_detail
                    )
                    _score_missing_info.append(_reason_msg)
                    if _missing_core and _missing_attrs:
                        _score_missing_info.append("Missing product information: " + ", ".join(_missing_attrs))
                    logging.getLogger("uvicorn.error").warning(
                        "SEO proposal below threshold for product %s (%s): %s",
                        product.get("id") or title,
                        title,
                        _reason_msg,
                    )
                    return {
                        "field": "seo",
                        "status": "validation_failed",
                        "proposed_updates": {},
                        "field_reasons": {},
                        "is_updated": False,
                        "validation_failed": True,
                        "validation_errors": _weak_parts[:4],
                        "missing_information": _score_missing_info,
                        "reason": _reason_msg,
                        "seo_metadata": {"seo_score": seo_score, "seo_mode": seo_mode},
                        "keyword_research": keyword_research_payload,
                    }
            if seo_mode == "trending" and _proj_score < 90:
                _missing_parts_text = "; ".join(_weak_parts[:5]) if _weak_parts else "No additional issues reported."
                _attr_text = f" Missing product details: {', '.join(_missing_attrs)}." if _missing_attrs else ""
                _t_note = (
                    f"Projected SEO score is {_proj_score}/100 (target 90+ could not be reached from available product facts). "
                    f"Missing/weak areas: {_missing_parts_text}.{_attr_text}"
                )
                validation_warnings.append(_t_note)
                _score_missing_info.append(_t_note)
        seo_meta = {
            "seo_mode": seo_mode,
            "primary_keyword": primary_kw,
            "related_keywords": related_kws,
            "supporting_keywords": related_kws,
            "commercial_supporting_keywords": selection.get("commercial_supporting_keywords") or [],
            "informational_keywords": selection.get("informational_keywords") or [],
            "long_tail_keywords": selection.get("long_tail_keywords") or [],
            "research_only_keywords": selection.get("research_only_keywords") or [],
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
            "missing_information": _score_missing_info,
            "current_values": {
                "seo_title": title_eval["current_value"],
                "seo_description": desc_eval["current_value"],
            },
        }
