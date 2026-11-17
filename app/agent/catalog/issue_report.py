"""Build count and filtered product-list responses from fresh audit results."""

import re

from app.agent.audit_summary import summarize_catalog_results
from app.agent.catalog.catalog_summary import build_catalog_summary
from app.agent.catalog.issue_analyzer import (
    matches_issue_filter,
    to_issue_product,
)


_FILTER_LABELS = {
    "all": "products with issues",
    "ready": "ready products",
    "attention": "products needing attention",
    "description": "products with description issues",
    "seo": "products with SEO issues",
    "images": "products missing images",
    "image_alt_text": "products with missing image alt text",
    "tags": "products missing tags",
    "weight": "products with invalid or missing weights",
}


def issue_filter_from_message(message: str) -> str:
    value = (message or "").casefold()
    if re.search(r"\balt[\s-]*text\b", value):
        return "image_alt_text"
    if re.search(r"\bseo\b", value):
        return "seo"
    if re.search(r"\bdescriptions?\b", value):
        return "description"
    if re.search(r"\bimages?\b|\bphotos?\b", value):
        return "images"
    if re.search(r"\btags?\b", value):
        return "tags"
    if re.search(r"\bweights?\b", value):
        return "weight"
    if re.search(r"\bready\b", value) and not re.search(
        r"\b(?:issues?|attention|not ready|needing)\b",
        value,
    ):
        return "ready"
    if re.search(r"\b(?:attention|not ready)\b", value):
        return "attention"
    return "all"


def _worst_limit(message: str) -> int:
    match = re.search(r"\b(?:worst|top)\s+(\d{1,3})\b", message or "", re.I)
    return max(1, int(match.group(1))) if match else 10


def build_issue_report(
    audit_report: dict,
    intent: str,
    message: str,
) -> dict:
    audit_results = audit_report.get("results") or []
    issue_filter = issue_filter_from_message(message)
    selected = [
        product
        for product in audit_results
        if isinstance(product, dict)
        and matches_issue_filter(product, issue_filter)
    ]

    is_worst_list = bool(re.search(r"\b(?:worst|top)\b", message or "", re.I))
    if is_worst_list:
        selected.sort(key=lambda product: (
            -int(product.get("issue_count") or 0),
            int(product.get("readiness_score") or 0),
            str(product.get("product_id") or ""),
        ))
        selected = selected[:_worst_limit(message)]

    scan_metadata = {
        key: audit_report.get(key)
        for key in (
            "scanned_count",
            "total_count",
            "total_count_precision",
            "pages_fetched",
            "progress_percent",
            "pagination_complete",
            "scan_complete",
            "scan_error",
            "scan_error_type",
            "scan_warnings",
        )
    }
    summary = build_catalog_summary(audit_results, scan_metadata)
    matching_summary = summarize_catalog_results(selected)
    filter_label = _FILTER_LABELS.get(issue_filter, _FILTER_LABELS["all"])
    scanned_count = summary["scanned_count"]
    singular_filter_label = filter_label.replace("products", "product")

    if summary["scan_complete"]:
        coverage = (
            f"The complete scan inspected {scanned_count} products"
            + (
                f" out of {summary['total_count']}."
                if summary["total_count"] is not None
                else "."
            )
        )
    else:
        coverage = (
            f"This is a partial scan: {scanned_count} products were inspected"
            + (
                f" out of {summary['total_count']}."
                if summary["total_count"] is not None
                else "; the total catalog count is unavailable."
            )
            + " Results cover only the products inspected."
        )
        if summary["scan_error"]:
            coverage += f" Scan detail: {summary['scan_error']}"

    count_label = (
        singular_filter_label
        if len(selected) == 1
        else filter_label
    )
    message_text = f"I found {len(selected)} {count_label}. {coverage}"
    if intent != "catalog_issue_count":
        if is_worst_list:
            if len(selected) == 1:
                message_text = (
                    f"Here is the worst product by issue count. {coverage}"
                )
            else:
                message_text = (
                    f"Here are the {len(selected)} worst products by issue "
                    f"count. {coverage}"
                )
        elif not selected:
            message_text = (
                f"I found no {filter_label} among the products inspected. "
                f"{coverage}"
            )

    result = {
        "task_type": intent,
        "message": message_text,
        "issue_filter": issue_filter,
        "product_count": len(selected),
        "catalog_summary": summary,
        "audit_summary": matching_summary,
        "scanned_count": summary["scanned_count"],
        "total_count": summary["total_count"],
        "pages_fetched": summary["pages_fetched"],
        "progress_percent": summary["progress_percent"],
        "pagination_complete": summary["pagination_complete"],
        "scan_complete": summary["scan_complete"],
        "scan_status": summary["scan_status"],
        "scan_error": summary["scan_error"],
        "scan_error_type": summary["scan_error_type"],
        "scan_warnings": summary["scan_warnings"],
        "shopify_updated": False,
        "approval_required": False,
    }
    if intent != "catalog_issue_count":
        result["audit_results"] = [
            to_issue_product(product, issue_filter)
            for product in selected
        ]
    return result
