
import html
import json
import re

from app.agent.gemini_client import generate_gemini_text


def clean_description(text: str) -> str:
    """Keep only customer-facing description text."""

    if not text:
        return ""

    text = re.sub(r"```(?:html|text)?", "", text, flags=re.IGNORECASE)
    text = text.replace("```", "").strip()

    unwanted_sections = [
        "merchant information needed",
        "missing information",
        "information needed from merchant",
        "additional information required",
        "internal notes",
    ]

    lower_text = text.lower()

    positions = [
        lower_text.find(section)
        for section in unwanted_sections
        if lower_text.find(section) >= 0
    ]

    if positions:
        text = text[:min(positions)]

    lines = []

    for line in text.splitlines():
        line = line.strip()

        if not line:
            continue

        if line.lower() in {
            "description:",
            "product description:",
            "improved description:",
            "customer-facing description:",
        }:
            continue

        line = re.sub(r"^[-*•]\s*", "", line)
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = line.replace("**", "").replace("__", "")

        lines.append(line)

    return "\n".join(lines).strip()


def text_to_html(text: str) -> str:
    """Convert customer-facing text into safe paragraph HTML."""

    if not text:
        return ""

    text = html.unescape(str(text))
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    if not text:
        return ""

    return f"<p>{html.escape(text)}</p>"


def parse_ai_json(text: str) -> dict:
    """Parse a JSON object returned by the AI."""

    text = (text or "").strip()

    text = re.sub(
        r"^```(?:json)?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\s*```$", "", text)

    start = text.find("{")
    end = text.rfind("}")

    if start < 0 or end < start:
        raise ValueError("AI did not return valid JSON suggestions.")

    try:
        result = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError("AI returned invalid JSON.") from exc

    if not isinstance(result, dict):
        raise ValueError("AI response must be a JSON object.")

    return result


def build_verified_product_facts(product: dict) -> dict:
    """Pass actual Shopify facts to the AI, not invented facts."""

    variants = (product.get("variants") or {}).get("nodes", [])
    images = (product.get("images") or {}).get("nodes", [])
    category = product.get("category") or {}
    seo = product.get("seo") or {}

    return {
        "id": product.get("id"),
        "title": product.get("title"),
        "vendor": product.get("vendor"),
        "product_type": product.get("productType"),
        "category": category.get("fullName"),
        "tags": product.get("tags") or [],
        "existing_description": product.get("descriptionHtml") or "",
        "seo_title": seo.get("title"),
        "seo_description": seo.get("description"),
        "images": [
            {
                "alt_text": image.get("altText"),
            }
            for image in images
        ],
        "variants": [
            {
                "title": variant.get("title"),
                "sku": variant.get("sku"),
                "barcode": variant.get("barcode"),
                "price": variant.get("price"),
                "compare_at_price": variant.get("compareAtPrice"),
                "requires_shipping": variant.get("requiresShipping"),
            }
            for variant in variants
        ],
    }


def _empty_suggestions() -> dict:
    """Return a consistent empty suggestion structure."""

    return {
        "title_suggestion": "",
        "description_suggestion": "",
        "product_type_suggestion": "",
        "category_suggestion": "",
        "tags_suggestion": [],
        "seo_title_suggestion": "",
        "seo_description_suggestion": "",
        "image_alt_suggestions": [],
        "missing_information": [],
        "explanations": [],
    }


def _get_safe_verified_claims(evidence: dict) -> list:
    """
    Extract facts accepted by the evidence validator.

    The validator must already have checked source content and product
    identity. This function applies additional structural checks.
    """

    if (
        evidence.get("validation_status") != "review_required"
        or evidence.get("product_identity_match") is not True
    ):
        return []

    verified_facts = evidence.get("verified_facts", [])

    if not isinstance(verified_facts, list):
        return []

    safe_claims = []

    for item in verified_facts:
        if not isinstance(item, dict):
            continue

        fact = item.get("fact")
        source_urls = item.get("source_urls")

        if not isinstance(fact, str) or not fact.strip():
            continue

        if not isinstance(source_urls, list) or not source_urls:
            continue

        # Only accept claims with at least one non-empty source URL.
        valid_sources = [
            url.strip()
            for url in source_urls
            if isinstance(url, str) and url.strip()
        ]

        if not valid_sources:
            continue

        safe_claims.append(fact.strip())

    return list(dict.fromkeys(safe_claims))


async def generate_product_suggestions(
    product: dict,
    evidence: dict | None = None,
) -> dict:
    """
    Generate safe product suggestions.

    When evidence is supplied, use only validated, product-matched
    research. Do not manufacture product copy from Shopify identity fields.

    When evidence is omitted, retain the legacy Gemini suggestion path.
    """

    facts = build_verified_product_facts(product)

    # Shopify-data-only proposals may use Gemini to improve wording, but
    # the prompt is restricted to the supplied Shopify fields and does not
    # claim external research or verified facts.
    if (
        evidence is None
        or evidence.get("validation_status") == "shopify_data_only"
    ):
        prompt = f"""
You are a Shopify product catalog improvement assistant.

Use only these facts from the current Shopify product record. Do not use
external knowledge or claim that you researched this product:
{json.dumps(facts, ensure_ascii=False)}

Return ONE valid JSON object with these keys:

{{
  "title_suggestion": "",
  "description_suggestion": "",
  "product_type_suggestion": "",
  "category_suggestion": "",
  "tags_suggestion": [],
  "seo_title_suggestion": "",
  "seo_description_suggestion": "",
  "image_alt_suggestions": [],
  "missing_information": [],
  "explanations": []
}}

STRICT RULES:

1. Never invent product facts, features, uses, materials, dimensions,
   benefits, compatibility, or care instructions.
2. Use only facts present in the Shopify data.
3. Do not invent SKU, barcode, price, inventory, weight,
   dimensions, material, growing instructions, sunlight,
   watering, or shipping facts.
4. Do not invent vendor or brand names.
5. Do not create product specifications that are missing.
6. Do not add unsupported product claims to descriptions or SEO.
7. Do not invent Shopify category IDs.
8. Do not create unnecessary changes to accurate existing content.
9. Return empty suggestions when a useful, grounded change is not justified.
10. Return JSON only.

Use clear, polished, customer-facing language rather than copying weak or
punctuated source text verbatim. Keep the title and SEO title concise.
For missing_information, ask the merchant for facts required for a more
specific description. Never imply that Shopify has been changed.

"""

        raw = await generate_gemini_text(prompt)
        result = parse_ai_json(raw)

        description = clean_description(
            str(result.get("description_suggestion") or "")
        )

        return {
            "product_id": product.get("id"),
            "product_title": product.get("title"),
            "title_suggestion": str(
                result.get("title_suggestion") or ""
            ).strip(),
            "description_suggestion": description,
            "product_type_suggestion": str(
                result.get("product_type_suggestion") or ""
            ).strip(),
            "category_suggestion": str(
                result.get("category_suggestion") or ""
            ).strip(),
            "tags_suggestion": (
                result.get("tags_suggestion")
                if isinstance(result.get("tags_suggestion"), list)
                else []
            ),
            "seo_title_suggestion": str(
                result.get("seo_title_suggestion") or ""
            ).strip(),
            "seo_description_suggestion": str(
                result.get("seo_description_suggestion") or ""
            ).strip(),
            "image_alt_suggestions": (
                result.get("image_alt_suggestions")
                if isinstance(result.get("image_alt_suggestions"), list)
                else []
            ),
            "missing_information": (
                result.get("missing_information")
                if isinstance(result.get("missing_information"), list)
                else []
            ),
            "explanations": (
                result.get("explanations")
                if isinstance(result.get("explanations"), list)
                else []
            ),
        }

    # Validated external evidence remains handled conservatively below.
    if not isinstance(evidence, dict):
        evidence = {}

    result = _empty_suggestions()

    safe_claims = _get_safe_verified_claims(evidence)

    existing_description = str(
        facts.get("existing_description") or ""
    )

    existing_text = html.unescape(existing_description)
    existing_text = re.sub(r"<[^>]*>", " ", existing_text)
    existing_text = re.sub(r"\s+", " ", existing_text).strip()

    # Only add verified claims that are not already in the description.
    new_claims = [
        claim
        for claim in safe_claims
        if claim.casefold() not in existing_text.casefold()
    ]

    if new_claims:
        result["description_suggestion"] = " ".join(
            part
            for part in [existing_text, *new_claims]
            if part
        )

        result["explanations"] = [
            "Only validated, product-matched research facts were used.",
            "No unsupported product specifications or marketing claims were added.",
        ]

    title = str(facts.get("title") or "").strip()
    existing_seo_title = str(facts.get("seo_title") or "").strip()
    if title and not existing_seo_title:
        result["seo_title_suggestion"] = title
        result["explanations"].append(
            "Uses the verified Shopify product title to fill the missing SEO title."
        )

    existing_seo_description = str(facts.get("seo_description") or "").strip()
    if existing_text and not existing_seo_description:
        seo_text = re.sub(r"\s+", " ", existing_text).strip()
        if seo_text:
            result["seo_description_suggestion"] = (
                seo_text[:157].rstrip(" .,;:") + "..."
                if len(seo_text) > 160
                else seo_text
            )
            result["explanations"].append(
                "Reuses only the existing Shopify description to fill missing SEO metadata."
            )

    missing_information = evidence.get("missing_information", [])
    result["missing_information"] = (
        list(missing_information)
        if isinstance(missing_information, list)
        else []
    )
    if not existing_text and not safe_claims:
        result["missing_information"].append(
            "Provide accurate product features or specifications before drafting a new product description."
        )

    if not result["explanations"]:
        result["explanations"].append(
            "No safe field changes were found from the available Shopify data and validated research."
        )

    return {
        "product_id": product.get("id"),
        "product_title": product.get("title"),
        "title_suggestion": result["title_suggestion"],
        "description_suggestion": clean_description(
            result["description_suggestion"]
        ),
        "product_type_suggestion": result["product_type_suggestion"],
        "category_suggestion": result["category_suggestion"],
        "tags_suggestion": result["tags_suggestion"],
        "seo_title_suggestion": result["seo_title_suggestion"],
        "seo_description_suggestion": result["seo_description_suggestion"],
        "image_alt_suggestions": result["image_alt_suggestions"],
        "missing_information": result["missing_information"],
        "explanations": result["explanations"],
    }


async def prepare_description_proposal(
    product: dict,
    evidence: dict | None = None,
) -> dict:
    """
    Prepare a product proposal using validated evidence.

    This function does not update Shopify. It only prepares a pending
    proposal for later individual merchant approval.
    """

    if not isinstance(evidence, dict):
        evidence = {}

    suggestions = await generate_product_suggestions(
        product,
        evidence=evidence,
    )

    current_seo = product.get("seo") or {}
    current_tags = product.get("tags") or []

    current_values = {
        "title": product.get("title") or "",
        "descriptionHtml": product.get("descriptionHtml") or "",
        "productType": product.get("productType") or "",
        "tags": current_tags,
        "seo_title": current_seo.get("title") or "",
        "seo_description": current_seo.get("description") or "",
    }
    shopify_only_draft = (
        evidence.get("validation_status") == "shopify_data_only"
    )

    proposed_updates = {}
    field_reasons = {}

    # Only description improvements backed by validated research
    # are currently eligible in this safe proposal path.
    new_description = suggestions.get(
        "description_suggestion",
        "",
    )

    if new_description:
        new_description_html = text_to_html(new_description)

        if (
            new_description_html
            and new_description_html != current_values["descriptionHtml"]
        ):
            proposed_updates["descriptionHtml"] = new_description_html
            field_reasons["descriptionHtml"] = (
                (
                    "AI-drafted using only facts present in the Shopify product record."
                    if shopify_only_draft
                    else "Uses the existing description and validated, product-matched facts only."
                )
            )

    seo_updates = {}
    seo_title = suggestions.get("seo_title_suggestion")
    if seo_title and seo_title != current_values["seo_title"]:
        seo_updates["title"] = seo_title
        field_reasons["seo_title"] = (
            (
                "AI-drafted using only facts present in the Shopify product record."
                if shopify_only_draft
                else "Fills missing SEO metadata using the verified Shopify product title."
            )
        )
    seo_description = suggestions.get("seo_description_suggestion")
    if (
        seo_description
        and seo_description != current_values["seo_description"]
    ):
        seo_updates["description"] = seo_description
        field_reasons["seo_description"] = (
            (
                "AI-drafted using only facts present in the Shopify product record."
                if shopify_only_draft
                else "Reuses the existing Shopify description without adding product claims."
            )
        )
    if seo_updates:
        proposed_updates["seo"] = seo_updates

    if not proposed_updates:
        raise ValueError(
            "No safe field changes can be prepared from the available verified information. "
            "Provide the missing product facts or approve external research."
        )

    verified_shopify_facts = [
        {
            "fact": f"Shopify product title: {current_values['title']}",
            "source": "Shopify product record",
        }
    ]
    if current_values["descriptionHtml"]:
        verified_shopify_facts.append({
            "fact": "Existing Shopify product description",
            "source": "Shopify product record",
        })

    return {
        "product_id": product["id"],
        "product_title": product.get("title"),
        "current_values": current_values,
        "proposed_updates": proposed_updates,
        "missing_information": suggestions.get(
            "missing_information",
            [],
        ),
        "explanations": suggestions.get(
            "explanations",
            [],
        ),
        "field_reasons": field_reasons,
        "evidence": {
            "validation_status": evidence.get(
                "validation_status",
                "not_provided",
            ),
            "product_identity_match": evidence.get(
                "product_identity_match",
                False,
            ),
            "verified_facts": [
                *(
                    evidence.get("verified_facts")
                    if isinstance(evidence.get("verified_facts"), list)
                    else []
                ),
                *verified_shopify_facts,
            ],
            "uncertain_facts": evidence.get(
                "uncertain_facts",
                [],
            ),
            "missing_information": evidence.get(
                "missing_information",
                [],
            ),
            "conflicts": evidence.get(
                "conflicts",
                [],
            ),
        },
        "approval_status": "pending",
    }
