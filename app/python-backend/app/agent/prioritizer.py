def get_description_field(product_audit: dict):
    """Find the description field in an audit result."""

    for field in product_audit.get("fields", []):
        if field.get("field") in {"description", "descriptionHtml", "description_html"}:
            return field

    return None


def prioritize_description_products(audit_results: list) -> list:
    """
    Select products with description problems.

    This function does not generate content or update Shopify.
    """

    candidates = []

    for product in audit_results:
        if not isinstance(product, dict) or not product.get("product_id"):
            continue
        description_field = get_description_field(product)

        if description_field:
            if description_field.get("status") != "issue":
                continue
            description_value = description_field.get("value") or {}
            word_count = description_value.get("word_count", 0) if isinstance(description_value, dict) else 0
            audit_issue = description_field.get("issue")
        else:
            issues = product.get("issues") or []
            has_desc_issue = (
                product.get("has_description") is False
                or product.get("description_missing") is True
                or product.get("description_status") in {"missing", "weak"}
                or any(
                    isinstance(iss, dict)
                    and str(iss.get("field") or "").casefold() in {"description", "descriptionhtml", "description_html"}
                    for iss in issues
                )
            )
            if not has_desc_issue:
                continue
            word_count = product.get("description_word_count", 0)
            audit_issue = next(
                (
                    iss.get("issue")
                    for iss in issues
                    if isinstance(iss, dict)
                    and str(iss.get("field") or "").casefold() in {"description", "descriptionhtml", "description_html"}
                ),
                None,
            )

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
            "audit_issue": audit_issue,
            "product": product.get("product"),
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


def prioritize_products_for_target_fields(
    audit_results: list,
    target_fields: list[str] | None = None,
    preserve_order: bool = False,
) -> list:
    """
    Select products with problems in the requested target fields.
    If target_fields is empty or contains both description and SEO,
    products with issues in any requested field are prioritized.
    """
    if not target_fields or set(target_fields) in [{"descriptionHtml"}, {"description"}]:
        return prioritize_description_products(audit_results)

    requested = set(target_fields)
    candidates = []
    seen_pids: set[str] = set()

    for product in audit_results:
        if not isinstance(product, dict) or not product.get("product_id"):
            continue
        norm_pid = str(product.get("product_id")).rstrip("/").split("/")[-1].strip()
        if not norm_pid or norm_pid in seen_pids:
            continue
        seen_pids.add(norm_pid)

        issues = product.get("issues") or []
        fields = {
            f.get("field"): f
            for f in product.get("fields", [])
            if isinstance(f, dict)
        }

        matched_issue = False
        reasons = []

        if "title" in requested:
            title_field = fields.get("title")
            if title_field and title_field.get("status") == "issue":
                matched_issue = True
                reasons.append(title_field.get("issue") or "Title needs improvement.")
            elif product.get("title_missing") is True or product.get("title_status") in {"missing", "weak"}:
                matched_issue = True
                reasons.append("Title is missing or unclear.")

        if "descriptionHtml" in requested:
            desc_field = fields.get("description") or fields.get("descriptionHtml")
            if desc_field and desc_field.get("status") == "issue":
                matched_issue = True
                reasons.append(desc_field.get("issue") or "Description needs improvement.")
            elif product.get("has_description") is False or product.get("description_status") in {"missing", "weak"}:
                matched_issue = True
                reasons.append("Description is missing or weak.")

        if "seo" in requested:
            seo_field = fields.get("seo") or fields.get("seo_title") or fields.get("seo_description")
            if seo_field and seo_field.get("status") == "issue":
                matched_issue = True
                reasons.append(seo_field.get("issue") or "SEO metadata needs improvement.")
            elif any("seo" in str(iss.get("field", "")).lower() for iss in issues if isinstance(iss, dict)):
                matched_issue = True
                reasons.append("SEO metadata is missing or incomplete.")

        if "media" in requested:
            img_field = fields.get("images") or fields.get("image") or fields.get("media")
            img_value = img_field.get("value") if img_field else None
            # "Missing image" means no image at all. Missing alt text is a separate issue
            # and must never put a product that already has images into image generation.
            zero_images = (
                product.get("has_images") is False
                or product.get("images_missing") is True
                or (
                    product.get("has_images") is None
                    and product.get("images_missing") is None
                    and isinstance(img_value, dict)
                    and img_value.get("image_count") == 0
                )
            )
            if zero_images:
                matched_issue = True
                reasons.append("Product has no images.")

        if "tags" in requested and "productType" not in requested:
            tag_field = fields.get("tags")
            if tag_field is not None:
                if tag_field.get("status") == "issue":
                    matched_issue = True
                    reasons.append(tag_field.get("issue") or "Tags need improvement.")
            elif not product.get("tags"):
                matched_issue = True
                reasons.append("No product tags found.")
        elif "productType" in requested and "tags" not in requested:
            ptype_field = fields.get("product_type") or fields.get("productType")
            if ptype_field is not None:
                if ptype_field.get("status") == "issue":
                    matched_issue = True
                    reasons.append(ptype_field.get("issue") or "Product type needs improvement.")
            elif not product.get("productType"):
                matched_issue = True
                reasons.append("Product type is missing.")
        elif "tags" in requested or "productType" in requested:
            tag_field = fields.get("tags") or fields.get("productType") or fields.get("product_type")
            if tag_field and tag_field.get("status") == "issue":
                matched_issue = True
                reasons.append(tag_field.get("issue") or "Tags or product type need improvement.")

        if "category" in requested:
            cat_field = fields.get("category")
            if cat_field and (cat_field.get("status") == "issue" or cat_field.get("is_issue") or not cat_field.get("value")):
                matched_issue = True
                reasons.append(cat_field.get("issue") or "Product category is missing.")
            elif not cat_field and isinstance(product.get("product"), dict):
                from app.metafield_enrichment.category import is_uncategorized
                if is_uncategorized(product["product"].get("category")):
                    matched_issue = True
                    reasons.append("Product category is missing.")

        if "alt_text" in requested:
            img_field = fields.get("images") or fields.get("image") or fields.get("media")
            img_value = img_field.get("value") if img_field else None
            alt_field = fields.get("image_alt_text")
            if isinstance(img_value, dict) and (img_value.get("missing_alt_text") or 0) > 0:
                matched_issue = True
                reasons.append("Product has images missing alt text.")
            elif alt_field and (alt_field.get("is_issue") or (alt_field.get("missing_count") or 0) > 0):
                matched_issue = True
                reasons.append(alt_field.get("issue_description") or "Product has images missing alt text.")

        if not matched_issue and product.get("is_complete") is False and issues and len(requested) >= 4:
            matched_issue = True
            for iss in issues:
                if isinstance(iss, dict) and (iss.get("issue") or iss.get("issue_description")):
                    reasons.append(str(iss.get("issue") or iss.get("issue_description")))

        if matched_issue:
            candidates.append({
                "product_id": product.get("product_id"),
                "product_title": (
                    product.get("title")
                    or product.get("product_title")
                    or product.get("name")
                    or "Untitled product"
                ),
                "priority": "high" if any("missing" in r.lower() or "empty" in r.lower() for r in reasons) else "medium",
                "reason": "; ".join(reasons) or "Product has readiness issues in requested fields.",
                "audit": product,
                "product": product.get("product"),
            })

    if not preserve_order:
        priority_order = {"high": 0, "medium": 1, "low": 2}
        candidates.sort(key=lambda item: priority_order.get(item.get("priority", "medium"), 3))
    return candidates