"""
Dynamic English product identity, qualifier grounding, and synonym/identity-change detection for SEO.

Zero product, category, or industry word lists: all qualifiers, classes, and identity
signals are derived at runtime from the Shopify product record.
"""

from __future__ import annotations

import re
from typing import Any

# Minimal language-level grammatical stopwords only.
_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
    "in", "is", "it", "its", "of", "on", "or", "our", "that", "the", "their", "this",
    "to", "was", "were", "will", "with", "you", "your",
})

# Single config constant of generic e-commerce transactional search modifiers so they
# are never misclassified as product-identity qualifiers or ungrounded attribute claims.
_GENERIC_TRANSACTIONAL_WORDS = frozenset({
    "best", "buy", "cheap", "cost", "deal", "deals", "delivery", "discount",
    "online", "order", "price", "sale", "shipping", "shop", "store",
})

# Generic marketing adjectives that do not count as ungrounded identity shifts.
_GENERIC_MARKETING_WORDS = frozenset({
    "premium", "classic", "stylish", "quality", "new",
})

_UNCERTAIN_COMPLETENESS_THRESHOLD = 0.40
_MAX_HARD_QUALIFIERS_IN_TITLE = 3
_MAX_METAFIELD_VALUE_LEN = 80
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9]+")


def _stem(token: str) -> str:
    """Lightweight English suffix stemmer used only for comparison (never for display)."""
    t = (token or "").casefold().strip()
    if len(t) <= 3:
        return t
    if len(t) > 4:
        if t.endswith("ies"):
            return t[:-3] + "y"
        if t.endswith("ie"):
            return t[:-2] + "y"
    if t.endswith("ing") and len(t) > 5:
        return t[:-3]
    if t.endswith("ed") and len(t) > 4:
        return t[:-2]
    if len(t) > 4 and t.endswith("es") and t.endswith(("sses", "xes", "zes", "ches", "shes")):
        return t[:-2]
    if t.endswith("s") and not t.endswith("ss") and len(t) > 3:
        return t[:-1]
    return t


def _has_english_words(text: str) -> bool:
    return bool(re.search(r"[A-Za-z]{2,}", text or ""))


def _english_tokens(text: str) -> list[str]:
    """English (Latin-script) surface tokenizer preserving original casing."""
    return [
        t
        for t in _LATIN_WORD_RE.findall(text or "")
        if len(t) >= 2 and t.casefold() not in _STOPWORDS
    ]


def _token_stems(text: str) -> set[str]:
    return {_stem(t) for t in _english_tokens(text)}


def build_product_identity_profile(
    product: dict[str, Any],
    *,
    collections: list[str] | None = None,
    forbidden_stems: set[str] | frozenset[str] | None = None,
) -> dict[str, Any]:
    """
    Build a product identity profile from independent Shopify signals:
    distinct category path segments, productType, tags, metafields (<= 80 chars),
    variants, and title. descriptionHtml is excluded.
    """
    title = str(product.get("title") or "").strip()
    if not _has_english_words(title):
        return {
            "supported_language": False,
            "head_noun_term": "",
            "head_noun_stem": "",
            "title_stems": set(),
            "class_tokens": set(),
            "class_stems": set(),
            "brand_stems": set(),
            "allowed_tokens": set(),
            "allowed_stems": set(),
            "required_qualifiers": [],
            "evidence_completeness": 0.0,
            "uncertain": True,
        }

    vendor = str(product.get("vendor") or "").strip()
    product_type = str(product.get("productType") or "").strip()
    category = str(((product.get("category") or {}).get("fullName") or "")).strip()
    if category.casefold() == "uncategorized":
        category = ""  # Shopify placeholder, not a real category
    tags = [str(t).strip() for t in (product.get("tags") or []) if str(t).strip()]

    title_surf = _english_tokens(title)
    cat_segments = [seg.strip() for seg in category.split(">") if seg.strip()]

    class_tokens: set[str] = set()
    head_noun_term = ""

    if product_type:
        pt_surf = _english_tokens(product_type)
        if pt_surf:
            head_noun_term = pt_surf[-1]
            class_tokens.add(pt_surf[-1].casefold())

    if cat_segments:
        leaf = cat_segments[-1]
        parts = re.split(r"\s*(?:,|&|\band\b)\s*", leaf, flags=re.IGNORECASE)
        for part in parts:
            part_tokens = [t for t in _LATIN_WORD_RE.findall(part) if t]
            if part_tokens:
                if not head_noun_term:
                    head_noun_term = part_tokens[-1]
                class_tokens.add(part_tokens[-1].casefold())

    if not product_type and not cat_segments and title_surf:
        head_noun_term = title_surf[-1]
        class_tokens.add(title_surf[-1].casefold())

    class_stems = {_stem(t) for t in class_tokens}
    brand_stems = _token_stems(vendor)
    excluded_stems = (
        class_stems
        | brand_stems
        | {_stem(w) for w in _GENERIC_TRANSACTIONAL_WORDS}
        | {_stem(w) for w in _GENERIC_MARKETING_WORDS}
    )

    signals: list[tuple[str, str]] = []
    if title:
        signals.append(("title", title))
    for idx, seg in enumerate(cat_segments):
        signals.append((f"category:{idx}", seg))
    if product_type:
        signals.append(("productType", product_type))
    if tags:
        signals.append(("tags", " ".join(tags)))

    raw_mf = product.get("metafields")
    mf_nodes = raw_mf.get("nodes", []) if isinstance(raw_mf, dict) else (raw_mf if isinstance(raw_mf, list) else [])
    mf_vals = [
        str(m.get("value")).strip()
        for m in mf_nodes
        if isinstance(m, dict) and 0 < len(str(m.get("value") or "").strip()) <= _MAX_METAFIELD_VALUE_LEN
    ]
    if mf_vals:
        signals.append(("metafields", " ".join(mf_vals)))

    variant_vals: list[str] = []
    for v in ((product.get("variants") or {}).get("nodes") or []):
        if isinstance(v, dict) and v.get("title"):
            vt = str(v.get("title")).strip()
            if vt.casefold() not in {"default", "default title"}:
                variant_vals.append(vt)
    if variant_vals:
        signals.append(("variants", " ".join(variant_vals)))

    qualifier_map: dict[str, dict[str, Any]] = {}
    allowed_tokens: set[str] = set(class_tokens) | {t.casefold() for t in _english_tokens(vendor)}
    allowed_stems: set[str] = set(class_stems | brand_stems)

    for sig_name, sig_text in signals:
        for surf in _english_tokens(sig_text):
            allowed_tokens.add(surf.casefold())
            st = _stem(surf)
            allowed_stems.add(st)
            if st in excluded_stems:
                continue
            entry = qualifier_map.setdefault(st, {"term": surf, "stem": st, "signals": []})
            if sig_name not in entry["signals"]:
                entry["signals"].append(sig_name)

    for col in collections or []:
        for surf in _english_tokens(str(col)):
            allowed_tokens.add(surf.casefold())
            allowed_stems.add(_stem(surf))

    title_stems = _token_stems(title)
    env_conflict_stems = {"indoor", "outdoor"} if {"indoor", "outdoor"} <= title_stems else set()
    blocked_stems = env_conflict_stems | {_stem(s) for s in (forbidden_stems or ())}
    leaf_signal = f"category:{len(cat_segments) - 1}" if cat_segments else ""
    required_qualifiers: list[dict[str, Any]] = []
    for entry in qualifier_map.values():
        sigs = entry["signals"]
        # Only qualifiers in the product's own title (and not forbidden by another rule) are required.
        is_hard = "title" in sigs and entry["stem"] not in blocked_stems
        required_qualifiers.append({**entry, "hard": is_hard})

    required_qualifiers.sort(
        key=lambda q: (
            not q["hard"],
            not (leaf_signal and leaf_signal in q["signals"]),
            -len(q["signals"]),
        )
    )

    completeness = 0.0
    if title_surf:
        completeness += 0.20 if len(title_surf) >= 2 else 0.10
    if cat_segments:
        completeness += 0.25
    if product_type:
        completeness += 0.20
    if tags:
        completeness += 0.15
    if mf_vals:
        completeness += 0.10
    if variant_vals:
        completeness += 0.10
    evidence_completeness = round(min(1.0, completeness), 2)

    return {
        "supported_language": True,
        "head_noun_term": head_noun_term,
        "head_noun_stem": _stem(head_noun_term) if head_noun_term else "",
        "title_stems": title_stems,
        "class_tokens": class_tokens,
        "class_stems": class_stems,
        "brand_stems": brand_stems,
        "allowed_tokens": allowed_tokens,
        "allowed_stems": allowed_stems,
        "required_qualifiers": required_qualifiers,
        "evidence_completeness": evidence_completeness,
        "uncertain": evidence_completeness < _UNCERTAIN_COMPLETENESS_THRESHOLD,
    }


def check_qualifiers_in_text(
    text: str,
    identity_profile: dict[str, Any],
    *,
    field_name: str = "seo_title",
    forbidden_stems: set[str] | frozenset[str] | None = None,
) -> dict[str, list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not text or not identity_profile.get("supported_language", True):
        return {"errors": errors, "warnings": warnings}

    blocked_stems = {_stem(s) for s in (forbidden_stems or ())}
    text_stems = _token_stems(text)
    hard_count = 0
    for q in identity_profile.get("required_qualifiers") or []:
        if q.get("hard") and q["stem"] not in blocked_stems:
            hard_count += 1
            if q["stem"] not in text_stems:
                if hard_count <= _MAX_HARD_QUALIFIERS_IN_TITLE:
                    errors.append(f"Required qualifier '{q['term']}' is missing from {field_name}.")
                else:
                    warnings.append(f"Additional qualifier '{q['term']}' is absent from {field_name}.")
        elif q["stem"] not in text_stems and q["stem"] not in blocked_stems:
            warnings.append(f"Optional qualifier '{q['term']}' is absent from {field_name}.")
    return {"errors": errors, "warnings": warnings}


def check_keyword_class_conflict(
    keyword: str,
    identity_profile: dict[str, Any],
) -> str | None:
    if not identity_profile.get("supported_language", True):
        return None
    hard_quals = [q for q in (identity_profile.get("required_qualifiers") or []) if q.get("hard")]
    if not hard_quals:
        return None
    kw_stems = _token_stems(keyword)
    if not (kw_stems & (identity_profile.get("class_stems") or set())):
        return None
    if any(q["stem"] in kw_stems for q in hard_quals):
        return None
    missing_terms = ", ".join(q["term"] for q in hard_quals[:_MAX_HARD_QUALIFIERS_IN_TITLE])
    return f"Names product class without required qualifier(s): {missing_terms}"


def detect_product_name_synonym_replacement(
    text: str,
    identity_profile: dict[str, Any],
) -> dict[str, Any]:
    if not text or not identity_profile.get("supported_language", True):
        return {"warnings": [], "requires_separate_approval": False}

    text_stems = _token_stems(text)
    warnings: list[str] = []
    class_stems = identity_profile.get("class_stems") or set()
    title_qual_stems = (
        (identity_profile.get("title_stems") or set())
        - class_stems
        - (identity_profile.get("brand_stems") or set())
    )
    dropped_title = sorted(st for st in title_qual_stems if st not in text_stems)

    ignored_stems = {_stem(w) for w in _GENERIC_TRANSACTIONAL_WORDS} | {_stem(w) for w in _GENERIC_MARKETING_WORDS}
    ungrounded_new = sorted(
        st for st in text_stems
        if st not in (identity_profile.get("allowed_stems") or set()) and st not in ignored_stems
    )

    requires_separate_approval = bool(dropped_title and ungrounded_new)
    if requires_separate_approval:
        warnings.append(
            f"SEO drops title token(s) ({', '.join(dropped_title)}) and introduces "
            f"ungrounded token(s) ({', '.join(ungrounded_new)}); requires separate approval."
        )
    return {"warnings": warnings, "requires_separate_approval": requires_separate_approval}


async def extract_identity_profile_with_ai(
    product: dict[str, Any],
    identity_profile: dict[str, Any],
) -> dict[str, Any]:
    if not identity_profile.get("supported_language", True) or not identity_profile.get("uncertain"):
        return identity_profile
    title = str(product.get("title") or "").strip()
    if not _english_tokens(title):
        return identity_profile
    try:
        from app.agent.gemini_client import generate_gemini_text
        from app.agent.recommender import parse_ai_json

        prompt = (
            "Identify the core product noun and any explicit modifiers present in this Shopify product title.\n"
            f"Title: {title}\n"
            "Return JSON only: {\"head_noun\": \"...\", \"modifiers\": [\"...\"]}"
        )
        raw = await generate_gemini_text(prompt)
        parsed = parse_ai_json(raw) or {}
    except Exception:
        return identity_profile

    if not isinstance(parsed, dict):
        return identity_profile
    allowed_stems = identity_profile.get("allowed_stems") or set()
    head = str(parsed.get("head_noun") or "").strip()
    head_toks = _english_tokens(head)
    if head_toks and _stem(head_toks[-1]) in allowed_stems:
        identity_profile["class_tokens"].add(head_toks[-1].casefold())
        identity_profile["class_stems"].add(_stem(head_toks[-1]))
    return identity_profile
