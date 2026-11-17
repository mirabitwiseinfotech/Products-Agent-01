
"""Shared catalog summary calculations."""


def summarize_catalog_results(audit_results: list[dict]) -> dict:

    rows = (
        audit_results
        if isinstance(audit_results, list)
        else []
    )

    total_products = len(rows)

    products_with_issues = 0
    total_issues = 0

    products_with_description_issues = 0

    for product in rows:

        if not isinstance(product, dict):
            continue

        issues = product.get("issues") or []

        if not isinstance(issues, list):
            issues = []

        reported_count = product.get("issue_count")

        if isinstance(reported_count, int) and reported_count >= 0:
            issue_count = max(reported_count, len(issues))
        else:
            issue_count = len(issues)

        has_issues = (
            issue_count > 0
            or bool(issues)
            or product.get("is_ready") is False
        )

        if has_issues:
            products_with_issues += 1

        total_issues += issue_count

        description_issue = any(
            isinstance(issue, dict)
            and str(issue.get("field", "")).casefold()
            in {"description", "descriptionhtml"}
            for issue in issues
        )

        if not description_issue:

            fields = product.get("fields") or []

            description_issue = any(
                isinstance(field, dict)
                and str(field.get("field", "")).casefold()
                in {"description", "descriptionhtml"}
                and str(field.get("status", "")).casefold() == "issue"
                for field in fields
            )

        if description_issue:
            products_with_description_issues += 1

    return {
        "total_products": total_products,
        "ready_products": max(
            total_products - products_with_issues,
            0
        ),
        "products_with_issues": products_with_issues,
        "total_issues": total_issues,
        "products_with_description_issues":
            products_with_description_issues,
    }
