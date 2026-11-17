"""Shared validation helpers for ordered product workflow candidates."""


def get_candidates(task: dict) -> list:
    """Return saved product candidates with a usable Shopify product ID."""
    candidates = (task.get("result") or {}).get(
        "description_candidates",
        [],
    )
    if not isinstance(candidates, list):
        return []
    return [
        candidate
        for candidate in candidates
        if isinstance(candidate, dict) and candidate.get("product_id")
    ]
