def get_description_field(product_audit: dict):
    """Find the description field in an audit result."""

    for field in product_audit.get("fields", []):
        if field.get("field") == "description":
            return field

    return None


def prioritize_description_products(audit_results: list) -> list:
    """
    Select products with description problems.

    This function does not generate content or update Shopify.
    """

    candidates = []

    for product in audit_results:
        description_field = get_description_field(product)

        if not description_field:
            continue

        if description_field.get("status") != "issue":
            continue

        description_value = description_field.get("value") or {}

        if isinstance(description_value, dict):
            word_count = description_value.get("word_count", 0)
        else:
            word_count = 0

        word_count = word_count if isinstance(word_count, int) else 0

        if word_count == 0:
            priority = "high"
            reason = "Product description is empty."

        elif word_count < 15:
            priority = "high"
            reason = (
                f"Product description is very short "
                f"({word_count} words)."
            )

        elif word_count < 35:
            priority = "medium"
            reason = (
                f"Product description is short "
                f"({word_count} words)."
            )

        else:
            priority = "medium"
            reason = (
                "Product description contains generic or weak wording."
            )

        candidates.append({
            "product_id": product.get("product_id"),
            "product_title": (
                product.get("title")
                or product.get("product_title")
                or product.get("name")
                or "Untitled product"
            ),
            "description_word_count": word_count,
            "priority": priority,
            "reason": reason,
            "audit_issue": description_field.get("issue"),
        })

    priority_order = {
        "high": 0,
        "medium": 1,
        "low": 2,
    }

    candidates.sort(
        key=lambda item: (
            priority_order.get(item["priority"], 3),
            item["description_word_count"],
        )
    )

    return candidates