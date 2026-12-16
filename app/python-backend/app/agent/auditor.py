
import html
import logging
import re

from app.agent_guides.rules import is_meaningless_or_gibberish
from app.core.config import settings


def clean_text(value: str) -> str:
    if not value:
        return ""

    value = html.unescape(str(value))
    value = re.sub(r"<[^>]*>", " ", value)
    value = re.sub(r"[\s\u00a0\u200b]+", " ", value)

    return value.strip()


def valid_positive_number(value) -> bool:
    try:
        return float(value) > 0
    except (ValueError, TypeError):
        return False


def audit_product(product: dict) -> dict:
    issues = []
    fields = []

    def add_field(
        name: str,
        value,
        problem: str | None,
        action: str,
        affected_count: int | None = None,
    ):
        item = {
            "field": name,
            "value": value,
            "status": "issue" if problem else "ok",
            "issue": problem,
            "action": action if problem else None,
        }

        if affected_count is not None:
            item["affected_count"] = affected_count

        fields.append(item)

        if problem:
            issues.append({
                "field": name,
                "issue": problem,
                "action": action,
            })

    title = (product.get("title") or "").strip()
    description_text = clean_text(product.get("descriptionHtml") or product.get("description") or "")
    description = description_text
    vendor = (product.get("vendor") or "").strip()
    product_type = (product.get("productType") or "").strip()
    tags = product.get("tags") or []
    category = product.get("category") or {}
    seo = product.get("seo") or {}
    images = (product.get("images") or {}).get("nodes", [])
    variants = (product.get("variants") or {}).get("nodes", [])
    metafields = (product.get("metafields") or {}).get("nodes", [])

    # 1. Title
    is_title_empty = not title or not title.strip()
    is_title_weak = (
        not is_title_empty
        and (len(title) < 3 or title.lower() in {"product", "untitled", "new product"})
    )
    title_status = "missing" if is_title_empty else ("weak" if is_title_weak else "ok")
    title_problem = None
    if is_title_empty:
        title_problem = "Title is missing."
    elif is_title_weak:
        title_problem = "Title is unclear or generic."

    add_field(
        "title",
        title,
        title_problem,
        "Generate an improved title suggestion.",
    )

    # 2. Description
    has_desc = bool(description and len(description.split()) > 0)
    word_count = len(description.split()) if has_desc else 0
    is_desc_gib, desc_gib_reason = is_meaningless_or_gibberish(description)

    generic_phrases = [
        "best quality",
        "premium quality",
        "good product",
        "high quality product",
        "best product",
    ]

    is_weak = (
        not has_desc
        or is_desc_gib
        or word_count < settings.MIN_DESCRIPTION_WORDS
        or any(
            phrase in description.lower()
            for phrase in generic_phrases
        )
    )

    desc_status = "missing" if not has_desc else ("weak" if is_weak else "ok")
    desc_missing = not has_desc

    desc_problem = None
    desc_action = None
    if not has_desc:
        desc_problem = "Description is missing."
        desc_action = "Generate a factual customer-facing description."
    elif is_desc_gib:
        desc_problem = f"Description contains meaningless or gibberish content ({desc_gib_reason})."
        desc_action = "Replace gibberish with a factual customer-facing description."
    elif is_weak:
        desc_problem = (
            f"Description is weak or brief ({word_count} words; "
            f"minimum {settings.MIN_DESCRIPTION_WORDS} recommended)."
        )
        desc_action = "Expand and improve the description using verified product facts."

    add_field(
        "description",
        {
            "text": description,
            "word_count": word_count,
        },
        desc_problem,
        desc_action,
    )

    # 3. Shopify category
    from app.metafield_enrichment.category import is_uncategorized

    _cat_missing = is_uncategorized(category)
    category_name = "" if _cat_missing else (category.get("fullName") or category.get("name") or "")

    add_field(
        "category",
        category_name,
        "Product category is missing." if _cat_missing else None,
        "Suggest a suitable Shopify product category.",
    )

    # 4. Product type
    add_field(
        "product_type",
        product_type,
        None,
        "Suggest a product type using verified product information.",
    )

    # 5. Vendor
    add_field(
        "vendor",
        vendor,
        "Vendor is missing." if not vendor else None,
        "Ask the merchant to provide the actual brand or vendor.",
    )

    # 6. Tags
    tag_count = len(tags)

    add_field(
        "tags",
        tags,
        "No product tags found." if tag_count == 0 else None,
        "Generate relevant tags using verified product facts.",
    )

    # 7. Images
    has_featured = bool((product.get("featuredImage") or {}).get("url"))
    image_count = len(images)
    has_images = (image_count > 0) or has_featured
    images_missing = not has_images

    missing_alt = sum(
        1 for image in images
        if not (image.get("altText") or "").strip()
    )

    image_problem = None

    if not has_images:
        image_problem = "Product has no images."
    elif missing_alt:
        image_problem = f"{missing_alt} image(s) have no alt text."

    add_field(
        "images",
        {
            "image_count": image_count,
            "missing_alt_text": missing_alt,
        },
        image_problem,
        "Recommend image upload or suggest factual image alt text.",
    )

    # 8. Variants, SKU and barcode
    missing_sku = sum(
        1 for variant in variants
        if not (variant.get("sku") or "").strip()
    )

    missing_barcode = sum(
        1 for variant in variants
        if not (variant.get("barcode") or "").strip()
    )

    add_field(
        "sku",
        None if not variants else [
            variant.get("sku") for variant in variants
        ],
        None,
        "Ask the merchant to provide unique SKUs.",
        0,
    )

    add_field(
        "barcode",
        None if not variants else [
            variant.get("barcode") for variant in variants
        ],
        (
            None
        ),
        "Ask for genuine barcodes. Never invent them.",
        0,
    )

    # 9. Price and compare-at price
    invalid_prices = sum(
        1 for variant in variants
        if not valid_positive_number(variant.get("price"))
    )

    add_field(
        "price",
        [variant.get("price") for variant in variants],
        (
            f"{invalid_prices} variant(s) have a missing or invalid price."
            if invalid_prices else None
        ),
        "Ask the merchant to provide the correct selling price.",
        invalid_prices,
    )

    invalid_compare_prices = sum(
        1 for variant in variants
        if (
            variant.get("compareAtPrice") is not None
            and (
                not valid_positive_number(variant.get("compareAtPrice"))
                or float(variant["compareAtPrice"])
                <= float(variant.get("price") or 0)
            )
        )
    )

    add_field(
        "compare_at_price",
        [variant.get("compareAtPrice") for variant in variants],
        (
            f"{invalid_compare_prices} variant(s) have an invalid compare-at price."
            if invalid_compare_prices else None
        ),
        "Review compare-at prices only if the product has a genuine higher reference price.",
        invalid_compare_prices,
    )

    # 10. Inventory tracking
    untracked = sum(
        1 for variant in variants
        if not (
            (variant.get("inventoryItem") or {}).get("tracked") is True
        )
    )

    add_field(
        "inventory",
        [
            {
                "variant": variant.get("title"),
                "tracked": (
                    variant.get("inventoryItem") or {}
                ).get("tracked"),
                "quantity": variant.get("inventoryQuantity"),
            }
            for variant in variants
        ],
        (
            f"{untracked} variant(s) are not inventory tracked."
            if untracked else None
        ),
        "Review inventory tracking and stock availability.",
        untracked,
    )

    # 11. Weight
    missing_weight = 0

    for variant in variants:
        inventory_item = variant.get("inventoryItem") or {}
        measurement = inventory_item.get("measurement") or {}
        weight = measurement.get("weight") or {}

        if not valid_positive_number(weight.get("value")):
            missing_weight += 1

    add_field(
        "weight",
        [
            (
                (variant.get("inventoryItem") or {})
                .get("measurement") or {}
            ).get("weight")
            for variant in variants
        ],
        (
            None
        ),
        "Ask the merchant for the actual product weight.",
        0,
    )

    # 12. Shipping
    physical_variants = [
        variant for variant in variants
        if variant.get("requiresShipping") is True
    ]

    add_field(
        "shipping",
        {
            "physical_variant_count": len(physical_variants),
            "shipping_required": bool(physical_variants),
        },
        None,
        "Review shipping configuration.",
    )

    # 13. Metafields
    metafield_count = len(metafields)

    add_field(
        "metafields",
        [
            {
                "namespace": item.get("namespace"),
                "key": item.get("key"),
                "value": item.get("value"),
            }
            for item in metafields
        ],
        (
            "No product metafields found."
            if metafield_count == 0 else None
        ),
        "Suggest relevant product attributes after identifying the product type.",
    )

    # 14 & 15. SEO title & description (shared Weak SEO rule)
    from app.agent_guides.seo.rubric import assess_seo_weakness

    seo_weakness = assess_seo_weakness(product)
    seo_title = (seo.get("title") or "").strip()
    is_seo_title_gib, seo_title_gib_reason = is_meaningless_or_gibberish(seo_title)
    seo_title_issue = None
    if seo_weakness["is_weak"]:
        if not seo_title:
            seo_title_issue = "SEO title is missing."
        elif is_seo_title_gib:
            seo_title_issue = f"SEO title is meaningless or gibberish ({seo_title_gib_reason})."
        elif len(seo_title) < 15:
            seo_title_issue = f"SEO title is very short ({len(seo_title)} chars)."
        elif len(seo_title) > 75:
            seo_title_issue = f"SEO title is too long and may be truncated ({len(seo_title)} chars)."

    seo_description = (seo.get("description") or "").strip()
    is_seo_desc_gib, seo_desc_gib_reason = is_meaningless_or_gibberish(seo_description)
    seo_desc_issue = None
    if seo_weakness["is_weak"]:
        if not seo_description:
            seo_desc_issue = "SEO description is missing."
        elif is_seo_desc_gib:
            seo_desc_issue = f"SEO description is meaningless or gibberish ({seo_desc_gib_reason})."
        elif len(seo_description) < 50:
            seo_desc_issue = f"SEO description is very short ({len(seo_description)} chars)."
        elif len(seo_description) > 165:
            seo_desc_issue = f"SEO description is too long and may be truncated ({len(seo_description)} chars)."

    if seo_weakness["is_weak"] and seo_title_issue is None and seo_desc_issue is None:
        seo_reasons = seo_weakness.get("reasons") or []
        seo_title_issue = " ".join(seo_reasons) if seo_reasons else (seo_weakness.get("reason") or "SEO needs improvement.")

    seo_improvable = True
    seo_no_improvement_reason = None
    if seo_weakness["is_weak"]:
        _missing_seo_inputs = [
            f_name for f_name, f_val in (
                ("title", title),
                ("description", description_text),
                ("vendor", str(product.get("vendor") or "").strip()),
                ("productType", str(product.get("productType") or "").strip()),
            ) if not f_val
        ]
        if not title:
            seo_improvable = False
            seo_no_improvement_reason = "missing required field: title"
        elif not has_desc and not str(product.get("vendor") or "").strip() and not str(product.get("productType") or "").strip():
            seo_improvable = False
            seo_no_improvement_reason = f"missing {', '.join(_missing_seo_inputs)}"

    add_field(
        "seo_title",
        seo_title,
        seo_title_issue,
        "Generate an SEO title using verified product facts.",
    )

    add_field(
        "seo_description",
        seo_description,
        seo_desc_issue,
        "Generate an SEO description using verified product facts.",
    )

    readiness_score = (
        round(
            100 * sum(field["status"] == "ok" for field in fields) / len(fields)
        )
        if fields
        else 0
    )

    return {
        "product_id": product.get("id"),
        "title": title,
        "status": product.get("status"),
        "readiness_score": readiness_score,
        "issue_count": len(issues),
        "is_ready": not any(
            i.get("field") in {"title", "description", "category", "tags", "images", "seo_title", "seo_description"}
            for i in issues
        ),
        "has_title": not is_title_empty,
        "title_status": title_status,
        "title_missing": is_title_empty,
        "has_description": has_desc,
        "description_status": desc_status,
        "description_missing": desc_missing,
        "description_word_count": word_count,
        "has_images": has_images,
        "images_count": image_count,
        "images_missing": images_missing,
        "seo_score": seo_weakness["score"],
        "weak_seo": seo_weakness["is_weak"],
        "seo_improvable": seo_improvable,
        "seo_no_improvement_reason": seo_no_improvement_reason,
        "needs_info": bool(seo_weakness["is_weak"] and not seo_improvable),
        "fields": fields,
        "issues": issues,
    }


def audit_products(products: list) -> dict:
    results = []
    _logger = logging.getLogger(__name__)
    for product in products:
        try:
            results.append(audit_product(product))
        except Exception as exc:
            pid = product.get("id") if isinstance(product, dict) else None
            _logger.exception("Failed to audit product %s: %s", pid, exc)

    return {
        "total_products": len(results),
        "ready_products": sum(
            1 for item in results if item["is_ready"]
        ),
        "products_with_issues": sum(
            1 for item in results if not item["is_ready"]
        ),
        "total_issues": sum(
            item["issue_count"] for item in results
        ),
        "results": results,
    }
