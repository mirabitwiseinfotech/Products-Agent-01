"""
rubric.py - fixed 100-point SEO rubric (single scoring system for the whole project).
Lives next to the older score.py; nothing in score.py is modified or replaced.

Rubric (never changes, same for normal SEO and trending SEO)
    SEO title quality                              15
    Meta description quality                       20
    Product description quality                    20
    Primary and supporting keyword relevance       15
    Search intent and buyer relevance              10
    URL slug quality                                5
    Image SEO and alt text                          5
    Product accuracy, readability and usefulness   10
                                                  ---
                                                  100

Rules
- Deterministic: same input -> same output. No AI call, no network.
- Evaluates the FINAL state only: the values that will exist in Shopify if the
  merchant approves (proposed value if there is one, otherwise the current value).
- Nothing is earned for a field merely existing, for using trending mode, for a
  research provider, or for showing more keywords. Points come from the text.
- Missing field ("" ) earns 0. Genuinely unavailable field (None, e.g. product has
  no image, or the record has no handle) is EXCLUDED, the score is normalised over
  the applicable points, and the exclusion is listed in result["excluded"].
- Store-agnostic: no product-category knowledge lives here.
"""

from __future__ import annotations

import difflib
import re
from typing import Any, Iterable

MAX_SCORE = 100

CATEGORY_DEFS = (
    ("title", "SEO title quality", 13),
    ("meta", "Meta description quality", 17),
    ("description", "Product description quality", 17),
    ("keywords", "Primary and supporting keyword relevance", 25),
    ("intent", "Search intent and buyer relevance", 10),
    ("slug", "URL slug quality", 5),
    ("image", "Image SEO and alt text", 5),
    ("quality", "Product accuracy, readability and usefulness", 8),
)

_STOPWORDS = frozenset(
    "a an the and or of for to in on at by with from your you our is are be it this that "
    "these those as into over under up out new best more most".split()
)
CTA_WORDS = frozenset(
    "shop buy order get discover explore find browse choose pick upgrade grab try start "
    "save compare view see".split()
)
INTENT_WORDS = frozenset(
    "buy shop order price prices online sale purchase delivery store deal deals cheap "
    "affordable get".split()
)
UNSUPPORTED_CLAIMS = (
    "free shipping", "fast delivery", "same day delivery", "next day delivery",
    "money back guarantee", "money-back guarantee", "100% organic", "certified organic",
    "non-gmo", "non gmo", "discount", "% off", "guaranteed",
)
_PLACEHOLDERS = frozenset({"tbd", "n/a", "na", "none", "null", "placeholder", "todo", "lorem"})

_WORD_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_DANGLING_RE = re.compile(
    r"\b(?:for|with|and|or|to|of|in|on|by|from|the|a|an|its|their|your|our)\s*[.!?]?\s*$",
    re.IGNORECASE,
)


# ----------------------------------------------------------------- text helpers
def _stem(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokens(text: str) -> list[str]:
    """Lower-case, punctuation-free, lightly stemmed tokens (so 'Plants' == 'plant')."""
    return [_stem(t.lower()) for t in _WORD_RE.findall(text or "")]


def _content(text: str) -> list[str]:
    return [t for t in _tokens(text) if t not in _STOPWORDS]


def _norm(text: str) -> str:
    return " ".join(_tokens(text))


def _plain(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html or "")).strip()


def _token_matches(target_tok: str, candidate_tokens: Iterable[str]) -> bool:
    """Return True if target_tok matches any candidate token by stem or fuzzy >= 0.85 (5+ chars)."""
    cand_list = list(candidate_tokens)
    if target_tok in cand_list:
        return True
    if len(target_tok) >= 5:
        for c in cand_list:
            if len(c) >= 5 and difflib.SequenceMatcher(None, target_tok, c).ratio() >= 0.85:
                return True
    return False


def _has_phrase(text: str, phrase: str) -> bool:
    p = _norm(phrase)
    if not p:
        return False
    if f" {p} " in f" {_norm(text)} ":
        return True
    p_toks = _tokens(phrase)
    t_toks = _tokens(text)
    if not p_toks or len(t_toks) < len(p_toks):
        return False
    n = len(p_toks)
    for i in range(len(t_toks) - n + 1):
        if all(_token_matches(p_toks[j], (t_toks[i + j],)) for j in range(n)):
            return True
    return False


def _has_tokens(text: str, phrase: str) -> bool:
    need = set(_content(phrase))
    if not need:
        return False
    text_toks = set(_tokens(text))
    return all(_token_matches(t, text_toks) for t in need)


def derive_primary_keyword(product: dict[str, Any] | None) -> str:
    """Single canonical keyword source derived from product's own data with separators stripped."""
    prod = product or {}
    title = re.sub(r"\s+", " ", str(prod.get("title") or "").strip())
    if title:
        head = re.split(r"\s+[-|:–—]\s+", title)[0].strip()
        if head:
            return head
    ptype = re.sub(r"\s+", " ", str(prod.get("productType") or "").strip())
    if ptype:
        return ptype
    cat = prod.get("category")
    cat_name = ""
    if isinstance(cat, dict):
        cat_name = str(cat.get("fullName") or cat.get("name") or "").strip()
    elif isinstance(cat, str):
        cat_name = cat.strip()
    if cat_name and cat_name.casefold() != "uncategorized":
        leaf = cat_name.split(">")[-1].strip()
        if leaf:
            return leaf
    tags = prod.get("tags") or []
    if isinstance(tags, list):
        for t in tags:
            ts = re.sub(r"\s+", " ", str(t or "").strip())
            if ts:
                return ts
    return ""


def _overlap(text: str, reference: str) -> float:
    ref = set(_content(reference))
    return len(ref & set(_tokens(text))) / len(ref) if ref else 0.0


def _jaccard(a: str, b: str) -> float:
    sa, sb = set(_content(a)), set(_content(b))
    return len(sa & sb) / len(sa | sb) if sa | sb else 0.0


def _phrase_count(text: str, phrase: str) -> int:
    p = _norm(phrase)
    return len(re.findall(rf"(?<!\S){re.escape(p)}(?!\S)", _norm(text))) if p else 0


def _item(iid: str, label: str, earned: float, maximum: float, note: str, applicable: bool = True) -> dict:
    return {
        "id": iid,
        "label": label,
        "earned": round(max(0.0, min(float(maximum), float(earned))), 1) if applicable else 0.0,
        "max": maximum,
        "note": note,
        "applicable": applicable,
    }


# ----------------------------------------------------------------- categories
def _title_items(title: str, kw: str, name: str, brand: str) -> list[dict]:
    items: list[dict] = []
    n = len(title)
    if 30 <= n <= 60:
        e, note = 4, f"{n} chars"
    elif 20 <= n < 30 or 60 < n <= 65:
        e, note = 2, f"{n} chars (target 30-60)"
    else:
        e, note = 0, f"{n} chars (target 30-60)"
    items.append(_item("title_length", "Title length", e, 4, note))

    if kw and (_has_phrase(title, kw) or _has_tokens(title, kw)):
        norm_title = _norm(title)
        norm_kw = _norm(kw)
        if _has_phrase(title, kw):
            pos = norm_title.find(norm_kw)
            early = pos <= max(1, len(norm_title) // 2)
        else:
            title_toks = _tokens(title)
            need = set(_content(kw))
            matched_positions = [
                i for i, t in enumerate(title_toks)
                if any(_token_matches(n, (t,)) for n in need)
            ]
            early = bool(matched_positions) and (
                (sum(matched_positions) / len(matched_positions)) <= max(1, len(title_toks) // 2)
            )
        e, note = (4, "primary keyword in first half") if early else (3, "primary keyword present but late")
    else:
        e, note = 0, "primary keyword missing"
    items.append(_item("title_keyword", "Primary keyword in title", e, 4, note))

    words = _content(title)
    dupes = len(words) - len(set(words))
    known = set(_tokens(name)) | set(_tokens(brand))
    caps = sum(1 for w in re.findall(r"[A-Za-z]{4,}", title) if w.isupper() and _stem(w.lower()) not in known)
    seps = len(re.findall(r"\s[|\-–—]\s", title))
    e = 3 - (2 if dupes else 0) - (1 if caps else 0) - (1 if seps > 2 else 0)
    note = "clean" if e == 3 else f"{dupes} repeated word(s), {caps} all-caps, {seps} separators"
    items.append(_item("title_clean", "Title is clean", e, 3, note))

    ov = _overlap(title, name)
    if ov >= 0.5 or (brand and _has_phrase(title, brand)):
        e, note = 2, "names the product or brand"
    elif ov >= 0.25:
        e, note = 1, "partly names the product"
    else:
        e, note = 0, "does not name the product or brand"
    items.append(_item("title_identity", "Product / brand identity", e, 2, note))
    return items


def _meta_items(meta: str, title: str, kw: str) -> list[dict]:
    items: list[dict] = []
    n = len(meta)
    if 120 <= n <= 155:
        e, note = 5, f"{n} chars"
    elif 100 <= n < 120 or 155 < n <= 165:
        e, note = 2.5, f"{n} chars (target 120-155)"
    else:
        e, note = 0, f"{n} chars (target 120-155)" if n else "empty"
    items.append(_item("meta_length", "Meta length", e, 5, note))

    if kw and (_has_phrase(meta, kw) or _has_tokens(meta, kw)):
        e, note = 4, "primary keyword present"
    else:
        e, note = 0, "primary keyword missing"
    items.append(_item("meta_keyword", "Primary keyword in meta", e, 4, note))

    has_cta = bool(set(_WORD_RE.findall(meta.lower())) & CTA_WORDS)
    items.append(_item("meta_cta", "Call to action", 2 if has_cta else 0, 2, "action word present" if has_cta else "no action word"))

    complete = bool(meta) and meta[-1] in ".!?" and not _DANGLING_RE.search(meta)
    items.append(_item("meta_complete", "Complete sentence", 2 if complete else 0, 2, "ends cleanly" if complete else "no full stop or dangling end"))

    distinct = bool(meta) and _jaccard(meta, title) < 0.8 and _norm(meta)[:40] != _norm(title)[:40]
    items.append(_item("meta_distinct", "Adds info beyond the title", 2 if distinct else 0, 2, "adds new information" if distinct else "repeats the title or empty"))

    d = len(set(_content(meta)))
    e = 2 if 12 <= d <= 30 else 1 if (8 <= d < 12 or 30 < d <= 40) else 0
    items.append(_item("meta_density", "Information density", e, 2, f"{d} distinct meaningful words"))
    return items


def _description_items(html: str, kw: str) -> list[dict]:
    text = _plain(html)
    words = len(text.split())
    items: list[dict] = []
    if words == 0:
        for iid, label, mx in (
            ("desc_length", "Description length", 6),
            ("desc_keyword", "Keyword in description", 3),
            ("desc_structure", "Structure", 3),
            ("desc_readability", "Readability", 3),
            ("desc_clean", "No repetition / stuffing", 2),
        ):
            items.append(_item(iid, label, 0, mx, "description is empty"))
        return items

    e = 6 if words >= 80 else 4 if words >= 40 else 1.5 if words >= 15 else 0
    items.append(_item("desc_length", "Description length", e, 6, f"{words} words"))

    early_text = " ".join(text.split()[:100])
    if kw and (_has_phrase(early_text, kw) or _has_tokens(early_text, kw)):
        e, note = 3, "primary keyword in opening"
    elif kw and (_has_phrase(text, kw) or _has_tokens(text, kw)):
        e, note = 1.5, "primary keyword present, after opening"
    else:
        e, note = 0, "primary keyword missing"
    items.append(_item("desc_keyword", "Keyword in description", e, 3, note))

    blocks = len(re.findall(r"<(?:p|li|h[1-6])\b", html or "", re.IGNORECASE))
    e = 3 if blocks >= 2 else 1 if blocks == 1 else 0
    items.append(_item("desc_structure", "Structure (paragraphs / lists / headings)", e, 3, f"{blocks} block(s)"))

    sentences = [s.strip() for s in re.split(r"[.!?]+", text) if s.strip()]
    avg = words / len(sentences) if sentences else words
    e = 3 if len(sentences) >= 2 and avg <= 25 else 1 if avg <= 35 else 0
    items.append(_item("desc_readability", "Readability", e, 3, f"{len(sentences)} sentence(s), {avg:.0f} words avg"))

    uniq = len({_norm(s) for s in sentences}) / len(sentences) if sentences else 1
    stuffed = kw and _phrase_count(text, kw) > 3
    e = 2 if uniq >= 0.9 and not stuffed else 0
    items.append(_item("desc_clean", "No repetition / stuffing", e, 2, "clean" if e else "repeated sentences or keyword stuffing"))
    return items


def _keyword_items(
    title: str,
    meta: str,
    desc_text: str | None,
    kw: str,
    supporting: list[str],
    name: str,
    *,
    distinct_used: int = 0,
    has_keywords: bool = False,
) -> list[dict]:
    items: list[dict] = []
    ov = _overlap(kw, name) if name else None
    if ov is None:
        items.append(_item("kw_relevance", "Keyword describes the product", 0, 4, "no product name", applicable=False))
    else:
        e = 4 if ov >= 0.5 else 2 if ov >= 0.25 else 0
        items.append(_item("kw_relevance", "Keyword describes the product", e, 4, f"{int(ov * 100)}% of product words in keyword"))

    early_desc = " ".join(desc_text.split()[:100]) if desc_text is not None else None
    fields = [("title", title), ("meta", meta)] + ([("description", early_desc)] if early_desc is not None else [])
    hits = [n for n, v in fields if kw and (_has_phrase(v, kw) or _has_tokens(v, kw))]
    needed = min(2, len(fields))
    e = 4 if len(hits) >= needed else 2 if hits else 0
    items.append(_item("kw_placement", "Primary keyword placed across fields", e, 4, f"in: {', '.join(hits) or 'none'}"))

    combined = " ".join(v for _, v in fields)
    if supporting:
        covered = [s for s in supporting if _has_tokens(combined, s)]
        need = 3
        e = round(4.0 * min(1.0, len(covered) / need), 1)
        items.append(_item("kw_supporting", "Supporting keywords worked into the text", e, 4, f"{len(covered)} of {len(supporting)} used (needs {need} for full marks)"))
    else:
        items.append(_item("kw_supporting", "Supporting keywords worked into the text", 0, 4, "no supporting keywords supplied", applicable=False))

    all_kws_check = [k for k in ([kw] + list(supporting)) if k]
    stuffed = any(
        _phrase_count(title, k) > 1
        or _phrase_count(meta, k) > 2
        or (desc_text and _phrase_count(desc_text, k) > 3)
        for k in all_kws_check
    )
    items.append(_item("kw_stuffing", "No keyword stuffing", 0 if stuffed else 3, 3, "keyword repeated too often" if stuffed else "natural use"))

    target_cov = 5
    if not has_keywords:
        items.append(_item("kw_coverage", "Keyword coverage across fields", 0, 10, "no keywords supplied", applicable=False))
    else:
        cov_pts = round(10.0 * min(1.0, distinct_used / target_cov), 1)
        items.append(_item(
            "kw_coverage",
            "Keyword coverage across fields",
            cov_pts,
            10,
            f"{distinct_used}/{target_cov} distinct keywords covered across title, meta, description, tags",
        ))
    return items


def _intent_items(title: str, meta: str, kw: str, name: str, brand: str) -> list[dict]:
    items: list[dict] = []
    words = set(_WORD_RE.findall((title + " " + meta).lower()))
    has = bool(words & INTENT_WORDS)
    items.append(_item("intent_wording", "Commercial wording in title / meta", 4 if has else 0, 4, "buyer-intent word present" if has else "no buyer-intent word"))

    kw_commercial = bool(set(_WORD_RE.findall((kw or "").lower())) & INTENT_WORDS)
    items.append(_item("intent_keyword", "Primary keyword has buyer intent", 3 if kw_commercial else 0, 3, "commercial modifier in keyword" if kw_commercial else "informational / bare keyword"))

    skip = set(_content(name)) | set(_content(kw)) | set(_content(brand)) | INTENT_WORDS | CTA_WORDS
    extra = {t for t in _content(meta) if t not in skip}
    e = 3 if len(extra) >= 3 else 1 if extra else 0
    items.append(_item("intent_benefit", "Buyer benefit / use case in meta", e, 3, f"{len(extra)} benefit / use-case word(s)"))
    return items


def _slug_items(handle: str | None, kw: str, name: str) -> list[dict]:
    if handle is None:
        return [_item("slug", "URL slug", 0, 5, "product handle not available", applicable=False)]
    items = []
    ok = bool(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", handle))
    items.append(_item("slug_format", "Slug format", 2 if ok else 0, 2, "lowercase, hyphen-separated" if ok else "not a clean slug"))
    ok = 3 <= len(handle) <= 60
    items.append(_item("slug_length", "Slug length", 1 if ok else 0, 1, f"{len(handle)} chars"))
    ov = max(_overlap(handle.replace("-", " "), name), _overlap(handle.replace("-", " "), kw))
    e = 2 if ov >= 0.5 else 1 if ov >= 0.25 else 0
    items.append(_item("slug_relevance", "Slug names the product", e, 2, f"{int(ov * 100)}% match"))
    return items


def _image_items(alt: str | None, name: str, kw: str) -> list[dict]:
    if alt is None:
        return [_item("image", "Image alt text", 0, 5, "product has no image", applicable=False)]
    alt = alt.strip()
    items = [_item("alt_present", "Alt text present", 1 if alt else 0, 1, "present" if alt else "missing")]
    items.append(_item("alt_length", "Alt length", 1 if 10 <= len(alt) <= 125 else 0, 1, f"{len(alt)} chars"))
    ov = _overlap(alt, name)
    e = 2 if ov >= 0.5 else 1 if ov >= 0.25 else 0
    items.append(_item("alt_identity", "Alt names the product", e, 2, f"{int(ov * 100)}% match"))
    bad = (kw and _phrase_count(alt, kw) > 1) or bool(re.match(r"\s*(image|picture|photo)\s+of\b", alt, re.IGNORECASE))
    items.append(_item("alt_clean", "Alt is natural", 0 if (bad or not alt) else 1, 1, "stuffed or generic" if bad else "natural" if alt else "missing"))
    return items


def _quality_items(title: str, meta: str, desc_text: str | None, facts_corpus: str) -> list[dict]:
    combined = " ".join(x for x in (title, meta, desc_text or "") if x).casefold()
    corpus = (facts_corpus or "").casefold()
    bad_claims = [c for c in UNSUPPORTED_CLAIMS if c in combined and c not in corpus]
    items = [_item("q_claims", "No unsupported claims", 0 if bad_claims else 3, 3, f"unsupported: {', '.join(bad_claims)}" if bad_claims else "no unsupported claims")]

    problems = 0
    for text in (title, meta, desc_text or ""):
        if text and (text.strip().casefold() in _PLACEHOLDERS or text.count("!") > 1):
            problems += 1
    if meta and (_DANGLING_RE.search(meta) or any(w.isupper() and len(w) >= 5 for w in re.findall(r"[A-Za-z]+", meta))):
        problems += 1
    if not title or not meta:
        problems += 1
    items.append(_item("q_readability", "Readable and presentable", max(0, 3 - problems), 3, "no problems" if not problems else f"{problems} problem(s)"))

    useful = bool(meta) and bool(title) and _jaccard(meta, title) < 0.8
    if useful and desc_text:
        useful = _jaccard(desc_text, meta) < 0.8
    items.append(_item("q_useful", "Fields add different information", 2 if useful else 0, 2, "each field adds something" if useful else "fields repeat each other or are empty"))
    return items


# ----------------------------------------------------------------- public API
def evaluate_seo(
    *,
    title: str | None,
    meta: str | None,
    description_html: str | None,
    handle: str | None,
    image_alt: str | None,
    tags: Iterable[str] | None = None,
    name: str = "",
    brand: str = "",
    primary_keyword: str = "",
    supporting_keywords: Iterable[str] | None = None,
    facts_corpus: str = "",
) -> dict[str, Any]:
    """Evaluate one FINAL SEO state.

    "" means missing (earns 0). None means genuinely unavailable (excluded).
    title / meta / description are never None in practice; they are "" when missing.
    """
    title = (title or "").strip()
    meta = (meta or "").strip()
    desc_html = description_html
    desc_text = None if desc_html is None else _plain(desc_html)
    tags_list = [str(t).strip() for t in (tags or []) if str(t).strip()]
    tags_text = " ".join(tags_list)

    keyword = (primary_keyword or "").strip()
    keyword_source = "research" if keyword else "product name"
    if not keyword:
        keyword = derive_primary_keyword({"title": name})
    supporting = [s.strip() for s in (supporting_keywords or []) if s and s.strip() and _norm(s) != _norm(keyword)]

    all_kws: list[str] = []
    _seen_kw: set[str] = set()
    for _k in ([keyword, *supporting] if keyword else list(supporting)):
        if _k and _k.casefold() not in _seen_kw:
            all_kws.append(_k)
            _seen_kw.add(_k.casefold())

    _title_kw_hits = [k for k in all_kws if title and (_has_phrase(title, k) or _has_tokens(title, k))]
    _meta_kw_hits = [k for k in all_kws if meta and (_has_phrase(meta, k) or _has_tokens(meta, k))]
    _desc_kw_hits = [k for k in all_kws if desc_text and (_has_phrase(desc_text, k) or _has_tokens(desc_text, k))]
    _tags_kw_hits = [k for k in all_kws if tags_text and (_has_phrase(tags_text, k) or _has_tokens(tags_text, k))]
    _distinct_used = len({k.casefold() for k in (_title_kw_hits + _meta_kw_hits + _desc_kw_hits + _tags_kw_hits)})

    parts = {
        "title": _title_items(title, keyword, name, brand),
        "meta": _meta_items(meta, title, keyword),
        "description": _description_items(desc_html, keyword) if desc_html is not None else [
            _item("description", "Product description", 0, 17, "description not available", applicable=False)
        ],
        "keywords": _keyword_items(
            title, meta, desc_text, keyword, supporting, name,
            distinct_used=_distinct_used, has_keywords=bool(all_kws),
        ),
        "intent": _intent_items(title, meta, keyword, name, brand),
        "slug": _slug_items(handle, keyword, name),
        "image": _image_items(image_alt, name, keyword),
        "quality": _quality_items(title, meta, desc_text, facts_corpus),
    }

    # Nothing is earned for an empty / ungenerated field. "No problem found" checks
    # (clean, not stuffed, no unsupported claims, readable) only pay out on real text.
    _has_text = bool(title or meta or (desc_text or "").strip())
    _needs_text = {
        "title_clean": bool(title),
        "kw_relevance": _has_text,
        "kw_stuffing": _has_text,
        "kw_coverage": _has_text,
        "q_claims": _has_text,
        "q_readability": _has_text,
    }
    for _part_items in parts.values():
        for _it in _part_items:
            if _needs_text.get(_it["id"]) is False and _it.get("applicable", True) and _it["earned"]:
                _it["earned"] = 0.0
                _it["note"] = "field is empty - nothing to evaluate"

    categories, excluded = [], []
    earned_total = applicable_total = 0.0
    for cid, label, cat_max in CATEGORY_DEFS:
        items = parts[cid]
        earned = sum(i["earned"] for i in items if i["applicable"])
        applicable = sum(i["max"] for i in items if i["applicable"])
        for i in items:
            if not i["applicable"]:
                excluded.append({"category": label, "item": i["label"], "points": i["max"], "reason": i["note"]})
        earned_total += earned
        applicable_total += applicable
        categories.append({
            "id": cid, "label": label, "category_max": cat_max,
            "earned": round(earned, 1), "applicable_max": applicable, "items": items,
        })

    score = int(round(100 * earned_total / applicable_total)) if applicable_total else 0
    issues = []
    for cat in categories:
        for i in cat["items"]:
            if i["applicable"] and i["earned"] < i["max"]:
                issues.append(f'{cat["label"]}: {i["label"]} ({i["earned"]:g}/{i["max"]:g}) - {i["note"]}')

    grade = "excellent" if score >= 90 else "good" if score >= 80 else "fair" if score >= 65 else "weak"

    return {
        "score": score,
        "max": MAX_SCORE,
        "label": f"{score}/{MAX_SCORE}",
        "applicable_points": round(applicable_total, 1),
        "grade": grade,
        "categories": categories,
        "excluded": excluded,
        "issues": issues,
        "evaluated": {
            "seo_title": title,
            "seo_title_length": len(title),
            "meta_description": meta,
            "meta_description_length": len(meta),
            "description_words": None if desc_text is None else len(desc_text.split()),
            "handle": handle,
            "image_alt": image_alt,
            "primary_keyword": keyword,
            "primary_keyword_source": keyword_source,
            "supporting_keywords": supporting,
            "keyword_counts": {
                "seo_title": len(_title_kw_hits),
                "meta_description": len(_meta_kw_hits),
                "description": len(_desc_kw_hits),
                "tags": len(_tags_kw_hits),
                "distinct_used": _distinct_used,
                "matched_keywords": {
                    "seo_title": _title_kw_hits,
                    "meta_description": _meta_kw_hits,
                    "description": _desc_kw_hits,
                    "tags": _tags_kw_hits,
                },
            },
        },
    }


def build_final_state(product: dict[str, Any], proposed_updates: dict[str, Any] | None) -> dict[str, Any]:
    """Final Shopify state if the proposal is approved: proposed value, else current value."""
    product = product or {}
    updates = proposed_updates or {}
    seo_cur = product.get("seo") or {}
    seo_new = updates.get("seo") or {}

    title = seo_new.get("title") if seo_new.get("title") else (seo_cur.get("title") or "")
    meta = seo_new.get("description") if seo_new.get("description") else (seo_cur.get("description") or "")
    desc = updates.get("descriptionHtml") if updates.get("descriptionHtml") else product.get("descriptionHtml")
    if desc is None:
        desc = ""  # a missing description scores 0; it is never excluded from the 100 points

    handle = product.get("handle") or None

    featured = product.get("featuredImage") or {}
    nodes = ((product.get("images") or {}).get("nodes") or [])
    first = nodes[0] if nodes and isinstance(nodes[0], dict) else {}
    media_new = updates.get("media") or {}
    has_image = bool(featured.get("url") or first.get("url") or media_new.get("url") or media_new.get("originalSource"))
    if has_image:
        alt = media_new.get("altText") if media_new.get("altText") else (featured.get("altText") or first.get("altText") or "")
    else:
        alt = None

    tags = updates.get("tags") if "tags" in updates else (product.get("tags") or [])
    return {"title": title, "meta": meta, "description_html": desc, "handle": handle, "image_alt": alt, "tags": tags}


def evaluate_proposal_seo(
    product: dict[str, Any],
    proposed_updates: dict[str, Any] | None,
    *,
    primary_keyword: str = "",
    supporting_keywords: Iterable[str] | None = None,
    facts_corpus: str = "",
    name: str | None = None,
    brand: str | None = None,
) -> dict[str, Any]:
    """Score exactly what the merchant would get on approval (one call, one result)."""
    effective_kw = (primary_keyword or "").strip() or derive_primary_keyword(product)
    common = dict(
        name=name if name is not None else (product.get("title") or ""),
        brand=brand if brand is not None else (product.get("vendor") or ""),
        primary_keyword=effective_kw,
        supporting_keywords=list(supporting_keywords or []),
        facts_corpus=facts_corpus,
    )
    final = evaluate_seo(**build_final_state(product, proposed_updates), **common)
    current = evaluate_seo(**build_final_state(product, None), **common)
    final["current_score"] = current["score"]
    return final


def card_shape(result: dict[str, Any], *, product_id: str | None = None) -> dict[str, Any]:
    """Wrap one evaluation for storage in proposal["seo_metadata"]["seo_score"].

    Keeps the {"after": {...label, score, breakdown, issues}} layout the proposal card
    already reads, and adds the full category breakdown, excluded fields and the exact
    values that were scored.
    """
    flat = []
    for cat in result["categories"]:
        for it in cat["items"]:
            if it["applicable"]:
                flat.append({
                    "id": it["id"], "label": it["label"], "category": cat["label"],
                    "points": it["earned"], "max": it["max"], "note": it["note"],
                })
    after = {k: result[k] for k in (
        "score", "max", "label", "grade", "applicable_points",
        "categories", "excluded", "issues", "evaluated",
    )}
    after["breakdown"] = flat
    cur = result.get("current_score")
    return {
        "rubric": "fixed-100-v2",
        "product_id": product_id,
        "after": after,
        "before": {"score": cur, "max": MAX_SCORE, "label": f"{cur}/{MAX_SCORE}"} if cur is not None else None,
        "delta": (result["score"] - cur) if cur is not None else None,
    }


WEAK_SEO_SCORE_THRESHOLD = 80


def _extract_seo_inputs(
    product: dict[str, Any] | None,
    *,
    primary_keyword: str = "",
    supporting_keywords: Iterable[str] | None = None,
    facts_corpus: str = "",
) -> dict[str, Any]:
    """Normalize either a Shopify GraphQL product dict or a dashboard product dict."""
    product = product or {}
    seo = product.get("seo") if isinstance(product.get("seo"), dict) else {}
    seo_title = (seo.get("title") or product.get("seo_title") or "").strip()
    seo_meta = (seo.get("description") or product.get("seo_description") or "").strip()

    desc_html = product.get("descriptionHtml")
    if desc_html is None and "description" in product:
        desc_html = product.get("description")
    if desc_html is None:
        desc_html = ""

    handle = product.get("handle") or None

    featured = product.get("featuredImage") if isinstance(product.get("featuredImage"), dict) else {}
    nodes = ((product.get("images") or {}).get("nodes") or []) if isinstance(product.get("images"), dict) else []
    first = nodes[0] if nodes and isinstance(nodes[0], dict) else {}
    has_image_obj = bool(featured or first)
    if has_image_obj:
        has_image = bool(featured.get("url") or first.get("url"))
        alt = (featured.get("altText") or first.get("altText") or "") if has_image else None
    else:
        alt = None

    tags = product.get("tags") or []
    name = (product.get("title") or "").strip()
    brand = (product.get("vendor") or "").strip()

    if not facts_corpus:
        plain_desc = _plain(str(desc_html)) if desc_html else ""
        tag_str = " ".join(str(t) for t in tags if t)
        facts_corpus = " ".join(
            part for part in (name, brand, str(product.get("productType") or ""), tag_str, plain_desc) if part
        )

    effective_kw = (primary_keyword or "").strip() or derive_primary_keyword(product)
    return {
        "title": seo_title,
        "meta": seo_meta,
        "description_html": desc_html,
        "handle": handle,
        "image_alt": alt,
        "tags": tags,
        "name": name,
        "brand": brand,
        "primary_keyword": effective_kw,
        "supporting_keywords": list(supporting_keywords or []),
        "facts_corpus": facts_corpus,
    }


def assess_seo_weakness(
    product: dict[str, Any] | None,
    *,
    primary_keyword: str = "",
    supporting_keywords: Iterable[str] | None = None,
    facts_corpus: str = "",
    evaluation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Single shared Weak SEO rule: score < 80, or SEO title or meta description missing."""
    inputs = _extract_seo_inputs(
        product,
        primary_keyword=primary_keyword,
        supporting_keywords=supporting_keywords,
        facts_corpus=facts_corpus,
    )
    eval_res = evaluation if isinstance(evaluation, dict) and "score" in evaluation else evaluate_seo(**inputs)
    score = int(eval_res.get("score") or 0)
    missing_title = not bool(inputs["title"])
    missing_meta = not bool(inputs["meta"])

    non_fixable_issues: list[str] = []
    for cat in eval_res.get("categories") or []:
        if cat.get("id") == "slug":
            for it in cat.get("items") or []:
                if it.get("applicable") and it.get("earned", 0) < it.get("max", 0):
                    non_fixable_issues.append(f"{cat.get('label')}: {it.get('label')} (not fixable by Improve SEO)")

    score_below = score < WEAK_SEO_SCORE_THRESHOLD
    is_weak = missing_title or missing_meta or score_below

    reasons: list[str] = []
    if missing_title:
        reasons.append("SEO title is missing.")
    if missing_meta:
        reasons.append("Meta description is missing.")
    if score_below:
        reasons.append(f"SEO score is {score}/{MAX_SCORE} (below {WEAK_SEO_SCORE_THRESHOLD}).")

    return {
        "is_weak": is_weak,
        "score": score,
        "missing_title": missing_title,
        "missing_meta": missing_meta,
        "score_below_threshold": score_below,
        "non_fixable_issues": non_fixable_issues,
        "reasons": reasons,
        "reason": " ".join(reasons),
        "evaluation": eval_res,
    }


def is_weak_seo(
    product: dict[str, Any] | None,
    *,
    primary_keyword: str = "",
    supporting_keywords: Iterable[str] | None = None,
    facts_corpus: str = "",
    evaluation: dict[str, Any] | None = None,
) -> bool:
    """Return True when SEO score < 80 or SEO title or meta description is missing."""
    return bool(
        assess_seo_weakness(
            product,
            primary_keyword=primary_keyword,
            supporting_keywords=supporting_keywords,
            facts_corpus=facts_corpus,
            evaluation=evaluation,
        )["is_weak"]
    )

