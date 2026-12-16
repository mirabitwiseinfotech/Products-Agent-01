"""Deterministic product issue detection for All-Issues reports.

Audits the 7 required fields independently:
- Product Title
- Product Description
- SEO Title
- SEO Meta Description
- Product Tags
- Product Images
- Image Alt Text

Distinguishes missing fields from weak fields using project thresholds.
Python determines issues; Gemini is never used for issue detection.
"""

import re
from typing import Any

from app.agent.auditor import audit_product, clean_text
from app.agent_guides.rules import is_meaningless_or_gibberish
from app.core.config import settings


GENERIC_PHRASES = [
    "best quality",
    "premium quality",
    "good product",
    "high quality product",
    "best product",
]

_GENERIC_ALT_TEXT = {
    "image",
    "img",
    "photo",
    "picture",
    "product",
    "product image",
    "product photo",
    "product picture",
    "image of product",
    "photo of product",
}


def assess_image_alt_text(value: Any, product_title: str = "") -> str | None:
    """Return Missing or Weak for alt text that needs work; otherwise return None."""
    text = " ".join(str(value or "").split())
    if not text:
        return "Missing"

    normalized = re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()
    if normalized in _GENERIC_ALT_TEXT or re.fullmatch(
        r"(?:product )?(?:image|img|photo|picture)(?: \d+)?", normalized
    ):
        return "Weak"
    if len(text) > 125:
        return "Weak"
    if len(text) < 10 and text.casefold() != str(product_title or "").strip().casefold():
        return "Weak"
    return None


def _product_image_records(product: dict[str, Any]) -> list[dict[str, Any]]:
    """Combine media, images and featured image without counting the same image twice."""
    records: list[dict[str, Any]] = []
    id_indexes: dict[str, int] = {}
    url_indexes: dict[str, int] = {}

    def add(node: Any, *, media_node: bool = False) -> None:
        if not isinstance(node, dict):
            return
        media_type = str(node.get("mediaContentType") or "").upper()
        if node.get("__typename") not in (None, "MediaImage") or (media_type and media_type != "IMAGE"):
            return
        image = node.get("image") if isinstance(node.get("image"), dict) else {}
        if media_node and not media_type and not image:
            return

        image_id = str(node.get("id") or node.get("mediaId") or "")
        url = str(node.get("url") or image.get("url") or "")
        alt = str(node.get("altText") or node.get("alt") or image.get("altText") or "")
        existing_index = id_indexes.get(image_id) if image_id else None
        if existing_index is None and not image_id and url:
            existing_index = url_indexes.get(url)
        if existing_index is not None:
            existing = records[existing_index]
            if not existing.get("id") and image_id:
                existing["id"] = image_id
                id_indexes[image_id] = existing_index
            if not existing.get("url") and url:
                existing["url"] = url
                url_indexes[url] = existing_index
            if not existing.get("altText") and alt:
                existing["altText"] = alt
            return

        record = {
            "id": image_id,
            "url": url,
            "altText": alt,
            "position": len(records) + 1,
        }
        records.append(record)
        if image_id:
            id_indexes[image_id] = len(records) - 1
        if url:
            url_indexes[url] = len(records) - 1

    media = product.get("media")
    media_nodes = media.get("nodes", []) if isinstance(media, dict) else []
    for node in media_nodes if isinstance(media_nodes, list) else []:
        add(node, media_node=True)

    images = product.get("images")
    image_nodes = images.get("nodes", []) if isinstance(images, dict) else images
    for node in image_nodes if isinstance(image_nodes, list) else []:
        add(node)

    add(product.get("featuredImage"))
    return records


def audit_product_issues(product: dict[str, Any] | None) -> dict[str, Any]:
    """Deterministically audit a single product for the 7 report fields.

    Handles null values, empty fields, and missing nested structures safely.
    """
    if not product or not isinstance(product, dict):
        return {
            "product_id": "",
            "product_title": "Unknown Product",
            "numeric_id": "",
            "readiness_score": 0,
            "is_complete": False,
            "fields": {},
            "confirmed_issues": [
                {
                    "field": "product",
                    "display_name": "Product",
                    "status": "Missing",
                    "is_issue": True,
                    "issue_description": "Product data not found or inaccessible.",
                    "action": "Check product ID and store connection.",
                }
            ],
            "table_columns": {
                "title": "Missing",
                "description": "Missing",
                "seo": "Missing",
                "tags": "Missing",
                "images": "Missing",
                "score": "0%",
            },
        }

    raw_id = str(product.get("id") or "")
    numeric_id = raw_id.rstrip("/").split("/")[-1] if raw_id else ""
    title = (product.get("title") or "").strip()
    description = clean_text(product.get("descriptionHtml"))
    seo = product.get("seo") or {}
    tags = product.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    images = _product_image_records(product)
    has_images = bool(images)

    # Base audit for overall readiness score
    base_product = {**product, "images": {"nodes": images}}
    base_audit = audit_product(base_product)
    readiness_score = base_audit.get("readiness_score", 0)

    fields: dict[str, dict[str, Any]] = {}
    confirmed_issues: list[dict[str, Any]] = []

    # 1. Product Title
    is_title_empty = not title
    is_title_weak = (
        not is_title_empty
        and (len(title) < 3 or title.lower() in {"product", "untitled", "new product"})
    )
    if is_title_empty:
        t_status = "Missing"
        t_desc = "Title is missing."
        t_action = "Generate an improved title suggestion."
    elif is_title_weak:
        t_status = "Weak"
        t_desc = "Title is unclear or generic."
        t_action = "Generate an improved title suggestion."
    else:
        t_status = "Complete"
        t_desc = "Complete"
        t_action = None

    fields["title"] = {
        "field": "title",
        "display_name": "Title",
        "status": t_status,
        "is_issue": t_status != "Complete",
        "issue_description": t_desc,
        "action": t_action,
        "value": title,
    }
    if t_status != "Complete":
        confirmed_issues.append(fields["title"])

    # 2. Product Description
    has_desc = bool(description and len(description.split()) > 0)
    word_count = len(description.split()) if has_desc else 0
    is_desc_gib, desc_gib_reason = is_meaningless_or_gibberish(description)
    is_desc_weak = (
        not has_desc
        or is_desc_gib
        or word_count < settings.MIN_DESCRIPTION_WORDS
        or any(phrase in description.lower() for phrase in GENERIC_PHRASES)
    )

    if not has_desc:
        d_status = "Missing"
        d_desc = "Description is missing."
        d_action = "Generate a detailed product-specific description."
    elif is_desc_gib:
        d_status = "Weak"
        d_desc = f"Description contains meaningless or gibberish content ({desc_gib_reason})."
        d_action = "Replace gibberish with a factual customer-facing description."
    elif is_desc_weak:
        d_status = "Weak"
        d_desc = f"Description is weak or brief ({word_count} words; minimum {settings.MIN_DESCRIPTION_WORDS} recommended)."
        d_action = "Expand and improve the description using verified product facts."
    else:
        d_status = "Complete"
        d_desc = "Complete"
        d_action = None

    fields["description"] = {
        "field": "description",
        "display_name": "Description",
        "status": d_status,
        "is_issue": d_status != "Complete",
        "issue_description": d_desc,
        "action": d_action,
        "value": description[:120] if description else "",
    }
    if d_status != "Complete":
        confirmed_issues.append(fields["description"])

    # 3. SEO Title & 4. SEO Meta Description (shared Weak SEO rule)
    from app.agent_guides.seo.rubric import assess_seo_weakness

    seo_weakness = assess_seo_weakness(product)
    seo_title = (seo.get("title") or "").strip()
    is_seo_title_gib, seo_title_gib_reason = is_meaningless_or_gibberish(seo_title)
    if not seo_weakness["is_weak"]:
        st_status = "Complete"
        st_desc = "Complete"
        st_action = None
    elif not seo_title:
        st_status = "Missing"
        st_desc = "SEO title is missing."
        st_action = "Generate an SEO title and meta description."
    elif is_seo_title_gib:
        st_status = "Weak"
        st_desc = f"SEO title is meaningless or gibberish ({seo_title_gib_reason})."
        st_action = "Generate an SEO title using verified product facts."
    elif len(seo_title) < 15:
        st_status = "Weak"
        st_desc = f"SEO title is very short ({len(seo_title)} chars; minimum 15 recommended)."
        st_action = "Optimize SEO title length (30-60 characters recommended)."
    elif len(seo_title) > 75:
        st_status = "Weak"
        st_desc = f"SEO title is too long ({len(seo_title)} chars; maximum 75 recommended)."
        st_action = "Shorten SEO title to prevent search truncation."
    else:
        st_status = "Complete"
        st_desc = "Complete"
        st_action = None

    seo_desc = (seo.get("description") or "").strip()
    is_seo_desc_gib, seo_desc_gib_reason = is_meaningless_or_gibberish(seo_desc)
    if not seo_weakness["is_weak"]:
        sd_status = "Complete"
        sd_desc = "Complete"
        sd_action = None
    elif not seo_desc:
        sd_status = "Missing"
        sd_desc = "Meta description is missing."
        sd_action = "Generate an SEO meta description."
    elif is_seo_desc_gib:
        sd_status = "Weak"
        sd_desc = f"SEO description is meaningless or gibberish ({seo_desc_gib_reason})."
        sd_action = "Generate an SEO description using verified product facts."
    elif len(seo_desc) < 50:
        sd_status = "Weak"
        sd_desc = f"Meta description is very short ({len(seo_desc)} chars; minimum 50 recommended)."
        sd_action = "Expand meta description (120-155 characters recommended)."
    elif len(seo_desc) > 165:
        sd_status = "Weak"
        sd_desc = f"Meta description is too long and may be truncated ({len(seo_desc)} chars)."
        sd_action = "Shorten meta description to fit search snippets."
    else:
        sd_status = "Complete"
        sd_desc = "Complete"
        sd_action = None

    if seo_weakness["is_weak"] and st_status == "Complete" and sd_status == "Complete":
        st_status = "Weak"
        seo_reasons = seo_weakness.get("reasons") or []
        st_desc = " ".join(seo_reasons) if seo_reasons else (seo_weakness.get("reason") or "SEO needs improvement.")
        st_action = "Optimize SEO title and metadata to reach a score of 80+."

    fields["seo_title"] = {
        "field": "seo_title",
        "display_name": "SEO Title",
        "status": st_status,
        "is_issue": st_status != "Complete",
        "issue_description": st_desc,
        "action": st_action,
        "value": seo_title,
    }
    if st_status != "Complete":
        confirmed_issues.append(fields["seo_title"])

    fields["seo_description"] = {
        "field": "seo_description",
        "display_name": "Meta Description",
        "status": sd_status,
        "is_issue": sd_status != "Complete",
        "issue_description": sd_desc,
        "action": sd_action,
        "value": seo_desc,
    }
    if sd_status != "Complete":
        confirmed_issues.append(fields["seo_description"])

    # 5. Product Tags
    tag_count = len(tags)
    if tag_count == 0:
        tag_status = "Missing"
        tag_desc = "No product tags found."
        tag_action = "Recommend relevant product tags."
    elif tag_count < 3:
        tag_status = "Weak"
        tag_desc = f"Insufficient product tags ({tag_count} found; minimum 3 recommended)."
        tag_action = "Recommend relevant product tags."
    else:
        tag_status = "Complete"
        tag_desc = "Complete"
        tag_action = None

    fields["tags"] = {
        "field": "tags",
        "display_name": "Tags",
        "status": tag_status,
        "is_issue": tag_status != "Complete",
        "issue_description": tag_desc,
        "action": tag_action,
        "value": tags,
    }
    if tag_status != "Complete":
        confirmed_issues.append(fields["tags"])

    # 6. Product Images
    if not has_images:
        img_status = "Missing"
        img_desc = "Product has no images."
        img_action = "Upload product photography."
    else:
        img_status = "Complete"
        img_desc = "Complete"
        img_action = None

    fields["images"] = {
        "field": "images",
        "display_name": "Images",
        "status": img_status,
        "is_issue": img_status != "Complete",
        "issue_description": img_desc,
        "action": img_action,
        "value": len(images),
    }
    if img_status != "Complete":
        confirmed_issues.append(fields["images"])

    # 7. Image Alt Text
    alt_issues = []
    for image in images:
        alt_status = assess_image_alt_text(image.get("altText"), title)
        if alt_status:
            alt_issues.append({
                "mediaId": image.get("id") or None,
                "position": image.get("position"),
                "status": alt_status,
                "issue": "Image alt text is missing." if alt_status == "Missing" else "Image alt text is generic, too short, or too long.",
            })
    missing_alt = sum(1 for image in alt_issues if image["status"] == "Missing")
    weak_alt = len(alt_issues) - missing_alt

    if not has_images:
        alt_status = "Missing"
        alt_desc = "No images to evaluate alt text."
        alt_action = "Provide alt text when uploading images."
    else:
        if alt_issues:
            alt_status = "Weak"
            alt_desc = (
                f"{len(alt_issues)} of {len(images)} image(s) need alt-text improvement "
                f"({missing_alt} missing, {weak_alt} weak)."
            )
            alt_action = "Add descriptive image alt text for accessibility and SEO."
        else:
            alt_status = "Complete"
            alt_desc = "Complete"
            alt_action = None

    fields["image_alt_text"] = {
        "field": "image_alt_text",
        "display_name": "Image Alt Text",
        "status": alt_status,
        "is_issue": alt_status != "Complete",
        "issue_description": alt_desc,
        "action": alt_action,
        "value": f"{len(images) - len(alt_issues)}/{len(images)}" if has_images else "0",
        "missing_count": missing_alt,
        "weak_count": weak_alt,
        "affected_count": len(alt_issues),
        "images": alt_issues,
    }
    if alt_status != "Complete":
        confirmed_issues.append(fields["image_alt_text"])

    # Shopify category: shown on the card only. Not added to confirmed_issues,
    # is_complete or readiness_score. Skipped when the product query did not fetch it.
    if "category" in product:
        from app.metafield_enrichment.category import is_uncategorized

        _cat = product.get("category")
        _cat_missing = is_uncategorized(_cat)
        _cat_name = "" if _cat_missing else str((_cat or {}).get("fullName") or (_cat or {}).get("name") or "")
        fields["category"] = {
            "field": "category",
            "display_name": "Category",
            "status": "Missing" if _cat_missing else "Complete",
            "is_issue": _cat_missing,
            "issue_description": "Product has no category (Uncategorized)." if _cat_missing else "Complete",
            "action": "Assign a Shopify standard category." if _cat_missing else None,
            "value": _cat_name,
        }
        if _cat_missing:
            confirmed_issues.append(fields["category"])

    # Consolidated Columns for the Bulk Markdown Table
    # Title column: OK / Missing / Weak
    col_title = "OK" if t_status == "Complete" else t_status

    # Description column: OK / Missing / Weak
    col_desc = "OK" if d_status == "Complete" else d_status

    # SEO column: OK / Missing / Incomplete / Weak (driven by shared Weak SEO rule)
    if not seo_weakness["is_weak"]:
        col_seo = "OK"
    elif st_status == "Missing" and sd_status == "Missing":
        col_seo = "Missing"
    elif st_status == "Missing" or sd_status == "Missing":
        col_seo = "Incomplete"
    else:
        col_seo = "Weak"

    # Tags column: OK / Missing / Weak
    col_tags = "OK" if tag_status == "Complete" else tag_status

    # Images column: OK / Missing / Missing Alt
    if img_status == "Missing":
        col_images = "Missing"
    elif alt_status != "Complete":
        col_images = "Missing Alt"
    else:
        col_images = "OK"

    return {
        "product_id": raw_id,
        "product_title": title or f"Product #{numeric_id or 'Unknown'}",
        "numeric_id": numeric_id,
        "readiness_score": readiness_score,
        "is_complete": len(confirmed_issues) == 0,
        "fields": fields,
        "confirmed_issues": confirmed_issues,
        "table_columns": {
            "title": col_title,
            "description": col_desc,
            "seo": col_seo,
            "seo_title": "OK" if st_status == "Complete" else st_status,
            "seo_description": "OK" if sd_status == "Complete" else sd_status,
            "tags": col_tags,
            "images": col_images,
            "images_status": "OK" if img_status == "Complete" else img_status,
            "image_alt_text": "OK" if alt_status == "Complete" else alt_status,
            "score": f"{readiness_score}%",
        },
    }
