"""Gemini recommendation service for confirmed product issues.

Critical Rules:
- Python decides what is missing; Gemini never decides whether an issue exists.
- Gemini receives confirmed audit issues and recommends improvements only for those issues.
- Uses the project's existing Gemini provider manager via generate_gemini_text.
- Never fails the report: if Gemini API errors or is unreachable, deterministic fallback
  recommendations are returned with an appropriate status note.
"""

import json
import logging
import re
from typing import Any

from app.agent.gemini_client import generate_gemini_text

logger = logging.getLogger(__name__)


def _deterministic_fallback_recommendation(
    product_title: str,
    field: str,
    problem: str,
    action: str | None = None,
) -> str:
    """Deterministic fallback recommendation if Gemini API is unreachable or fails."""
    if action:
        return action
    field_lower = field.lower()
    if "desc" in field_lower:
        return f"Generate a detailed, customer-facing description highlighting features, materials, and benefits for {product_title}."
    if "seo" in field_lower or "meta" in field_lower:
        return f"Create a search-optimized title (30-60 characters) and compelling meta description (120-155 characters) for {product_title}."
    if "tag" in field_lower:
        return f"Assign 3-5 relevant product tags identifying category, material, and target use for {product_title}."
    if "alt" in field_lower:
        return f"Add clear, accessibility-friendly alt text describing each image accurately for {product_title}."
    if "image" in field_lower or "photo" in field_lower:
        return f"Upload high-resolution photography showcasing {product_title} from multiple angles on a clean background."
    if "title" in field_lower:
        return f"Refine the title to clearly and uniquely identify {product_title}."
    return f"Review and improve {field} based on verified product information."


def _parse_gemini_json(text: str) -> list[dict[str, Any]] | None:
    """Extract and parse a JSON array from model output."""
    if not text:
        return None
    # Strip markdown code blocks
    cleaned = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.MULTILINE)
    cleaned = re.sub(r"\s*```$", "", cleaned.strip(), flags=re.MULTILINE)

    match = re.search(r"\[\s*\{.*\}\s*\]", cleaned, re.DOTALL)
    candidate = match.group(0) if match else cleaned

    try:
        data = json.loads(candidate)
        if isinstance(data, list):
            return data
    except Exception:
        pass
    return None


async def get_individual_product_recommendations(
    product: dict[str, Any],
    confirmed_issues: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Ask Gemini for improvement recommendations on confirmed issues of one product.

    Returns a list of dicts:
    [{"field": ..., "current_problem": ..., "recommended_improvement": ...}]
    """
    if not confirmed_issues:
        return []

    title = product.get("title") or "the product"
    vendor = product.get("vendor") or ""
    product_type = product.get("productType") or ""

    issues_text = "\n".join(
        f"- Field: {issue.get('display_name', issue.get('field'))} | "
        f"Problem: {issue.get('issue_description')} | "
        f"Current Value/Hint: {issue.get('value', 'None')}"
        for issue in confirmed_issues
    )

    prompt = f"""You are a Shopify commerce readiness specialist.
The following product was deterministically audited by Python and has confirmed catalog issues.
Generate actionable, specific improvement recommendations ONLY for the confirmed issues listed below.

Product Name: {title}
Vendor: {vendor or 'Not specified'}
Product Type: {product_type or 'Not specified'}

Confirmed Issues:
{issues_text}

Rules:
1. Provide recommendations ONLY for the confirmed issues listed above. Do not invent other issues.
2. Be specific to this product ({title}). Avoid generic filler phrases.
3. Keep each recommendation practical, factual, and customer-focused.
4. Return a valid JSON array of objects with the exact schema:
[
  {{
    "field": "<field name, e.g. Description, SEO, Tags, Images>",
    "current_problem": "<brief description of the problem>",
    "recommended_improvement": "<specific actionable recommendation>"
  }}
]
Return ONLY the JSON array inside a ```json ... ``` code block.
"""

    try:
        raw_response = await generate_gemini_text(prompt)
        parsed = _parse_gemini_json(raw_response)
        if parsed and isinstance(parsed, list) and len(parsed) > 0:
            results = []
            for item in parsed:
                if isinstance(item, dict) and "field" in item:
                    results.append({
                        "field": str(item.get("field", "")),
                        "current_problem": str(item.get("current_problem", "")),
                        "recommended_improvement": str(item.get("recommended_improvement", "")),
                    })
            if results:
                return results
    except Exception as exc:
        logger.warning(
            "Gemini recommendations failed for product %s; using deterministic fallback: %s",
            title,
            exc,
        )

    # Deterministic fallback if Gemini is offline, rate-limited, or failed
    fallback = []
    for issue in confirmed_issues:
        field_name = issue.get("display_name", issue.get("field", ""))
        problem = issue.get("issue_description", "")
        action = issue.get("action")
        fallback.append({
            "field": field_name,
            "current_problem": problem,
            "recommended_improvement": _deterministic_fallback_recommendation(
                title,
                field_name,
                problem,
                action,
            ),
        })
    return fallback


async def get_bulk_recommendations(
    audited_products: list[dict[str, Any]],
    batch_size: int = 10,
) -> list[dict[str, str]]:
    """Generate recommendations for all confirmed issues across incomplete products.

    Handles products in batches of up to 10 to respect token limits.
    Returns:
    [
      {
        "product": product_title,
        "field": field_name,
        "current_problem": problem,
        "recommended_improvement": recommendation
      }
    ]
    """
    incomplete_products = [
        p for p in audited_products
        if p and p.get("confirmed_issues") and len(p["confirmed_issues"]) > 0
    ]

    if not incomplete_products:
        return []

    all_recommendations: list[dict[str, str]] = []

    for i in range(0, len(incomplete_products), batch_size):
        batch = incomplete_products[i : i + batch_size]
        items_description = []
        for p in batch:
            p_title = p.get("product_title", "Product")
            for issue in p.get("confirmed_issues", []):
                items_description.append(
                    f"- Product: \"{p_title}\" | Field: {issue.get('display_name', issue.get('field'))} | "
                    f"Problem: {issue.get('issue_description')} | Suggested Action: {issue.get('action')}"
                )

        if not items_description:
            continue

        prompt = f"""You are a Shopify catalog readiness assistant.
Python has audited these incomplete products and identified confirmed issues.
Provide concise, high-impact recommendations for each item.

Confirmed Items:
{chr(10).join(items_description)}

Rules:
1. Cover every listed item.
2. Recommend improvements ONLY for the confirmed issues. Do not invent products or fields.
3. Be specific to each product.
4. Return a valid JSON array of objects:
[
  {{
    "product": "<Product Name>",
    "field": "<Field Name>",
    "current_problem": "<Current Problem>",
    "recommended_improvement": "<Actionable Recommended Improvement>"
  }}
]
Return ONLY the JSON array inside a ```json ... ``` block.
"""

        batch_results: list[dict[str, str]] = []
        try:
            raw = await generate_gemini_text(prompt)
            parsed = _parse_gemini_json(raw)
            if parsed and isinstance(parsed, list) and len(parsed) > 0:
                for item in parsed:
                    if isinstance(item, dict) and "product" in item and "field" in item:
                        batch_results.append({
                            "product": str(item.get("product", "")),
                            "field": str(item.get("field", "")),
                            "current_problem": str(item.get("current_problem", "")),
                            "recommended_improvement": str(item.get("recommended_improvement", "")),
                        })
        except Exception as exc:
            logger.warning("Bulk Gemini recommendation batch failed; using fallback: %s", exc)

        if batch_results:
            all_recommendations.extend(batch_results)
        else:
            # Fallback for this batch
            for p in batch:
                p_title = p.get("product_title", "Product")
                for issue in p.get("confirmed_issues", []):
                    field_name = issue.get("display_name", issue.get("field", ""))
                    prob = issue.get("issue_description", "")
                    act = issue.get("action")
                    all_recommendations.append({
                        "product": p_title,
                        "field": field_name,
                        "current_problem": prob,
                        "recommended_improvement": _deterministic_fallback_recommendation(
                            p_title,
                            field_name,
                            prob,
                            act,
                        ),
                    })

    return all_recommendations
