"""Product readiness scoring. Pure functions, no I/O, works for any store type."""
from __future__ import annotations

import re
from typing import Any

WEIGHTS = {
    "description": 25,
    "images": 15,
    "seo_title": 15,
    "seo_description": 15,
    "tags": 15,
    "title": 15,
}

PLACEHOLDER_TITLE = re.compile(r"\b(untitled|copy of|test product|sample product|lorem)\b", re.I)


try:  # use the agent's own thresholds so the dashboard and the agent agree
    from app.agent_guides.rules import ProductGuidanceRule as _R
    MIN_DESC_WORDS = _R.MIN_DESCRIPTION_WORDS
    TITLE_MIN, TITLE_MAX = _R.MIN_TITLE_LENGTH, _R.MAX_TITLE_LENGTH
    SEO_T_MIN, SEO_T_MAX = _R.MIN_SEO_TITLE_LENGTH, _R.MAX_SEO_TITLE_LENGTH
    SEO_D_MIN, SEO_D_MAX = _R.MIN_SEO_DESCRIPTION_LENGTH, _R.MAX_SEO_DESCRIPTION_LENGTH
except Exception:
    MIN_DESC_WORDS, TITLE_MIN, TITLE_MAX = 35, 5, 100
    SEO_T_MIN, SEO_T_MAX, SEO_D_MIN, SEO_D_MAX = 20, 70, 70, 160


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _band(length: int, low: int, high: int, weight: int) -> int:
    """Full points inside [low, high], partial points for anything non-empty."""
    if length == 0:
        return 0
    if low <= length <= high:
        return weight
    return round(weight * 0.5)


def _missing_category(p: dict[str, Any]) -> bool:
    if "category" not in p:
        return False
    try:  # same rule as the chat agent
        from app.metafield_enrichment.category import is_uncategorized
        return bool(is_uncategorized(p.get("category")))
    except ImportError:
        category = p.get("category") or {}
        return (category.get("name") or "Uncategorized") == "Uncategorized"


def score_product(p: dict[str, Any]) -> dict[str, Any]:
    title = _clean(p.get("title"))
    desc = _clean(p.get("description"))
    seo_title = _clean(p.get("seo_title"))
    seo_desc = _clean(p.get("seo_description"))
    tags = [t for t in (p.get("tags") or []) if _clean(t)]
    media = int(p.get("media_count") or 0)

    parts = {
        "description": 0 if not desc else (WEIGHTS["description"] if len(desc.split()) >= MIN_DESC_WORDS else round(WEIGHTS["description"] * 0.6)),
        "images": 0 if media == 0 else (WEIGHTS["images"] if media >= 3 else round(WEIGHTS["images"] * 0.6)),
        "seo_title": _band(len(seo_title), SEO_T_MIN, SEO_T_MAX, WEIGHTS["seo_title"]),
        "seo_description": _band(len(seo_desc), SEO_D_MIN, SEO_D_MAX, WEIGHTS["seo_description"]),
        "tags": 0 if not tags else (WEIGHTS["tags"] if len(tags) >= 3 else round(WEIGHTS["tags"] * 0.5)),
        "title": 0,
    }

    title_ok = TITLE_MIN <= len(title) <= TITLE_MAX and not PLACEHOLDER_TITLE.search(title) and not (len(title) > 5 and title.isupper())
    parts["title"] = WEIGHTS["title"] if title_ok else (round(WEIGHTS["title"] * 0.5) if title else 0)

    seo_ok = SEO_T_MIN <= len(seo_title) <= SEO_T_MAX and SEO_D_MIN <= len(seo_desc) <= SEO_D_MAX
    issues = {
        "missing_description": len(desc.split()) < MIN_DESC_WORDS,
        "missing_images": media == 0,
        "weak_seo": not seo_ok,
        "missing_tags": not tags,
        "poor_title": not title_ok,
        "missing_alt_text": int(p.get("missing_alt_images") or 0) > 0,
        "missing_category": _missing_category(p),
    }
    return {"score": sum(parts.values()), "parts": parts, "issues": issues}


AREA_LABELS = [
    ("missing_description", "Missing Descriptions"),
    ("missing_images", "Missing Images"),
    ("weak_seo", "Weak SEO"),
    ("missing_tags", "Missing Tags"),
    ("poor_title", "Poor Titles"),
    ("missing_alt_text", "Missing Alt Text"),
    ("missing_category", "Missing Categories"),
]


def score_all(products: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for p in products:
        s = score_product(p)
        out.append({**p, **s})
    return out


def improvement_areas(scored: list[dict[str, Any]]) -> list[dict[str, Any]]:
    total = len(scored)
    rows = []
    for key, label in AREA_LABELS:
        count = sum(1 for p in scored if p["issues"][key])
        rows.append({"key": key, "label": label, "count": count, "pct": round(100 * count / total) if total else 0})
    return sorted(rows, key=lambda r: r["pct"], reverse=True)
