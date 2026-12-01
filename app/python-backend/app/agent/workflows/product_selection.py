"""Helpers for preserving exact product selections across workflows."""

import re


def selected_candidates_from_suggestion_task(task: dict) -> list:
    """Return only the ordered product selection saved by a suggestions task."""
    result = (task or {}).get("result") or {}
    if result.get("task_type") != "catalog_suggestions":
        return []

    selected_products = result.get("selected_products")
    if not isinstance(selected_products, list):
        return []

    suggestions = result.get("product_suggestions")
    if not isinstance(suggestions, list):
        suggestions = []
    suggestions_by_id = {
        str(item.get("product_id")): item
        for item in suggestions
        if isinstance(item, dict) and item.get("product_id")
    }

    def selection_order(pair):
        index, item = pair
        order = item.get("selection_order") if isinstance(item, dict) else None
        return order if isinstance(order, int) else index

    candidates = []
    seen = set()
    for _, item in sorted(enumerate(selected_products), key=selection_order):
        if not isinstance(item, dict):
            continue
        product_id = item.get("product_id")
        if not product_id or str(product_id) in seen:
            continue
        seen.add(str(product_id))
        suggestion = suggestions_by_id.get(str(product_id), {})
        candidates.append({
            "product_id": str(product_id),
            "product_title": (
                item.get("product_title")
                or suggestion.get("product_title")
                or (suggestion.get("suggestions") or {}).get("product_title")
                or "Untitled product"
            ),
            "selection_order": item.get("selection_order"),
            "issue_count": item.get("issue_count", 0),
            "priority": "selected_from_previous_suggestions",
            "reason": (
                "Preserved from the exact product selection in the preceding "
                "catalog-suggestions task."
            ),
            "audit": (
                item.get("audit")
                or item.get("audit_row")
                or suggestion.get("audit")
                or {}
            ),
            "suggestions": (
                item.get("suggestions")
                or suggestion.get("suggestions")
                or {}
            ),
        })
    return candidates


def referenced_selected_candidate(
    message: str,
    candidates: list,
    current_candidate_index: int | None = None,
) -> tuple[bool, dict | None]:
    """Resolve a singular ordinal/product reference without changing selection."""
    value = re.sub(r"\s+", " ", (message or "").strip().casefold())
    if not candidates or re.search(
        r"\b(?:all|remaining|these|those|selected|affected|incomplete|every|each)\b.*\b(?:products?|items?)\b"
        r"|\b\d+\s+(?:[a-z]+\s+){0,2}(?:products?|items?)\b",
        value,
    ):
        return False, None

    requested_ids = re.findall(
        r"(?:\bgid://shopify/product/|"
        r"\b(?:shopify\s+)?product\s*id\s*[:#]?\s*)(\d{6,})\b",
        message or "",
        re.IGNORECASE,
    )
    if not requested_ids:
        standalone_id = re.search(r"(\d{6,})", message or "")
        if standalone_id:
            requested_ids = [standalone_id.group(1)]
    if requested_ids:
        requested_id = requested_ids[-1]
        id_matches = [
            item for item in candidates
            if str(item.get("product_id") or item.get("numeric_product_id") or item.get("product_gid") or "").rstrip("/").split("/")[-1]
            == requested_id
        ]
        if len(id_matches) == 1:
            matched = dict(id_matches[0])
            if not matched.get("product_id"):
                matched["product_id"] = matched.get("product_gid") or matched.get("numeric_product_id")
            return True, matched
        return True, None

    normalized_message = re.sub(r"[^a-z0-9]+", " ", value).strip()
    title_matches = []
    for candidate in candidates:
        title = re.sub(
            r"[^a-z0-9]+",
            " ",
            str(candidate.get("product_title") or "").casefold(),
        ).strip()
        if title and title in normalized_message:
            title_matches.append(candidate)
    if len(title_matches) == 1:
        return True, title_matches[0]
    if len(title_matches) > 1:
        return True, None

    if re.search(r"\b(?:first|1st)\b", value) or re.fullmatch(
        r"(?:please\s+)?(?:pick\s+|choose\s+|select\s+|use\s+)?(?:the\s+)?(?:option\s+|number\s+|product\s+|item\s+|#\s*)?(?:one|1)(?:\s+(?:please|product|item))?",
        value,
    ):
        return True, candidates[0]
    if re.search(r"\b(?:second|2nd)\b", value) or re.fullmatch(
        r"(?:please\s+)?(?:pick\s+|choose\s+|select\s+|use\s+)?(?:the\s+)?(?:option\s+|number\s+|product\s+|item\s+|#\s*)?(?:two|2)(?:\s+(?:please|product|item))?",
        value,
    ):
        return True, candidates[1] if len(candidates) > 1 else None
    if re.search(r"\b(?:third|3rd)\b", value) or re.fullmatch(
        r"(?:please\s+)?(?:pick\s+|choose\s+|select\s+|use\s+)?(?:the\s+)?(?:option\s+|number\s+|product\s+|item\s+|#\s*)?(?:three|3)(?:\s+(?:please|product|item))?",
        value,
    ):
        return True, candidates[2] if len(candidates) > 2 else None

    ordinal_patterns = (
        (0, r"\b(?:first|1st)\s+(?:selected\s+)?product\b"),
        (1, r"\b(?:second|2nd)\s+(?:selected\s+)?product\b"),
        (2, r"\b(?:third|3rd)\s+(?:selected\s+)?product\b"),
        (3, r"\b(?:fourth|4th)\s+(?:selected\s+)?product\b"),
        (4, r"\b(?:fifth|5th)\s+(?:selected\s+)?product\b"),
    )
    for index, pattern in ordinal_patterns:
        if re.search(pattern, value):
            return True, candidates[index] if index < len(candidates) else None

    if re.search(r"\blast\s+(?:selected\s+)?product\b", value):
        return True, candidates[-1]

    if re.search(r"\bnext\s+product\b", value):
        current = current_candidate_index if isinstance(current_candidate_index, int) else -1
        next_index = current + 1
        return True, candidates[next_index] if 0 <= next_index < len(candidates) else None

    if re.search(
        r"\b(this|that|same|it|selected)\s+product\b|"
        r"\b(?:improve|fix|check|inspect|suggest|explain|review)\s+it\b|"
        r"\bwhat\s+is\s+wrong\s+with\s+it\b",
        value,
    ):
        if current_candidate_index is None and len(candidates) > 1:
            return True, None
        index = current_candidate_index if isinstance(current_candidate_index, int) else 0
        return True, candidates[index] if 0 <= index < len(candidates) else None

    return False, None


def is_selected_products_proposal_request(message: str) -> bool:
    value = re.sub(r"\s+", " ", (message or "").strip().lower())
    if re.search(r"\b(review|show|explain|summari[sz]e)\b.*\bproposals?\b", value):
        return False

    asks_for_proposal = bool(re.search(
        r"\b(proposals?|proposal|prepare|create|generate)\b", value
    ))
    refers_to_selection = bool(re.search(
        r"\b(selected|these|those|suggested|above|same)\b.*\b(products?|items?)\b|"
        r"\b(products?|items?)\b.*\b(selected|suggested|above)\b|"
        r"\bthe\s+(?:five|[1-9]\d*)\s+(?:selected\s+)?products?\b",
        value,
    ))
    names_explicit_product = bool(
        re.search(r"\bproduct\s*id\s*[:#]?\s*\d{6,}\b", value)
    )
    targets_named_product = bool(
        re.search(
            r"\b(?:for|about|on)\s+(?!(?:the\s+)?"
            r"(?:selected|suggested|these|those|all|first|second|third|it)\b)"
            r"([a-z0-9][a-z0-9 -]{2,})",
            value,
        )
    )
    refers_to_one_saved_product = bool(re.search(
        r"\b(?:this|that|first|second|third|next)\s+product\b|\bfor\s+it\b",
        value,
    ))
    if targets_named_product or refers_to_one_saved_product:
        return False
    if not refers_to_selection and re.search(
        r"\b(all|missing|without|affected|incomplete|low|weak|poor)\b",
        value,
    ):
        return False
    return asks_for_proposal and (
        refers_to_selection or not names_explicit_product
    )


_FILTER_COMPATIBILITY = {
    "missing_description": {"missing_description"},
    "weak_description": {"weak_description"},
    "description": {"description", "missing_description", "weak_description"},
    "missing_title": {"missing_title"},
    "weak_title": {"weak_title"},
    "title": {"title", "missing_title", "weak_title"},
    "images": {"images"},
    "image_alt_text": {"image_alt_text"},
    "seo": {"seo"},
    "tags": {"tags"},
    "weight": {"weight"},
    "ready": {"ready"},
    "attention": {"attention"},
}


def resolve_relevant_filter_candidates(
    message: str,
    tasks: list[dict] | None,
    *,
    improvement_type: str | None = None,
) -> tuple[dict | None, list[dict]]:
    """Return exact candidates from the latest relevant catalog issue-filter task.

    Returns (None, []) when no relevant, fresh, and complete filter result exists
    so the caller falls back to a dynamic live catalog scan instead of guessing
    or reusing unrelated single-product context.
    """
    if not tasks or not isinstance(tasks, list):
        return None, []

    from app.agent.catalog.issue_report import issue_filter_from_message
    from app.agent.intent_router import normalize_message

    norm_msg = normalize_message(message)
    requested_filter = issue_filter_from_message(message)
    is_broad_all_issues = (improvement_type == "combined") or bool(
        re.search(
            r"\b(?:all\s+issues|all\s+incomplete|all\s+fields|everything)\b",
            norm_msg,
        )
    )

    for task in tasks:
        if not isinstance(task, dict):
            continue
        result = task.get("result") or {}
        plan = task.get("plan") or {}
        if not isinstance(result, dict):
            result = {}
        if not isinstance(plan, dict):
            plan = {}

        # A newer Shopify mutation invalidates older filter snapshots.
        bulk_applied = ((result.get("bulk_approval_result") or {}).get("applied_count") or 0) > 0
        if result.get("shopify_updated") is True or bulk_applied:
            return None, []

        task_type = result.get("task_type") or plan.get("task_type")
        if task_type in {"catalog_audit", "audit_catalog"}:
            return None, []

        if task_type not in {"catalog_issue_filter", "catalog_issue_list"}:
            continue

        task_status = str(task.get("status") or "").strip().lower()
        if task_status in {"failed", "partial", "auditing", "superseded", "stopped", "declined"}:
            return None, []
        if (
            result.get("scan_complete") is False
            or result.get("pagination_complete") is False
            or result.get("stale") is True
        ):
            return None, []

        task_filter = str(
            result.get("issue_filter") or result.get("filterField") or "all"
        ).strip().lower()

        if is_broad_all_issues:
            if task_filter not in {"all", "attention"}:
                return None, []
        elif requested_filter in _FILTER_COMPATIBILITY:
            if task_filter not in _FILTER_COMPATIBILITY[requested_filter]:
                return None, []
        else:
            refers_to_filtered_group = bool(
                re.search(
                    r"\b(?:all\s+(?:of\s+)?(?:the\s+)?\d+\s+products?|"
                    r"(?:these|those|the)\s+\d+\s+products?|"
                    r"(?:matching|affected)\s+products?)\b",
                    norm_msg,
                )
            )
            if not refers_to_filtered_group or task_filter == "ready":
                return None, []

        raw_candidates = result.get("candidates")
        if not isinstance(raw_candidates, list) or not raw_candidates:
            raw_candidates = result.get("audit_results")
        if not isinstance(raw_candidates, list) or not raw_candidates:
            return None, []

        valid_candidates: list[dict] = []
        seen_ids: set[str] = set()
        for item in raw_candidates:
            if not isinstance(item, dict):
                continue
            raw_pid = (
                item.get("product_id")
                or item.get("product_gid")
                or item.get("id")
                or item.get("numeric_product_id")
            )
            if not raw_pid:
                return None, []
            pid_str = str(raw_pid).strip()
            norm_pid = pid_str.rstrip("/").split("/")[-1]
            if norm_pid in seen_ids:
                continue
            seen_ids.add(norm_pid)
            candidate_entry = {
                "product_id": pid_str,
                "product_title": (
                    item.get("product_title")
                    or item.get("title")
                    or item.get("name")
                    or "Untitled product"
                ),
            }
            if isinstance(item.get("product"), dict):
                candidate_entry["product"] = item["product"]
            valid_candidates.append(candidate_entry)

        if not valid_candidates:
            return None, []

        matching_count = result.get("matching_count")
        if isinstance(matching_count, int) and len(valid_candidates) != matching_count:
            return None, []

        count_match = re.search(
            r"\b(?:all\s+(?:of\s+)?(?:the\s+)?|the\s+)(\d{1,3})\s+(?:[a-z]+\s+){0,2}(?:products?|items?)\b",
            norm_msg,
        )
        if count_match:
            try:
                expected_count = int(count_match.group(1))
            except (TypeError, ValueError):
                expected_count = None
            if expected_count is not None and expected_count != len(valid_candidates):
                return None, []

        return task, valid_candidates

    return None, []
