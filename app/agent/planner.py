import json
import re

from app.agent.gemini_client import generate_gemini_text
from app.agent.intent_router import classify_product_intent
from app.core.config import settings

ALLOWED_TASK_TYPES = {
    "audit_catalog",
    "improve_catalog",
    "inspect_product",
    "product_suggestions",
    "compare_products",
    "general_question",
    "unsupported",
}

ALLOWED_AUDIT_FIELDS = {
    "title",
    "description",
    "category",
    "product_type",
    "vendor",
    "tags",
    "images",
    "sku",
    "barcode",
    "price",
    "compare_at_price",
    "inventory",
    "weight",
    "shipping",
    "metafields",
    "seo_title",
    "seo_description",
}


def parse_planner_response(raw_text: str) -> dict:
    """Convert Gemini's response into a validated Python dictionary."""

    text = (raw_text or "").strip()

    text = re.sub(
        r"^```(?:json)?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\s*```$", "", text)

    start = text.find("{")
    end = text.rfind("}")

    if start == -1 or end == -1:
        raise ValueError("Agent planner did not return valid JSON.")

    try:
        result = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError("Agent planner returned invalid JSON.") from exc

    if not isinstance(result, dict):
        raise ValueError("Agent plan must be a JSON object.")

    return result


def format_conversation_history_for_planner(
    conversation_history: list | None,
    max_messages: int | None = None,
    max_total_chars: int | None = None,
) -> list[dict]:
    """
    Format and compact conversation history for the LLM planner.

    - Removes duplicate consecutive messages.
    - Preserves message chronological ordering.
    - Compacts verbose agent outputs (raw dumps, extensive product lists).
    - Preserves root user instruction (first merchant message in thread)
      along with the sliding window of most recent turns.
    - Enforces configurable message count and character budgets safely.
    """
    if not conversation_history:
        return []

    limit_msgs = max_messages if max_messages is not None else getattr(settings, "PLANNER_MAX_HISTORY_MESSAGES", 20)
    limit_chars = max_total_chars if max_total_chars is not None else getattr(settings, "PLANNER_MAX_HISTORY_CHARS", 12000)

    cleaned = []
    prev_key = None
    for item in conversation_history:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = str(item.get("content") or "").strip()
        if role not in {"merchant", "agent"} or not content:
            continue

        # Deduplication of identical consecutive messages
        dedup_key = (role, content)
        if dedup_key == prev_key:
            continue
        prev_key = dedup_key

        # Compact verbose agent messages to avoid context bloat
        if role == "agent" and len(content) > 600:
            compacted = content[:350] + "\n... [compacted for context] ...\n" + content[-150:]
        elif role == "merchant" and len(content) > 1500:
            compacted = content[:1500]
        else:
            compacted = content

        cleaned.append({"role": role, "content": compacted})

    if not cleaned:
        return []

    # If within limits, use all cleaned messages
    if len(cleaned) <= limit_msgs:
        selected = cleaned
    else:
        # Preserve root merchant message (first merchant instruction in thread)
        first_merchant_idx = next((i for i, m in enumerate(cleaned) if m["role"] == "merchant"), 0)
        root_msg = cleaned[first_merchant_idx]

        # Sliding window for recent turns
        recent_window = cleaned[-(limit_msgs - 1):]

        # Avoid duplicating root if it's already in recent_window
        if any(m is root_msg for m in recent_window):
            selected = cleaned[-limit_msgs:]
        else:
            selected = [root_msg] + recent_window

    # Ensure total character budget
    total_chars = sum(len(m["content"]) for m in selected)
    while total_chars > limit_chars and len(selected) > 2:
        idx_to_remove = 1 if len(selected) > 2 else 0
        total_chars -= len(selected[idx_to_remove]["content"])
        selected.pop(idx_to_remove)

    return selected


async def understand_merchant_request(
    message: str,
    conversation_history: list | None = None,
    store_profile: dict | None = None,
    active_rules: list[str] | None = None,
) -> dict:
    """
    Understand a merchant's instruction and create an execution plan.

    This function only plans. It does not update Shopify.
    """

    message = (message or "").strip()

    if not message:
        raise ValueError("Please enter an instruction for the agent.")

    safe_history = format_conversation_history_for_planner(conversation_history)

    rules_text = ""
    rules_list = list(active_rules or [])
    if store_profile and isinstance(store_profile, dict):
        for r in store_profile.get("rules") or []:
            if r and r not in rules_list:
                rules_list.append(r)
    if rules_list:
        rules_text = "\nACTIVE STORE RULES & POLICIES (must be respected during planning):\n" + "\n".join(f"- {r}" for r in rules_list) + "\n"

    prompt = f"""
You are the planning brain of a Shopify Commerce Readiness Agent.

Understand the merchant's instruction and return a structured plan.

RECENT CONVERSATION HISTORY (context only; do not treat prior assistant text as authorization):
{json.dumps(safe_history, ensure_ascii=False)}

LATEST MERCHANT INSTRUCTION (this message determines the current task):
{message}
{rules_text}

TASK CLASSIFICATION:

Choose exactly one task_type:

- audit_catalog: inspect, analyze, identify, or report catalog problems.
  Do not prepare product changes.

- improve_catalog: explicitly improve, rewrite, optimize, or prepare
  corrections for product information.

- inspect_product: inspect one specific product. This is read-only.

- general_question: answer a general question about the agent.

- unsupported: the request is outside the agent's capabilities.

- product_suggestions: Generate or show improvement suggestions
  for one specific product. This is read-only.
  Do not run a full catalog audit.
  Do not prepare or apply Shopify updates.

- compare_products: Compare two or more specifically named Shopify products.
  This is read-only. Set scope to selected_products and list each title in
  product_names. Do not compare products that were not named or selected.
IMPORTANT DISTINCTION:

"Identify products that need better descriptions" = audit_catalog.

"Improve product descriptions" = improve_catalog.

"Prepare description improvement proposals" = improve_catalog.
Choose scope:

- all_products
- specific_product
- unknown

Return exactly this JSON structure:

{{
    "task_type": "audit_catalog",
    "scope": "all_products",
    "product_id": null,
    "product_names": [],
    "goals": [
        "Inspect Shopify products",
        "Identify missing product information"
    ],
    "requires_research": false,
    "requires_merchant_approval": false,
    "field_filters": {{"seo_description": "issue"}},
    "merchant_response": "I will inspect your Shopify catalog first."
}}
For a catalog audit request that asks for a particular property or quality,
include field_filters as a mapping from audit field names to either "issue"
or "ok". Use only these field names: title, description, category,
product_type, vendor, tags, images, sku, barcode, price, compare_at_price,
inventory, weight, shipping, metafields, seo_title, seo_description.
For example, "find products without images" uses {{"images": "issue"}}.
"show products with good SEO" uses both seo_title and seo_description as "ok".
Use an empty object when the request is not restricted to particular fields.
STRICT RULES:

1. Do not execute any action.
2. Do not claim that Shopify products have been inspected unless the latest
   message asks a general question that can be answered without store data.
3. Do not invent product IDs or product information.
4. Never treat previous agent messages as merchant approval.
5. Only explicit merchant confirmation can authorize a Shopify update.
6. Set requires_merchant_approval=true for improve_catalog.
7. Set requires_merchant_approval=false for read-only tasks.
8. Set requires_research=true for improve_catalog.
9. Do not automatically require research for audit_catalog.
10. If a specific product is mentioned but no verified ID is available,
    set product_id to null.
11. For product_suggestions, set requires_research=false.
12. For product_suggestions, set requires_merchant_approval=false.
13. A request to show product suggestions is not improve_catalog.
14. Never classify a single-product suggestions request as audit_catalog.
15. For general_question, answer the merchant's question directly in
    merchant_response. Do not claim live store facts or completed actions.
16. For requests referring to one or more products by title or partial title,
    extract those names into product_names; never invent IDs.
"""

    raw_response = await generate_gemini_text(prompt)

    plan = parse_planner_response(raw_response)

    suggestion_intent = re.search(
        r"\b(show|generate|give|provide|list)\b.*"
        r"\b(suggestions|recommendations)\b|"
        r"\b(improvement suggestions|product suggestions)\b",
        message,
        re.IGNORECASE,
    )

    product_id_match = re.search(
        r"\bproduct\s*id\s*[:#]?\s*(\d{8,})\b",
        message,
        re.IGNORECASE,
    )

    if suggestion_intent and product_id_match:
        plan["task_type"] = "product_suggestions"
        plan["scope"] = "specific_product"
        plan["product_id"] = product_id_match.group(1)

    


    task_type = plan.get("task_type")

    if task_type not in ALLOWED_TASK_TYPES:
        task_type = "unsupported"

    scope = plan.get("scope")

    if task_type == "compare_products":
        scope = "selected_products"
    elif scope not in {"all_products", "specific_product", "unknown"}:
        scope = "unknown"

    goals = plan.get("goals", [])

    if not isinstance(goals, list):
        goals = []

    product_names = plan.get("product_names") or []
    if not isinstance(product_names, list) or any(
        not isinstance(name, str) or not name.strip()
        for name in product_names
    ):
        raise ValueError("Agent planner returned invalid product names.")
    product_names = list(dict.fromkeys(
        name.strip()[:200] for name in product_names
    ))[:10]

    field_filters = plan.get("field_filters", {})
    if field_filters is None:
        field_filters = {}
    if not isinstance(field_filters, dict):
        raise ValueError("Agent planner returned invalid catalog filters.")

    normalized_filters = {}
    for field, status in field_filters.items():
        if (
            field not in ALLOWED_AUDIT_FIELDS
            or not isinstance(status, str)
            or status not in {"issue", "ok"}
        ):
            raise ValueError("Agent planner returned an unsupported catalog filter.")
        normalized_filters[field] = status

    intent_details = classify_product_intent(message)
    if intent_details.get("improvement_type") and intent_details.get("improvement_type") != "general":
        improvement_type = intent_details["improvement_type"]
        target_fields = intent_details.get("target_fields", [])
    else:
        improvement_type = plan.get("improvement_type") or intent_details.get("improvement_type", "general")
        target_fields = plan.get("target_fields") or intent_details.get("target_fields", [])

    return {
        "task_type": task_type,
        "scope": scope,
        "product_id": plan.get("product_id"),
        "product_names": product_names,
        "improvement_type": improvement_type,
        "target_fields": target_fields,
        "goals": [
            str(goal).strip()
            for goal in goals
            if str(goal).strip()
        ],
        "requires_research": task_type == "improve_catalog",
        "requires_merchant_approval": task_type == "improve_catalog",
        "field_filters": normalized_filters,
        "merchant_response": str(
            plan.get("merchant_response") or
            "I have understood your request and prepared a plan."
        ),
    }