"""Markdown report generator for individual product and bulk all-issues reports.

Generates clean, standardized Markdown tables matching project specifications:
- Individual report: Field | Status | What's Missing or Weak + Gemini Recommendations
- Bulk report: Product | Title | Description | SEO | Tags | Images | Score +
  AI Recommended Improvements table + Common issues summary
"""

from typing import Any


def format_individual_report(
    product_audit: dict[str, Any],
    recommendations: list[dict[str, str]],
) -> str:
    """Generate Markdown report for an individual product."""
    title = product_audit.get("product_title", "Unknown Product")
    fields = product_audit.get("fields", {})
    is_complete = product_audit.get("is_complete", False)

    # 7 standard rows in specified order
    ordered_keys = [
        ("title", "Title"),
        ("description", "Description"),
        ("seo_title", "SEO Title"),
        ("seo_description", "Meta Description"),
        ("tags", "Tags"),
        ("images", "Images"),
        ("image_alt_text", "Image Alt Text"),
    ]

    table_lines = [
        f"**Product: {title}**",
        "",
        "| Field | Status | What's Missing or Weak |",
        "|---|---|---|",
    ]

    for key, display in ordered_keys:
        field_info = fields.get(key, {})
        status = field_info.get("status", "Complete")
        # Format Status as "Complete" or "Issue"
        status_label = "Complete" if status == "Complete" else "Issue"
        desc = field_info.get("issue_description") or "Complete"
        # Sanitize pipes to keep markdown valid
        safe_desc = str(desc).replace("|", "\\|")
        table_lines.append(f"| {display} | {status_label} | {safe_desc} |")

    table_lines.append("")
    table_lines.append("**Gemini Recommendations**")
    table_lines.append("")

    if is_complete or not recommendations:
        table_lines.append("The product is complete. All inspected fields meet commerce readiness standards. No improvements are needed.")
    else:
        for rec in recommendations:
            f = rec.get("field", "Field")
            prob = rec.get("current_problem", "")
            imp = rec.get("recommended_improvement", "")
            if prob and prob != imp:
                table_lines.append(f"- **{f}**: {imp}")
            else:
                table_lines.append(f"- **{f}**: {imp}")

    return "\n".join(table_lines)


def format_bulk_report(
    audited_products: list[dict[str, Any]],
    recommendations: list[dict[str, str]],
) -> str:
    """Generate consolidated Markdown report for multiple incomplete products."""
    count = len(audited_products)
    lines = [
        f"### Bulk All-Issues Report ({count} Incomplete Products)",
        "",
        "| Product | Title | Description | SEO | Tags | Images | Score |",
        "|---|---|---|---|---|---|---|",
    ]

    # Summary counters
    issue_counts = {
        "Description": 0,
        "SEO": 0,
        "Images": 0,
        "Tags": 0,
        "Title": 0,
    }

    for p in audited_products:
        p_title = str(p.get("product_title", "Product")).replace("|", "\\|")
        cols = p.get("table_columns", {})
        title_col = cols.get("title", "OK")
        desc_col = cols.get("description", "OK")
        seo_col = cols.get("seo", "OK")
        tags_col = cols.get("tags", "OK")
        images_col = cols.get("images", "OK")
        score_col = cols.get("score", "0%")

        lines.append(
            f"| {p_title} | {title_col} | {desc_col} | {seo_col} | {tags_col} | {images_col} | {score_col} |"
        )

        # Count issues for common summary
        fields = p.get("fields", {})
        if fields.get("description", {}).get("is_issue"):
            issue_counts["Description"] += 1
        if fields.get("seo_title", {}).get("is_issue") or fields.get("seo_description", {}).get("is_issue"):
            issue_counts["SEO"] += 1
        if fields.get("images", {}).get("is_issue") or fields.get("image_alt_text", {}).get("is_issue"):
            issue_counts["Images"] += 1
        if fields.get("tags", {}).get("is_issue"):
            issue_counts["Tags"] += 1
        if fields.get("title", {}).get("is_issue"):
            issue_counts["Title"] += 1

    lines.append("")
    lines.append("**AI Recommended Improvements**")
    lines.append("")

    if recommendations:
        lines.append("| Product | Field | Current Problem | Recommended Improvement |")
        lines.append("|---|---|---|---|")
        for rec in recommendations:
            r_prod = str(rec.get("product", "Product")).replace("|", "\\|")
            r_field = str(rec.get("field", "Field")).replace("|", "\\|")
            r_prob = str(rec.get("current_problem", "")).replace("|", "\\|")
            r_imp = str(rec.get("recommended_improvement", "")).replace("|", "\\|")
            lines.append(f"| {r_prod} | {r_field} | {r_prob} | {r_imp} |")
    else:
        lines.append("No active improvement recommendations required for these products.")

    lines.append("")
    lines.append("**Common Issues Summary:**")

    sorted_issues = sorted(issue_counts.items(), key=lambda x: x[1], reverse=True)
    active_issues = [item for item in sorted_issues if item[1] > 0]
    if active_issues:
        for name, cnt in active_issues:
            pct = round(100 * cnt / count) if count else 0
            lines.append(f"- **{name}**: {cnt} products ({pct}%)")
    else:
        lines.append("- All inspected products meet baseline requirements.")

    return "\n".join(lines)


def aggregate_bulk_report(
    audited_products: list[dict[str, Any]],
    recommendations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Aggregate deterministic product audits into the structured bulk inspection report schema.

    Categories:
    - Product Description
    - SEO & Metadata
    - Product Tags
    - Product Images
    - Image Alt Text
    - Product Title
    """
    total_count = len(audited_products)
    if total_count == 0:
        return {
            "type": "bulk_inspection_report",
            "report_type": "bulk_inspection_report",
            "status": "completed",
            "audit_scope": {
                "audited_count": 0,
                "total_inspected": 0,
                "scope_text": "Bulk Catalog Scan (0 Products)",
            },
            "issues_found": 0,
            "avg_readiness_score": 0,
            "categories": [],
            "products": [],
            "available_actions": [],
            "recommendations_available": False,
        }

    # Map recommendations by (normalized_title, normalized_field)
    rec_by_field: dict[str, list[str]] = {}
    if recommendations:
        for rec in recommendations:
            f = str(rec.get("field", "")).strip().lower()
            imp = str(rec.get("recommended_improvement", "")).strip()
            if imp:
                rec_by_field.setdefault(f, []).append(imp)

    # Category buckets definition
    # (display_name, key, list_of_audit_fields, default_finding_missing, default_finding_passed, default_action)
    category_defs = [
        {
            "category": "Product Description",
            "audit_fields": ["description"],
            "action_id": "improve_descriptions",
            "action_label": "Generate Descriptions",
            "default_action": "Bulk generate rich product descriptions.",
        },
        {
            "category": "SEO & Metadata",
            "audit_fields": ["seo_title", "seo_description"],
            "action_id": "improve_seo",
            "action_label": "Fix SEO & Titles",
            "default_action": "Auto-generate SEO titles & handles.",
        },
        {
            "category": "Product Tags",
            "audit_fields": ["tags"],
            "action_id": "improve_tags",
            "action_label": "Auto-Tag Products",
            "default_action": "Generate relevant category & search tags.",
        },
        {
            "category": "Product Images",
            "audit_fields": ["images"],
            "action_id": "improve_images",
            "action_label": "Add Product Images",
            "default_action": "Upload high-resolution photography for products without images.",
        },
        {
            "category": "Image Alt Text",
            "audit_fields": ["image_alt_text"],
            "action_id": "improve_alt_text",
            "action_label": "Generate Alt Text",
            "default_action": "Add descriptive accessibility & SEO alt text to all product images.",
        },
        {
            "category": "Product Title",
            "audit_fields": ["title"],
            "action_id": "improve_titles",
            "action_label": "Improve Titles",
            "default_action": "Refine product titles to be clear, descriptive, and unique.",
        },
        {
            "category": "Product Category",
            "audit_fields": ["category"],
            "action_id": "improve_category",
            "action_label": "Assign Categories",
            "default_action": "Assign a Shopify product category",
        },
    ]

    total_failed_fields = 0
    scores: list[int] = []
    product_rows: list[dict[str, Any]] = []

    # Track category-level counts
    cat_counts: dict[str, dict[str, Any]] = {}
    for cdef in category_defs:
        cat_counts[cdef["category"]] = {
            "affected_count": 0,
            "has_missing": False,
            "has_weak": False,
            "sample_issues": [],
        }

    for p in audited_products:
        p_id = str(p.get("product_id") or "")
        p_title = str(p.get("product_title") or f"Product #{p_id.split('/')[-1]}")
        p_score = int(round(p.get("readiness_score", 0)))
        scores.append(p_score)

        p_fields = p.get("fields", {})
        p_missing_badges: list[str] = []

        # Check each category for this product
        for cdef in category_defs:
            cat_name = cdef["category"]
            c_fields = cdef["audit_fields"]
            cat_affected_for_prod = False
            cat_missing_for_prod = False

            for f_key in c_fields:
                f_info = p_fields.get(f_key, {})
                if f_info.get("is_issue"):
                    cat_affected_for_prod = True
                    total_failed_fields += 1
                    status_val = str(f_info.get("status", "")).strip().lower()
                    if status_val == "missing":
                        cat_missing_for_prod = True
                    desc = f_info.get("issue_description") or ""
                    if desc:
                        cat_counts[cat_name]["sample_issues"].append(desc)

            if cat_affected_for_prod:
                cat_counts[cat_name]["affected_count"] += 1
                if cat_missing_for_prod:
                    cat_counts[cat_name]["has_missing"] = True
                else:
                    cat_counts[cat_name]["has_weak"] = True

                # Badge label for Product breakdown
                if cat_name == "Product Description":
                    p_missing_badges.append("Description")
                elif cat_name == "SEO & Metadata":
                    p_missing_badges.append("SEO")
                elif cat_name == "Product Tags":
                    p_missing_badges.append("Tags")
                elif cat_name == "Product Images":
                    p_missing_badges.append("Images")
                elif cat_name == "Image Alt Text":
                    p_missing_badges.append("Alt Text")
                elif cat_name == "Product Title":
                    p_missing_badges.append("Title")
                elif cat_name == "Product Category":
                    p_missing_badges.append("Category")

        product_rows.append({
            "id": p_id,
            "product_id": p_id,
            "numeric_id": p.get("numeric_id") or p_id.rstrip("/").split("/")[-1],
            "title": p_title,
            "score": p_score,
            "missing_fields": list(dict.fromkeys(p_missing_badges)),
            "is_complete": p.get("is_complete", False),
        })

    # Sort products by score ascending (lowest readiness score first)
    product_rows.sort(key=lambda x: x["score"])

    avg_score = int(round(sum(scores) / len(scores))) if scores else 0

    # Build categories list
    categories: list[dict[str, Any]] = []
    available_actions: list[dict[str, str]] = []

    # If any issues found, "Fix All Bulk Issues" is the first quick action
    if total_failed_fields > 0:
        available_actions.append({
            "id": "fix_all_bulk_issues",
            "label": "Fix All Bulk Issues",
            "prompt": (
            "Improve missing alt text in my store."
            if all(v["affected_count"] == 0 for k, v in cat_counts.items() if k != "Image Alt Text")
            else "Improve all issues for all incomplete products"
            ),
        })

    for cdef in category_defs:
        cat_name = cdef["category"]
        stat_data = cat_counts[cat_name]
        aff_cnt = stat_data["affected_count"]

        # status rule: passed if affected_count == 0; critical if missing on any; warning if only weak/incomplete
        if aff_cnt == 0:
            status_str = "passed"
            if cat_name == "Image Alt Text":
                finding = "All product images include alt text."
            elif cat_name == "SEO & Metadata":
                finding = "SEO titles and meta descriptions are properly configured."
            elif cat_name == "Product Description":
                finding = "All products have complete descriptions."
            elif cat_name == "Product Tags":
                finding = "All products have appropriate tags assigned."
            elif cat_name == "Product Images":
                finding = "All products include quality images."
            elif cat_name == "Product Category":
                finding = "All products have a Shopify category assigned."
            else:
                finding = "All product titles are clear and formatted."
            rec_action = "No action needed."
        elif stat_data["has_missing"]:
            status_str = "critical"
            if cat_name == "Product Description":
                finding = f"{aff_cnt} of {total_count} products lack descriptions."
            elif cat_name == "SEO & Metadata":
                finding = f"{aff_cnt} of {total_count} products missing SEO metadata."
            elif cat_name == "Product Tags":
                finding = f"{aff_cnt} of {total_count} products missing tags."
            elif cat_name == "Product Images":
                finding = f"{aff_cnt} of {total_count} products have no images."
            elif cat_name == "Image Alt Text":
                finding = f"{aff_cnt} of {total_count} products have images without alt text."
            elif cat_name == "Product Category":
                finding = f"{aff_cnt} of {total_count} products have no category"
            else:
                finding = f"{aff_cnt} of {total_count} products missing titles."
            rec_action = cdef["default_action"]
        else:
            status_str = "warning"
            if cat_name == "Product Description":
                finding = f"{aff_cnt} of {total_count} products have weak or brief descriptions."
            elif cat_name == "SEO & Metadata":
                finding = f"{aff_cnt} of {total_count} products have short or incomplete SEO metadata."
            elif cat_name == "Product Tags":
                finding = f"{aff_cnt} of {total_count} products have incomplete tags."
            elif cat_name == "Product Images":
                finding = f"{aff_cnt} of {total_count} products need additional product photography."
            elif cat_name == "Image Alt Text":
                finding = f"{aff_cnt} of {total_count} products have images lacking descriptive alt text."
            else:
                finding = f"{aff_cnt} of {total_count} products have generic or unclear titles."
            rec_action = cdef["default_action"]

        # If recommendations provided from Gemini for this category, refine rec_action
        cat_search_keys = [cat_name.lower()]
        if cat_name == "Product Description":
            cat_search_keys.extend(["description", "descriptions"])
        elif cat_name == "SEO & Metadata":
            cat_search_keys.extend(["seo", "meta", "seo title"])
        elif cat_name == "Product Tags":
            cat_search_keys.extend(["tag", "tags"])
        elif cat_name == "Product Images":
            cat_search_keys.extend(["image", "images", "photo"])
        elif cat_name == "Image Alt Text":
            cat_search_keys.extend(["alt", "alt text", "image alt text"])
        elif cat_name == "Product Title":
            cat_search_keys.extend(["title", "product title"])

        if cat_name != "Product Category":
            for k in cat_search_keys:
                if k in rec_by_field and rec_by_field[k] and aff_cnt > 0:
                    # Use Gemini-generated recommendation text
                    rec_action = rec_by_field[k][0]
                    break

        categories.append({
            "category": cat_name,
            "status": status_str,
            "affected_count": aff_cnt,
            "total_count": total_count,
            "finding": finding,
            "recommended_action": rec_action,
        })

        if aff_cnt > 0:
            available_actions.append({
                "id": cdef["action_id"],
                "label": cdef["action_label"],
                "prompt": (
                    f"Improve descriptions for {total_count} products"
                    if cdef["action_id"] == "improve_descriptions"
                    else f"Improve SEO for {total_count} products"
                    if cdef["action_id"] == "improve_seo"
                    else f"Improve tags for {total_count} products"
                    if cdef["action_id"] == "improve_tags"
                    else f"Improve images for {total_count} products"
                    if cdef["action_id"] == "improve_images"
                    else "Improve missing alt text in my store."
                    if cat_name == "Image Alt Text"
                    else "Improve all issues for all incomplete products"
                    if cdef["action_id"] == "improve_category"
                    else f"Improve titles for {total_count} products"
                ),
            })

    return {
        "type": "bulk_inspection_report",
        "report_type": "bulk_inspection_report",
        "status": "completed",
        "audit_scope": {
            "audited_count": total_count,
            "total_inspected": total_count,
            "scope_text": f"Bulk Catalog Scan ({total_count} Products)",
        },
        "issues_found": total_failed_fields,
        "avg_readiness_score": avg_score,
        "categories": categories,
        "products": product_rows,
        "available_actions": available_actions,
        "recommendations_available": bool(recommendations),
    }

