"""Verified SEO score: rescored from the product Shopify returned after the update.

Called only after read-back confirms the approved fields match. Never raises.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def compute_verified_score(product: dict[str, Any], proposal: dict[str, Any]) -> dict[str, Any] | None:
    try:
        updates = proposal.get("proposed_updates") or {}
        if not isinstance(updates.get("seo"), dict):
            return None
        meta = proposal.get("seo_metadata") if isinstance(proposal.get("seo_metadata"), dict) else {}
        kr = proposal.get("keyword_research") if isinstance(proposal.get("keyword_research"), dict) else {}
        from app.agent_guides.seo.rubric import evaluate_proposal_seo

        # proposed_updates=None -> score the real Shopify state exactly as read back
        result = evaluate_proposal_seo(
            product,
            None,
            primary_keyword=meta.get("primary_keyword") or kr.get("primary_keyword") or "",
            supporting_keywords=meta.get("supporting_keywords") or kr.get("supporting_keywords") or [],
        )
        return {
            "score": result["score"],
            "max": result["max"],
            "label": result["label"],
            "source": "shopify_readback",
            "scored_at": datetime.now(timezone.utc).isoformat(),
        }
    except Exception:
        return None