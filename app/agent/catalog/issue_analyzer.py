"""Filter existing product-readiness results by issue type."""


def _issues(product: dict) -> list[dict]:
    issues = product.get("issues") or []
    return [
        issue for issue in issues
        if isinstance(issue, dict)
    ] if isinstance(issues, list) else []


def _field_value(product: dict, field_name: str):
    for field in product.get("fields") or []:
        if isinstance(field, dict) and field.get("field") == field_name:
            return field.get("value")
    return None


def matches_issue_filter(product: dict, issue_filter: str) -> bool:
    issues = _issues(product)
    issue_fields = {
        str(issue.get("field") or "").casefold()
        for issue in issues
    }

    if issue_filter == "ready":
        return product.get("is_ready") is True
    if issue_filter == "attention":
        return (
            product.get("is_ready") is False
            or product.get("issue_count", 0) > 0
            or bool(issues)
        )
    if issue_filter == "description":
        return "description" in issue_fields
    if issue_filter == "seo":
        return bool(issue_fields.intersection({"seo_title", "seo_description"}))
    if issue_filter == "images":
        value = _field_value(product, "images") or {}
        return (
            isinstance(value, dict)
            and value.get("image_count") == 0
            and "images" in issue_fields
        )
    if issue_filter == "image_alt_text":
        value = _field_value(product, "images") or {}
        return (
            isinstance(value, dict)
            and value.get("missing_alt_text", 0) > 0
        )
    if issue_filter == "tags":
        return "tags" in issue_fields
    if issue_filter == "weight":
        return "weight" in issue_fields

    return bool(
        issues
        or product.get("issue_count", 0) > 0
        or product.get("is_ready") is False
    )


def to_issue_product(product: dict, issue_filter: str = "all") -> dict:
    issues = _issues(product)
    field_filters = {
        "description": {"description"},
        "seo": {"seo_title", "seo_description"},
        "images": {"images"},
        "image_alt_text": {"images"},
        "tags": {"tags"},
        "weight": {"weight"},
    }
    allowed_fields = field_filters.get(issue_filter)
    if allowed_fields is not None:
        issues = [
            issue for issue in issues
            if issue.get("field") in allowed_fields
        ]
    actions = list(dict.fromkeys(
        str(issue.get("action")).strip()
        for issue in issues
        if issue.get("action")
    ))
    product_id = str(product.get("product_id") or "")
    numeric_product_id = (
        product_id.rsplit("/", 1)[-1]
        if product_id
        else None
    )
    return {
        **product,
        "product_id": product_id or None,
        "product_gid": product_id or None,
        "numeric_product_id": numeric_product_id,
        "product_title": product.get("title") or "Untitled product",
        "issue_count": len(issues),
        "issue_fields": list(dict.fromkeys(
            str(issue.get("field"))
            for issue in issues
            if issue.get("field")
        )),
        "issues": issues,
        "recommended_actions": actions,
        "recommended_action": "; ".join(actions),
    }
