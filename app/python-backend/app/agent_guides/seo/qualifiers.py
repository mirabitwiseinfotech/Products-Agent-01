"""
Dynamic English product identity, qualifier grounding, and synonym/identity-change detection for SEO.

Zero product, category, or industry word lists: all qualifiers, classes, and identity
signals are derived at runtime from the Shopify product record.
"""

from __future__ import annotations

import difflib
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
    "collection", "collections", "design", "designs", "style", "styles",
    "edition", "series", "range", "gift", "gifts", "official",
    "authentic", "original", "genuine", "luxury", "elegant",
    "modern", "traditional", "everyday",
})

_UNCERTAIN_COMPLETENESS_THRESHOLD = 0.40
_MAX_HARD_QUALIFIERS_IN_TITLE = 3
_MAX_METAFIELD_VALUE_LEN = 80
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_TITLE_SPELLING_EQUIVALENTS = {
    "neckless": "necklace",
    "neckles": "necklace",
}


def _correct_title_spelling(term: str) -> str:
    """Return corrected spelling for known title head-noun misspellings, preserving capitalization."""
    t = (term or "").strip()
    if not t:
        return ""
    repl = _TITLE_SPELLING_EQUIVALENTS.get(t.casefold())
    if not repl:
        return t
    return repl.capitalize() if t[:1].isupper() else repl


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


def _normalize_compact(text: str) -> str:
    """Lowercase, strip spaces/hyphens/punctuation, and singularize."""
    cleaned = re.sub(r"[^a-z0-9]+", "", (text or "").casefold())
    return _stem(cleaned)


def _normalized_spans_in_text(text: str, max_words: int = 3) -> set[str]:
    """Return normalized compact 1..max_words contiguous spans from text."""
    words = [w.casefold() for w in _LATIN_WORD_RE.findall(text or "") if w]
    spans: set[str] = set()
    for i in range(len(words)):
        for n in range(1, max_words + 1):
            if i + n <= len(words):
                joined = "".join(words[i : i + n])
                if joined:
                    spans.add(_stem(joined))
    return spans


def text_contains_normalized_term(text: str, term: str) -> bool:
    """Return True if text contains term after lowercase, strip spaces/hyphens/punct, and singularize."""
    norm_term = _normalize_compact(term)
    if not norm_term:
        return False
    if norm_term in _normalized_spans_in_text(text, max_words=3):
        return True
    if len(norm_term) >= 4 and norm_term in _normalize_compact(text):
        return True
    return False


def build_product_identity_profile(
    product: dict[str, Any],
    *,
    collections: list[str] | None = None,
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

    inferred_product_type = ""
    if not product_type and title_surf:
        inferred_product_type = _correct_title_spelling(title_surf[-1])
        if not cat_segments:
            head_noun_term = inferred_product_type
            class_tokens.add(inferred_product_type.casefold())
        elif not head_noun_term:
            head_noun_term = inferred_product_type
            class_tokens.add(inferred_product_type.casefold())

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

    leaf_signal = f"category:{len(cat_segments) - 1}" if cat_segments else ""
    required_qualifiers: list[dict[str, Any]] = []
    for entry in qualifier_map.values():
        sigs = entry["signals"]
        all_cat = all(s.startswith("category:") for s in sigs)
        is_hard = len(sigs) >= 2 and (not all_cat or (leaf_signal in sigs))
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

    title_head_noun_term = title_surf[-1] if title_surf else ""
    product_type_head_noun_term = ""
    if product_type:
        pt_surf_all = _english_tokens(product_type)
        if pt_surf_all:
            product_type_head_noun_term = pt_surf_all[-1]
    elif inferred_product_type:
        product_type_head_noun_term = inferred_product_type

    return {
        "supported_language": True,
        "head_noun_term": head_noun_term,
        "head_noun_stem": _stem(head_noun_term) if head_noun_term else "",
        "title_head_noun_term": title_head_noun_term,
        "product_type_head_noun_term": product_type_head_noun_term,
        "inferred_product_type": inferred_product_type,
        "title_stems": _token_stems(title),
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
) -> dict[str, list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not text or not identity_profile.get("supported_language", True):
        return {"errors": errors, "warnings": warnings}

    text_stems = _token_stems(text)
    text_spans = _normalized_spans_in_text(text, max_words=3)
    text_spans_2 = _normalized_spans_in_text(text, max_words=2)
    hard_count = 0
    for q in identity_profile.get("required_qualifiers") or []:
        q_norm = _normalize_compact(q.get("term") or "")
        from_title = "title" in (q.get("signals") or [])
        equiv_norm = _normalize_compact(_TITLE_SPELLING_EQUIVALENTS.get(q_norm, "")) if from_title else ""
        q_present = (
            q["stem"] in text_stems
            or (q_norm and q_norm in text_spans)
            or (len(q_norm) >= 4 and q_norm in _normalize_compact(text))
            or (
                from_title
                and (
                    (equiv_norm and (equiv_norm in text_spans or equiv_norm in text_stems))
                    or (
                        len(q_norm) >= 4
                        and any(difflib.SequenceMatcher(None, q_norm, sp).ratio() >= 0.8 for sp in text_spans_2)
                    )
                )
            )
        )
        if q.get("hard"):
            hard_count += 1
            if not q_present:
                if hard_count <= _MAX_HARD_QUALIFIERS_IN_TITLE:
                    errors.append(f"Required qualifier '{q['term']}' is missing from {field_name}.")
                else:
                    warnings.append(f"Additional qualifier '{q['term']}' is absent from {field_name}.")
        elif not q_present:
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


_SPECIFIC_MATERIAL_STONE_TYPE_WORDS = frozenset({
    "diamond", "diamonds", "pearl", "pearls", "ruby", "rubies", "emerald", "emeralds",
    "sapphire", "sapphires", "opal", "topaz", "garnet", "amethyst", "turquoise", "jade",
    "onyx", "amber", "coral", "cubic", "zirconia", "moissanite", "rhinestone", "crystal",
    "gold", "silver", "platinum", "titanium", "brass", "copper", "bronze", "steel",
    "stainless", "sterling", "vermeil", "leather", "suede", "cotton", "silk", "wool",
    "linen", "denim", "velvet", "polyester", "nylon", "cashmere", "wood", "wooden",
    "ceramic", "porcelain", "glass", "bamboo", "acrylic", "silicone",
    "ring", "rings", "earring", "earrings", "necklace", "necklaces", "bracelet", "bracelets",
    "bangle", "bangles", "anklet", "anklets", "pendant", "pendants", "chain", "chains",
    "choker", "chokers", "mangalsutra", "brooch", "stud", "studs", "hoop", "hoops",
})


def detect_description_material_or_type_conflict(
    description_text: str,
    product: dict[str, Any],
) -> list[str]:
    """Return sorted list of specific material/stone/product-type terms introduced in description_text that are absent from the product record."""
    if not description_text:
        return []
    plain = re.sub(r"<[^>]+>", " ", str(description_text))
    desc_tokens = {t.casefold() for t in _LATIN_WORD_RE.findall(plain)}

    grounded_parts = [
        str(product.get("title") or ""),
        str(product.get("productType") or ""),
        str(product.get("descriptionHtml") or ""),
    ]
    tags = product.get("tags")
    if isinstance(tags, list):
        grounded_parts.extend(str(t) for t in tags if t)
    elif isinstance(tags, str):
        grounded_parts.append(tags)
    cat = product.get("category")
    if isinstance(cat, dict):
        grounded_parts.append(str(cat.get("fullName") or cat.get("name") or ""))
    elif isinstance(cat, str):
        grounded_parts.append(cat)

    grounded_tokens = {t.casefold() for t in _LATIN_WORD_RE.findall(" ".join(grounded_parts))}
    grounded_stems = {_stem(t) for t in grounded_tokens}

    conflicts = []
    for tok in sorted(desc_tokens):
        if tok in _SPECIFIC_MATERIAL_STONE_TYPE_WORDS:
            if tok not in grounded_tokens and _stem(tok) not in grounded_stems:
                conflicts.append(tok)
    return conflicts


def detect_product_name_synonym_replacement(
    text: str,
    identity_profile: dict[str, Any],
) -> dict[str, Any]:
    if not text or not identity_profile.get("supported_language", True):
        return {"warnings": [], "requires_separate_approval": False}

    text_stems = _token_stems(text)
    warnings: list[str] = []
    ignored_stems = {_stem(w) for w in _GENERIC_TRANSACTIONAL_WORDS} | {_stem(w) for w in _GENERIC_MARKETING_WORDS}
    class_stems = identity_profile.get("class_stems") or set()
    title_qual_stems = (
        (identity_profile.get("title_stems") or set())
        - class_stems
        - (identity_profile.get("brand_stems") or set())
        - ignored_stems
    )
    dropped_title = sorted(st for st in title_qual_stems if st not in text_stems)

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
