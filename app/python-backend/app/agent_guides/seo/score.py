"""
Deterministic SEO scorer (0-100) for product and collection SEO.

Design rules
- Pure function: same input -> same score. No AI call, no network, no randomness.
- Store-agnostic: nothing here knows about plants, shoes, jewellery, etc.
  Everything category-specific arrives as INPUT (name, brand, researched keywords).
- The score never trusts the AI's opinion of its own text. It only measures
  what can be counted: length, keyword placement, coverage, stuffing, wording.

Usage
    from .score import score_seo, score_seo_pair

    result = score_seo(
        seo_title="Buy Gardening Tool Online | Khurpa Steel Handle GreenRoot",
        meta_description="Shop the Khurpa Steel Handle ...",
        name="Khurpa Steel Handle with Grip No. MMI 89",
        brand="GreenRoot",
        primary_keyword="gardening tool online",
        supporting_keywords=["khurpa tool price", "steel handle price"],
        kind="product",            # or "collection"
    )
    result["label"]  # "85/100"
"""

from __future__ import annotations

import re
from typing import Iterable

MAX_SCORE = 100

TITLE_MIN, TITLE_MAX = 30, 60
META_MIN, META_MAX = 120, 155

# Words ignored when comparing names / counting information density.
# Language-level filler only: nothing about any product category.
_STOPWORDS = frozenset(
    "a an the and or of for to in on at by with from your you our is are be it "
    "this that these those as into over under up out new best more most".split()
)

# Action verbs that signal a click-worthy snippet. Extend freely; it is wording,
# not a product category list.
CTA_WORDS = frozenset(
    "shop buy order get discover explore find browse choose pick upgrade "
    "grab try start save compare view see".split()
)

_WORD_RE = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)?", re.IGNORECASE)


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _WORD_RE.findall(text or "")]


def _norm(text: str) -> str:
    return " ".join(_tokens(text))


def _content_tokens(text: str) -> list[str]:
    return [t for t in _tokens(text) if t not in _STOPWORDS]


def _has_phrase(text: str, phrase: str) -> bool:
    p = _norm(phrase)
    return bool(p) and f" {p} " in f" {_norm(text)} "


def _has_all_tokens(text: str, phrase: str) -> bool:
    need = set(_content_tokens(phrase))
    return bool(need) and need.issubset(set(_tokens(text)))


def _criterion(cid: str, label: str, earned: float, maximum: int, note: str) -> dict:
    return {
        "id": cid,
        "label": label,
        "points": round(max(0.0, min(float(maximum), earned)), 1),
        "max": maximum,
        "note": note,
    }


def _grade(score: int) -> str:
    if score >= 90:
        return "excellent"
    if score >= 80:
        return "good"
    if score >= 65:
        return "fair"
    return "weak"


def score_seo(
    seo_title: str,
    meta_description: str,
    name: str = "",
    brand: str = "",
    primary_keyword: str = "",
    supporting_keywords: Iterable[str] | None = None,
    kind: str = "product",
) -> dict:
    """Score an SEO title + meta description pair out of 100.

    name                 product title or collection title (what the page is about)
    brand                store/vendor brand; if empty, the brand check is skipped
                         (full credit) because it cannot be judged
    primary_keyword      main researched keyword; if empty, falls back to `name`
    supporting_keywords  researched commercial / long-tail keywords; used for the
                         "market keyword coverage" criterion (12 pts)
    """
    title = (seo_title or "").strip()
    meta = (meta_description or "").strip()
    supporting = [k for k in (supporting_keywords or []) if k and k.strip()]
    noun = "collection" if kind == "collection" else "product"

    items: list[dict] = []
    issues: list[str] = []

    # ---------------- SEO TITLE (45) ----------------
    tl = len(title)
    if TITLE_MIN <= tl <= TITLE_MAX:
        pts, note = 15, f"{tl} chars (target {TITLE_MIN}-{TITLE_MAX})"
    elif 20 <= tl < TITLE_MIN or TITLE_MAX < tl <= 65:
        pts, note = 8, f"{tl} chars, slightly outside {TITLE_MIN}-{TITLE_MAX}"
        issues.append(f"SEO title is {tl} chars; aim for {TITLE_MIN}-{TITLE_MAX}")
    else:
        pts, note = 2, f"{tl} chars, far outside {TITLE_MIN}-{TITLE_MAX}"
        issues.append(f"SEO title is {tl} chars; aim for {TITLE_MIN}-{TITLE_MAX}")
    items.append(_criterion("title_length", "Title length", pts, 15, note))

    keyword = primary_keyword.strip() or re.split(r"\s+[-|:–—]\s+", name.strip())[0]
    if keyword and _has_phrase(title, keyword):
        pos = _norm(title).find(_norm(keyword))
        early = pos <= max(1, len(_norm(title)) // 2)
        pts = 15 if early else 11
        note = "primary keyword in title" + ("" if early else " (late; move it earlier)")
        if not early:
            issues.append("Move the primary keyword to the first half of the title")
    elif keyword and _has_all_tokens(title, keyword):
        pts, note = 9, "all keyword words present but not as one phrase"
        issues.append(f'Use the exact phrase "{keyword}" in the title')
    else:
        pts, note = 0, "primary keyword missing from title"
        issues.append(f'Add the primary keyword "{keyword}" to the title' if keyword else "No primary keyword available")
    items.append(_criterion("title_keyword", "Primary keyword in title", pts, 15, note))

    name_tokens = set(_content_tokens(name))
    if name_tokens:
        overlap = len(name_tokens & set(_tokens(title))) / len(name_tokens)
        pts = round(8 * min(1.0, overlap / 0.5), 1)  # 50% overlap = full marks
        note = f"{int(overlap * 100)}% of the {noun} name words appear"
        if overlap < 0.3:
            issues.append(f"Title barely mentions the {noun} name")
    else:
        pts, note = 8, f"no {noun} name given, skipped"
    items.append(_criterion("title_name", f"Mentions the {noun}", pts, 8, note))

    if brand.strip():
        if _has_phrase(title, brand) or _has_phrase(meta, brand):
            pts, note = 4, "brand present"
        else:
            pts, note = 0, "brand missing"
            issues.append(f"Include the brand name ({brand.strip()})")
    else:
        pts, note = 4, "no brand given, skipped"
    items.append(_criterion("brand", "Brand", pts, 4, note))

    title_words = _content_tokens(title)
    dupes = len(title_words) - len(set(title_words))
    known = set(_tokens(name)) | set(_tokens(brand))
    caps = sum(
        1
        for w in re.findall(r"[A-Za-z]{4,}", title)
        if w.isupper() and w.lower() not in known
    )
    if dupes == 0 and caps == 0:
        pts, note = 3, "no repeated words or shouting"
    else:
        pts, note = 0, f"{dupes} repeated word(s), {caps} all-caps word(s)"
        issues.append("Remove repeated words / ALL-CAPS from the title")
    items.append(_criterion("title_clean", "Title is clean", pts, 3, note))

    # ---------------- META DESCRIPTION (43) ----------------
    ml = len(meta)
    if META_MIN <= ml <= META_MAX:
        pts, note = 15, f"{ml} chars (target {META_MIN}-{META_MAX})"
    elif 100 <= ml < META_MIN or META_MAX < ml <= 165:
        pts, note = 8, f"{ml} chars, slightly outside {META_MIN}-{META_MAX}"
        issues.append(f"Meta description is {ml} chars; aim for {META_MIN}-{META_MAX}")
    else:
        pts, note = 2, f"{ml} chars, far outside {META_MIN}-{META_MAX}"
        issues.append(f"Meta description is {ml} chars; aim for {META_MIN}-{META_MAX}")
    items.append(_criterion("meta_length", "Meta length", pts, 15, note))

    if keyword and _has_phrase(meta, keyword):
        pts, note = 10, "primary keyword in meta description"
    elif keyword and _has_all_tokens(meta, keyword):
        pts, note = 6, "keyword words present but not as one phrase"
        issues.append(f'Use the exact phrase "{keyword}" in the meta description')
    else:
        pts, note = 0, "primary keyword missing from meta description"
        issues.append(f'Add "{keyword}" to the meta description' if keyword else "No primary keyword available")
    items.append(_criterion("meta_keyword", "Primary keyword in meta", pts, 10, note))

    meta_tokens = _tokens(meta)
    first_words = set(meta_tokens[:4])
    if first_words & CTA_WORDS or (set(meta_tokens) & CTA_WORDS):
        pts, note = 6, "has an action word"
    else:
        pts, note = 0, "no action word"
        issues.append("Add an action word (Shop, Buy, Discover, Explore...)")
    items.append(_criterion("meta_cta", "Call to action", pts, 6, note))

    meta_content = _content_tokens(meta)
    distinct = len(set(meta_content))
    if 12 <= distinct <= 30:
        pts, note = 6, f"{distinct} distinct meaningful words"
    elif distinct >= 8:
        pts, note = 3, f"{distinct} distinct meaningful words (a little thin or crowded)"
        issues.append("Add or tighten detail in the meta description")
    else:
        pts, note = 0, f"only {distinct} distinct meaningful words"
        issues.append("Meta description lacks specific detail")
    items.append(_criterion("meta_detail", "Information density", pts, 6, note))

    if meta and _norm(meta) != _norm(title) and _norm(meta)[:40] != _norm(title)[:40]:
        pts, note = 3, "meta differs from title"
    else:
        pts, note = 0, "meta repeats the title"
        issues.append("Meta description should add information, not repeat the title")
    items.append(_criterion("meta_unique", "Meta adds new info", pts, 3, note))

    stuffing = keyword and (_norm(title + " " + meta).count(_norm(keyword)) > 3) if keyword else False
    ends_ok = meta[-1:] in ".!?" if meta else False
    exclaim = meta.count("!") > 1
    if ends_ok and not stuffing and not exclaim:
        pts, note = 3, "ends cleanly, no stuffing"
    else:
        pts, note = 0, "no closing punctuation, keyword stuffing, or too many !"
        if not ends_ok:
            issues.append("End the meta description with a full stop")
        if stuffing:
            issues.append("Primary keyword is repeated too often")
        if exclaim:
            issues.append("Use at most one exclamation mark")
    items.append(_criterion("meta_clean", "Meta is clean", pts, 3, note))

    # ---------------- MARKET KEYWORD COVERAGE (12) ----------------
    combined = f"{title} {meta}"
    covered = [k for k in supporting if _has_all_tokens(combined, k)]
    if not supporting:
        pts, note = 0, "no researched keywords were used"
        issues.append("Generate with trending keywords to earn market keyword points")
    elif len(covered) >= 3:
        pts, note = 12, f"{len(covered)} researched keywords covered"
    elif len(covered) == 2:
        pts, note = 9, "2 researched keywords covered"
    elif len(covered) == 1:
        pts, note = 6, "1 researched keyword covered"
    else:
        pts, note = 0, "researched keywords given but none used"
        issues.append("Work researched supporting keywords into the title or meta")
    items.append(_criterion("market_keywords", "Researched keyword coverage", pts, 12, note))

    total = int(round(sum(i["points"] for i in items)))
    total = max(0, min(MAX_SCORE, total))
    return {
        "score": total,
        "max": MAX_SCORE,
        "label": f"{total}/{MAX_SCORE}",
        "grade": _grade(total),
        "title_length": tl,
        "meta_length": ml,
        "breakdown": items,
        "issues": issues,
    }


def score_seo_pair(
    before: dict,
    after: dict,
    **common,
) -> dict:
    """Score current vs proposed values with identical rules.

    before / after: {"seo_title": str, "meta_description": str}
    common: name, brand, primary_keyword, supporting_keywords, kind
    """
    b = score_seo(before.get("seo_title", ""), before.get("meta_description", ""), **common)
    a = score_seo(after.get("seo_title", ""), after.get("meta_description", ""), **common)
    return {"before": b, "after": a, "delta": a["score"] - b["score"]}


if __name__ == "__main__":
    demo = score_seo(
        seo_title="Buy Gardening Tool Online | Khurpa Steel Handle GreenRoot",
        meta_description=(
            "Shop the Khurpa Steel Handle with Grip No. MMI 89 by GreenRoot online. "
            "Essential gardening tool designed for planting, weeding, and soil preparation."
        ),
        name="Khurpa Steel Handle with Grip No. MMI 89 - Gardening Tool",
        brand="GreenRoot",
        primary_keyword="gardening tool online",
        supporting_keywords=["khurpa tool price", "steel handle price", "gardening tool price"],
    )
    print(demo["label"], demo["grade"])
    for row in demo["breakdown"]:
        print(f'  {row["points"]:>5}/{row["max"]:<3} {row["label"]}: {row["note"]}')
    for issue in demo["issues"]:
        print("  - " + issue)


# ---------------- COMPLETE SEO SCORE (all generated fields) ----------------
def score_complete_seo(
    seo_title: str,
    meta_description: str,
    *,
    name: str = "",
    brand: str = "",
    primary_keyword: str = "",
    supporting_keywords: Iterable[str] | None = None,
    description: str = "",
    slug: str = "",
    has_images: bool = True,
    alt_text: str = "",
    highlights: Iterable[str] | None = None,
    faqs: Iterable[dict] | None = None,
    facts: str = "",
) -> dict:
    """One final score. Same rules for every mode. Rule-based: it cannot judge truth."""
    core = score_seo(seo_title, meta_description, name=name, brand=brand,
                     primary_keyword=primary_keyword, supporting_keywords=supporting_keywords)
    rows: list[dict] = []
    issues = list(core["issues"])
    name_words = set(_content_tokens(name))

    def add(cid, label, weight, checks):
        passed = [ok for ok, _ in checks]
        rows.append(_criterion(cid, label, weight * sum(passed) / len(passed), weight,
                               f"{sum(passed)} of {len(passed)} checks passed"))
        issues.extend(f"{label}: {fix}" for ok, fix in checks if not ok)

    def about_product(text):
        return bool(name_words & set(_tokens(text))) if name_words else bool(text)

    def not_stuffed(text):
        total = len(_tokens(text))
        key = _norm(primary_keyword)
        if not total:
            return False
        return not key or _norm(text).count(key) <= max(2, total // 60)

    rows.append(_criterion("title_meta", "Title, meta and keywords", core["score"] * 0.55, 55,
                           f"{core['score']}/100 on title and meta rules"))

    plain = " ".join(re.sub(r"<[^>]*>", " ", description or "").split())
    sentences = [s.strip().lower() for s in re.split(r"[.!?]+", plain) if s.strip()]
    add("description", "Product description", 18, [
        (len(plain.split()) >= 50, "write at least 50 words on the product page"),
        (len(sentences) >= 3 and len(sentences) == len(set(sentences)), "use 3 or more different sentences"),
        (about_product(plain), "mention the product by name"),
        (_has_all_tokens(plain, primary_keyword or name), "use the main keyword words"),
        (not_stuffed(plain), "add it, or reduce repeated keywords"),
    ])
    if len(plain.split()) < 20:  # too thin to earn any description points
        rows[-1]["points"] = 0.0
    add("slug", "URL slug", 4, [
        (about_product((slug or "").replace("-", " ")), "include the product name"),
        (0 < len(slug or "") <= 60, "keep it under 60 characters"),
    ])
    if has_images:
        add("alt_text", "Image alt text", 7, [
            (about_product(alt_text), "name the product"),
            (5 <= len((alt_text or "").split()) <= 20, "describe the image in 5-20 words"),
            (not_stuffed(alt_text), "add it without repeating keywords"),
        ])
    points = [str(h).strip() for h in (highlights or []) if str(h).strip()]
    add("highlights", "Product highlights", 6, [
        (len(points) >= 3, "give at least 3"),
        (bool(points) and len({_norm(h) for h in points}) == len(points), "make each one different"),
        (bool(points) and all(4 <= len(h.split()) <= 25 for h in points), "keep each 4-25 words"),
    ])
    pairs = [f for f in (faqs or []) if f.get("question") and f.get("answer")]
    add("faqs", "Customer FAQs", 6, [
        (len(pairs) >= 2, "give at least 2"),
        (bool(pairs) and len({_norm(f["question"]) for f in pairs}) == len(pairs), "do not repeat questions"),
        (bool(pairs) and all(len(str(f["answer"]).split()) >= 6 for f in pairs), "give fuller answers"),
    ])
    generated = " ".join([seo_title or "", meta_description or "", alt_text or "", " ".join(points),
                          " ".join(str(f["answer"]) for f in pairs)])
    unknown = sorted(set(re.findall(r"\d+(?:\.\d+)?", generated)) - set(re.findall(r"\d+(?:\.\d+)?", facts or "")))
    add("numbers", "Numbers match product data", 4, [
        (not unknown, "check these numbers against the product: " + ", ".join(unknown)),
    ])

    total = int(round(100 * sum(r["points"] for r in rows) / sum(r["max"] for r in rows)))
    return {"score": total, "max": MAX_SCORE, "label": f"{total}/{MAX_SCORE}",
            "grade": _grade(total), "breakdown": rows, "issues": issues}