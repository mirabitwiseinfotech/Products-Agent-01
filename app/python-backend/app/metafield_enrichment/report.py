"""Consolidated enrichment report (pure function, read-only).

Combines discovery output and AI value proposals into one structure for the
approval screen. It never calls Shopify or the AI and never writes anything.
Every proposed value carries requires_approval=True whatever its review level.
"""
from __future__ import annotations

from typing import Any

_LEVELS = ("mandatory", "recommended", "none_flagged")
_UNSUPPORTED = {"unsupported_type", "no_entry_source", "no_entries"}


def _pick(v: dict, keys: tuple[str, ...]) -> dict:
    return {k: v.get(k) for k in keys if k in v}


def build_report(discovery: dict[str, Any], proposals: dict[str, Any]) -> dict[str, Any]:
    base = ("ref", "name", "namespace", "key", "type", "description")
    existing: list[dict] = []
    proposed: dict[str, list[dict]] = {level: [] for level in _LEVELS}
    no_matching_entry: list[dict] = []
    not_applicable: list[dict] = []
    unsupported: list[dict] = []
    unresolved: list[dict] = []

    for v in proposals.get("values") or []:
        status = v.get("status")
        if status == "already_filled":
            existing.append({**_pick(v, base), "current_value": v.get("current_value")})
        elif status == "proposed":
            level = v.get("review_level")
            if level not in _LEVELS:
                level = "mandatory"  # unknown level: be strict
            proposed[level].append({
                **_pick(v, base),
                **_pick(v, ("values", "evidence", "confidence", "safety_sensitive", "reason", "entries_truncated")),
                "review_level": level,
                "requires_approval": True,
            })
        elif status == "no_matching_entry":
            no_matching_entry.append({
                **_pick(v, base),
                **_pick(v, ("reason", "available_entries", "suggested_missing_entry", "entries_truncated")),
            })
        elif status == "not_applicable":
            not_applicable.append({**_pick(v, base), **_pick(v, ("reason", "basis"))})
        elif status in _UNSUPPORTED:
            unsupported.append({**_pick(v, base), "status": status})
        else:
            unresolved.append({**_pick(v, base), "status": status or "unknown"})

    needs_confirmation = len(proposed["mandatory"]) + len(proposed["recommended"])
    return {
        "read_only": True,
        "product_id": discovery.get("product_id"),
        "product_title": discovery.get("product_title"),
        "category": (discovery.get("category") or {}).get("fullName"),
        "existing": existing,
        "other_existing_metafields": discovery.get("other_metafields") or [],
        "proposed": proposed,
        "no_matching_entry": no_matching_entry,
        "not_applicable": not_applicable,
        "unsupported": unsupported,
        "unresolved": unresolved,
        "summary": {
            "existing": len(existing),
            "proposed_total": sum(len(x) for x in proposed.values()),
            "proposed_mandatory": len(proposed["mandatory"]),
            "proposed_recommended": len(proposed["recommended"]),
            "proposed_none_flagged": len(proposed["none_flagged"]),
            "needs_confirmation": needs_confirmation,
            "no_matching_entry": len(no_matching_entry),
            "not_applicable": len(not_applicable),
            "unsupported": len(unsupported),
            "unresolved": len(unresolved),
        },
    }