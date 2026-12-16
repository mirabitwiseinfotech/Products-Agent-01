"""Verified SEO score: rescored from the product Shopify returned after the update.

Called only after read-back confirms the approved fields match. Never raises.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any


def compute_keyword_counts(
    product: dict[str, Any] | None,
    proposed_updates: dict[str, Any] | None,
    *,
    primary_keyword: str = "",
    supporting_keywords: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any] | None:
    """Compute per-field keyword match counts from final or Shopify read-back fields.

    Case-insensitive; counts each chosen keyword (primary + supporting) found in the field,
    including shorter keywords contained inside a longer matched keyword.
    """
    from app.agent_guides.seo.rubric import _has_phrase, _has_tokens

    raw_kws = [primary_keyword, *(supporting_keywords or [])]
    chosen_kws: list[str] = []
    seen_kws: set[str] = set()
    for kw in raw_kws:
        k = str(kw or "").strip()
        if k and k.casefold() not in seen_kws:
            chosen_kws.append(k)
            seen_kws.add(k.casefold())

    if not chosen_kws:
        return None

    prod = product or {}
    updates = proposed_updates or {}
    seo_cur = prod.get("seo") or {}
    seo_new = updates.get("seo") or {}

    title_val = seo_new.get("title") if seo_new.get("title") else (seo_cur.get("title") or "")
    meta_val = seo_new.get("description") if seo_new.get("description") else (seo_cur.get("description") or "")
    desc_raw = updates.get("descriptionHtml") if updates.get("descriptionHtml") else (prod.get("descriptionHtml") or "")
    desc_val = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", str(desc_raw))).strip()
    tags_list = updates.get("tags") if "tags" in updates else (prod.get("tags") or [])
    tags_val = " ".join(str(t) for t in (tags_list or []) if t)

    def _match(text: str) -> list[str]:
        if not text:
            return []
        return [k for k in chosen_kws if _has_phrase(text, k) or _has_tokens(text, k)]

    m_title = _match(str(title_val))
    m_meta = _match(str(meta_val))
    m_desc = _match(desc_val)
    m_tags = _match(tags_val)

    return {
        "seo_title": len(m_title),
        "meta_description": len(m_meta),
        "description": len(m_desc),
        "tags": len(m_tags),
        "matched_keywords": {
            "seo_title": m_title,
            "meta_description": m_meta,
            "description": m_desc,
            "tags": m_tags,
        },
    }


def compute_verified_score(product: dict[str, Any], proposal: dict[str, Any]) -> dict[str, Any] | None:
    try:
        updates = proposal.get("proposed_updates") or {}
        if not isinstance(updates.get("seo"), dict):
            return None
        meta = proposal.get("seo_metadata") if isinstance(proposal.get("seo_metadata"), dict) else {}
        kr = proposal.get("keyword_research") if isinstance(proposal.get("keyword_research"), dict) else {}
        from app.agent_guides.seo.rubric import assess_seo_weakness, derive_primary_keyword

        primary_kw = meta.get("primary_keyword") or kr.get("primary_keyword") or derive_primary_keyword(product)
        supporting_kws = meta.get("supporting_keywords") or kr.get("supporting_keywords") or []

        weakness = assess_seo_weakness(
            product,
            primary_keyword=primary_kw,
            supporting_keywords=supporting_kws,
        )
        result = weakness["evaluation"]
        keyword_counts = compute_keyword_counts(
            product,
            None,
            primary_keyword=primary_kw,
            supporting_keywords=supporting_kws,
        )
        return {
            "score": weakness["score"],
            "fixable_score": weakness.get("fixable_score", weakness["score"]),
            "is_weak": bool(weakness["is_weak"]),
            "issues": list(result.get("issues") or []),
            "non_fixable_issues": list(weakness.get("non_fixable_issues") or []),
            "max": result["max"],
            "label": result["label"],
            "source": "shopify_readback",
            "scored_at": datetime.now(timezone.utc).isoformat(),
            "keyword_counts": keyword_counts,
        }
    except Exception:
        return None


def compute_previous_score(proposal: dict[str, Any]) -> dict[str, Any] | None:
    """Return the pre-approval Shopify SEO score for display after verification."""
    try:
        meta = proposal.get("seo_metadata") if isinstance(proposal.get("seo_metadata"), dict) else {}
        seo_score = meta.get("seo_score") if isinstance(meta.get("seo_score"), dict) else {}
        before = seo_score.get("before")
        if isinstance(before, dict) and isinstance(before.get("score"), (int, float)):
            score_val = int(before["score"])
            max_val = int(before.get("max") or 100)
            return {
                "score": score_val,
                "max": max_val,
                "label": before.get("label") or f"{score_val}/{max_val}",
            }
        cur = proposal.get("current_values") if isinstance(proposal.get("current_values"), dict) else {}
        if not cur:
            return None
        kr = proposal.get("keyword_research") if isinstance(proposal.get("keyword_research"), dict) else {}
        from app.agent_guides.seo.rubric import evaluate_proposal_seo

        synthetic_product = {
            "title": cur.get("title") or proposal.get("product_title") or "",
            "descriptionHtml": cur.get("descriptionHtml") or "",
            "seo": {
                "title": cur.get("seo_title") or "",
                "description": cur.get("seo_description") or "",
            },
        }
        result = evaluate_proposal_seo(
            synthetic_product,
            None,
            primary_keyword=meta.get("primary_keyword") or kr.get("primary_keyword") or "",
            supporting_keywords=meta.get("supporting_keywords") or kr.get("supporting_keywords") or [],
        )
        return {
            "score": result["score"],
            "max": result["max"],
            "label": result["label"],
        }
    except Exception:
        return None