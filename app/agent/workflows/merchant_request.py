"""Route a new merchant message into the appropriate task workflow."""

import json
import re

from app.agent.workflows.product_selection import (
    referenced_selected_candidate,
)
from app.agent.workflows.task_execution import (
    execute_planned_task,
)
from app.agent.workflows.shopify_change_response import format_proposal_status
from app.shopify.client import ShopifyProductSearchError


def _needs_filtered_audit_plan(message: str) -> bool:
    value = (message or "").casefold()
    asks_for_condition = re.search(
        r"\b(without|missing|incomplete|weak|poor|good|complete|has|have)\b",
        value,
    )
    mentions_audit_field = re.search(
        r"\b(images?|photos?|descriptions?|seo|titles?|tags|skus?|"
        r"barcodes?|prices?|inventory|weight|metafields?|vendor|category)\b",
        value,
    )
    return bool(asks_for_condition and mentions_audit_field)


def _has_explicit_product_target(message: str) -> bool:
    value = message or ""
    generic_targets = (
        r"me|my|all|these|those|selected|this|that|same|first|second|third|"
        r"next|remaining|above|products?|items?|catalog|images?|photos?|"
        r"descriptions?|details?|seo|readiness|suggestions?|missing|"
        r"improvements?|issues?"
    )
    return bool(re.search(
        rf"\b(?:for|about|on|of)\s+(?:the\s+)?(?!(?:{generic_targets})\b)[a-z0-9]",
        value,
        re.IGNORECASE,
    ) or re.search(
        rf"\bproduct\s+(?!(?:{generic_targets})\b)[a-z0-9]",
        value,
        re.IGNORECASE,
    ))


def _normalize_product_reference(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").casefold()).strip()

def _product_search_text(message: str) -> str:
    """Remove request wording while preserving the product title."""
    value = (message or "").casefold()

    value = re.sub(
        r"\b(give me|show me|find|search for|look up|"
        r"suggestions?|suggetions?|suggetion|recommendations?|ideas|"
        r"please|products?|items?|of|for|about)\b",
        " ",
        value,
    )

    return re.sub(r"\s+", " ", value).strip()
    
def _product_title_is_mentioned(message: str, title: str) -> bool:
    message_words = _normalize_product_reference(message).split()
    title_words = _normalize_product_reference(title).split()
    if not message_words or not title_words:
        return False
    if " ".join(title_words) in " ".join(message_words):
        return True
    if " ".join(message_words) in " ".join(title_words):
        return True
    return any(
        " ".join(title_words[index:index + width]) in " ".join(message_words)
        for width in range(2, len(title_words))
        for index in range(len(title_words) - width + 1)
    )


def _is_bare_product_reference(message: str) -> bool:
    normalized = _normalize_product_reference(message)
    words = normalized.split()
    if not words or normalized.isdigit():
        return False
    conversational_phrase = re.fullmatch(
        r"(?:thank you|thanks(?: a lot)?|hello(?: there)?|hi|hey|"
        r"yes|no|ok|okay|sure|good morning|good afternoon|good evening)",
        normalized,
    )
    conversational_sentence = re.match(
        r"^(?:i|we|you|they)\s+(?:am|are|can|could|do|have|need|"
        r"want|would|will|love|like)\b|"
        r"^(?:thanks|thank|please|how|what|where|why)\b",
        normalized,
    )
    return bool(
        1 <= len(words) <= 8
        and not conversational_phrase
        and not conversational_sentence
    )


def _is_read_only_product_details_lookup(message: str) -> bool:
    value = (message or "").casefold()
    asks_to_find_or_show = re.search(
        r"\b(find|search|show|display|list)\b",
        value,
    )
    asks_for_product_details = re.search(
        r"\b(product\s+id|title|description|product\s+type|tags?|"
        r"images?|seo|details?)\b",
        value,
    )
    non_mutating_value = re.sub(
        r"\b(?:do not|don't|never)\s+(?:change|update|edit|modify)\b",
        " ",
        value,
    )
    avoids_change_request = not re.search(
        r"\b(improve|rewrite|optimi[sz]e|update|change|edit|modify|"
        r"proposal|suggestions?)\b",
        non_mutating_value,
    )
    return bool(asks_to_find_or_show and asks_for_product_details and avoids_change_request)


def _proposal_context_from_history(message: str, tasks: list[dict]):
    normalized_message = re.sub(
        r"[^a-z0-9]+",
        " ",
        (message or "").casefold(),
    ).strip()
    candidates = []
    seen = set()

    for task in tasks:
        result = task.get("result") or {}
        proposals = list(result.get("proposals") or [])
        current_proposal_id = result.get("current_proposal_id")
        if current_proposal_id and not any(
            item.get("proposal_id") == current_proposal_id
            for item in proposals
            if isinstance(item, dict)
        ):
            proposals.append({
                "proposal_id": current_proposal_id,
                "product_id": result.get("current_product_id"),
                "product_title": result.get("current_product_title"),
            })

        for proposal in reversed(proposals):
            if not isinstance(proposal, dict):
                continue
            proposal_id = proposal.get("proposal_id")
            if not proposal_id or str(proposal_id) in seen:
                continue
            seen.add(str(proposal_id))
            title = (
                proposal.get("product_title")
                or result.get("current_product_title")
                or ""
            )
            normalized_title = re.sub(
                r"[^a-z0-9]+",
                " ",
                str(title).casefold(),
            ).strip()
            candidates.append({
                **proposal,
                "proposal_id": str(proposal_id),
                "product_title": title,
                "task_id": str(task.get("_id")),
                "normalized_title": normalized_title,
            })

    matching = [
        item for item in candidates
        if item["normalized_title"]
        and item["normalized_title"] in normalized_message
    ]
    if matching:
        return matching[0], None
    if len(candidates) == 1:
        return candidates[0], None
    if not candidates:
        return None, (
            "I could not find a saved proposal in this conversation. "
            "I have not created a new proposal or changed Shopify."
        )
    return None, (
        "I found multiple saved proposals in this conversation. "
        "Please include the product title so I can check the correct proposal."
    )


def _proposal_contexts_from_history(message: str, tasks: list[dict]):
    normalized_message = re.sub(
        r"[^a-z0-9]+",
        " ",
        (message or "").casefold(),
    ).strip()
    explicit_product_id = re.search(
        r"\b(?:shopify\s+)?product\s*id\s*[:#]?\s*(?:gid://shopify/product/)?(\d{6,})\b",
        message or "",
        re.IGNORECASE,
    )
    requested_product_id = (
        explicit_product_id.group(1) if explicit_product_id else None
    )
    candidates = []
    seen = set()

    for task in tasks:
        result = task.get("result") or {}
        proposals = list(result.get("proposals") or [])
        current_proposal_id = result.get("current_proposal_id")
        if current_proposal_id and not any(
            isinstance(item, dict)
            and item.get("proposal_id") == current_proposal_id
            for item in proposals
        ):
            proposals.append({
                "proposal_id": current_proposal_id,
                "product_id": result.get("current_product_id"),
                "product_title": result.get("current_product_title"),
                "approval_status": result.get("approval_status"),
            })

        for item in reversed(proposals):
            if not isinstance(item, dict):
                continue
            proposal_id = item.get("proposal_id")
            if not proposal_id or str(proposal_id) in seen:
                continue
            seen.add(str(proposal_id))
            title = (
                item.get("product_title")
                or result.get("current_product_title")
                or ""
            )
            normalized_title = re.sub(
                r"[^a-z0-9]+",
                " ",
                str(title).casefold(),
            ).strip()
            candidates.append({
                **item,
                "proposal_id": str(proposal_id),
                "product_id": (
                    item.get("product_id")
                    or result.get("current_product_id")
                ),
                "product_title": title,
                "task_id": str(task.get("_id")),
                "normalized_title": normalized_title,
            })

    if requested_product_id:
        candidates = [
            item for item in candidates
            if str(item.get("product_id", "")).rstrip("/").split("/")[-1]
            == requested_product_id
        ]

    title_matches = [
        item for item in candidates
        if item["normalized_title"]
        and item["normalized_title"] in normalized_message
    ]
    if title_matches:
        product_ids = {item.get("product_id") for item in title_matches}
        if len(product_ids) == 1:
            return title_matches, None
        return [], (
            "I found proposals for multiple products with that title. "
            "Please identify the product by its Shopify product ID."
        )

    product_ids = {item.get("product_id") for item in candidates}
    if len(product_ids) == 1 and candidates:
        return candidates, None
    if not candidates:
        return [], (
            "I could not find a saved proposal in this conversation. "
            "I will not create a new proposal."
        )
    return [], (
        "I found proposals for multiple products in this conversation. "
        "Please include the product title so I can show the correct proposal."
    )


def _format_saved_proposal_details(proposal: dict) -> str:
    title = proposal.get("product_title") or "the selected product"
    lines = [
        f"Saved proposal details for {title}:",
        f"Status: {proposal.get('approval_status', 'unknown')}.",
        f"Proposal ID: {proposal.get('proposal_id')}.",
        "Current values:\n" + json.dumps(
            proposal.get("current_values") or {},
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        "Proposed values:\n" + json.dumps(
            proposal.get("proposed_updates") or {},
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
    ]
    reasons = proposal.get("field_reasons") or {}
    if reasons:
        lines.append(
            "Reasons:\n" + json.dumps(
                reasons,
                ensure_ascii=False,
                indent=2,
                default=str,
            )
        )
    explanations = proposal.get("explanations") or []
    if explanations:
        lines.append(
            "Explanations:\n" + "\n".join(f"- {item}" for item in explanations)
        )
    return "\n".join(lines)


def _task_has_product_context(task: dict) -> bool:
    result = task.get("result") or {}
    plan = task.get("plan") or {}
    product = result.get("product") or {}
    return bool(
        result.get("current_product_id")
        or result.get("product_id")
        or result.get("product_details")
        or (isinstance(product, dict) and (
            product.get("product_id") or product.get("id")
        ))
        or plan.get("product_id")
        or plan.get("resolved_products")
        or result.get("description_candidates")
        or result.get("selected_products")
    )


def _latest_product_context_task(tasks: list[dict]) -> dict | None:
    return next(
        (
            task for task in tasks
            if isinstance(task, dict) and _task_has_product_context(task)
        ),
        None,
    )


def _task_product_ids(task: dict) -> set[str]:
    result = task.get("result") or {}
    plan = task.get("plan") or {}
    product = result.get("product") or result.get("product_details") or {}
    values = [
        result.get("current_product_id"),
        result.get("product_id"),
        product.get("product_id") if isinstance(product, dict) else None,
        product.get("id") if isinstance(product, dict) else None,
        plan.get("product_id"),
        *(
            item.get("product_id")
            for item in (result.get("proposals") or [])
            if isinstance(item, dict)
        ),
        *(
            item.get("product_id")
            for item in (result.get("description_candidates") or [])
            if isinstance(item, dict)
        ),
        *(plan.get("selected_product_ids") or []),
    ]
    return {
        str(value).rstrip("/").split("/")[-1]
        for value in values
        if value
    }


def _task_has_stored_evidence(task: dict) -> bool:
    result = task.get("result") or {}
    return bool(
        result.get("evidence")
        or result.get("research")
        or any(
            isinstance(item, dict)
            and (item.get("evidence") or item.get("research"))
            for item in (result.get("proposals") or [])
        )
    )


async def run_merchant_request(
    message: str,
    conversation_id: str | None = None,
    *,
    validate_conversation_fn,
    classify_message_fn,
    save_message_fn,
    create_conversation_fn,
    extract_product_limit_fn,
    answer_catalog_suggestions_fn,
    is_selected_products_proposal_request_fn,
    get_latest_task_fn,
    get_conversation_tasks_fn,
    get_proposal_status_fn,
    get_proposal_details_fn,
    selected_candidates_from_suggestion_task_fn,
    start_selected_products_proposal_workflow_fn,
    get_active_task_fn,
    task_result_fn,
    handle_active_task_fn,
    get_conversation_messages_fn,
    understand_merchant_request_fn,
    normalize_message_fn,
    create_task_fn,
    supersede_stale_research_task_fn,
    update_task_fn,
    audit_catalog_tool_fn,
    prioritize_description_products_fn,
    inspect_product_tool_fn,
    get_suggestions_tool_fn,
    search_products_by_name_fn,
    transition_task_fn,
    create_shopify_facts_proposal_fn,
):
    """
    Coordinate the Shopify Commerce Readiness Agent.
    """

    # --------------------------------------------------
    # 1. Resolve persistent conversation
    # --------------------------------------------------

    if conversation_id:
        validate_conversation_fn(conversation_id)
    else:
        conversation_id = create_conversation_fn()

    # --------------------------------------------------
    # 2. Handle deterministic conversational intents first
    # --------------------------------------------------

    intent = classify_message_fn(message)
    if intent == "greeting":
        save_message_fn(None, "merchant", message, conversation_id=conversation_id)
        reply = "Hello! I can audit your Shopify catalog, inspect a product, identify missing product information, research verified improvements, and prepare proposals. I will always ask before changing a product. What would you like me to check?"
        save_message_fn(None, "agent", reply, conversation_id=conversation_id)
        return {"task_id": None, "conversation_id": conversation_id, "status": "completed", "result": {"task_type": "greeting", "message": reply, "shopify_updated": False}}

    active_task = get_active_task_fn(conversation_id)
    selection_reply_is_valid = False
    if active_task and active_task.get("status") == "awaiting_product_selection":
        selection_result = task_result_fn(active_task)
        selection_reply_is_valid, _ = referenced_selected_candidate(
            message,
            selection_result.get("description_candidates") or [],
        )

    explicit_product_match = None
    explicit_product_matches = []
    is_comparison_request = bool(re.search(
        r"\b(compare|versus|vs\.?)\b",
        message,
        re.IGNORECASE,
    ))
    has_product_id = bool(re.search(
        r"(?:\bgid://shopify/product/|"
        r"\b(?:(?:shopify\s+)?product\s+|numeric\s+)?id\s*[:#]?\s*)"
        r"(\d{6,})\b",
        message,
        re.IGNORECASE,
    ) or re.fullmatch(r"\s*\d{6,}\s*", message or ""))
    bare_product_reference = (
        intent is None and _is_bare_product_reference(message)
    )
    proposal_lookup_intents = {
        "proposal_status_question",
        "proposal_detail_question",
        "proposal_approval",
        "proposal_rejection",
    }
    if intent not in proposal_lookup_intents and not (
        selection_reply_is_valid and intent is None
    ) and (
       intent == "product_request"
        or (
            intent == "catalog_suggestions"
            and _has_explicit_product_target(message)
        )
    
    ):
        try:
            mentioned_products = await search_products_by_name_fn(
                [],
                message=message,
            )
        except ShopifyProductSearchError as exc:
            reply = (
                "Shopify product lookup failed before a search result could "
                "be confirmed. No product was selected and no changes were made."
            )
            if exc.error_type == "authentication":
                reply = (
                    "Shopify authentication failed during product lookup. "
                    "Please check the store connection and try again. "
                    "No product was selected and no changes were made."
                )
            elif exc.error_type == "permissions":
                reply = (
                    "Shopify denied product lookup because the app is missing "
                    "required product permissions. No product was selected "
                    "and no changes were made."
                )
            elif exc.error_type == "pagination":
                reply = (
                    "Shopify product search did not finish paginating, so I "
                    "could not confirm a complete result. No product was "
                    "selected and no changes were made."
                )
            elif exc.error_type == "matching":
                reply = (
                    "I could not safely match Shopify's product search results "
                    "to the requested title. No product was selected and no "
                    "changes were made."
                )
            elif exc.graphql_errors:
                reply = (
                    "Shopify returned GraphQL errors during product lookup. "
                    "No product was selected and no changes were made."
                )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "product_lookup_failed",
                "result": {
                    "message": reply,
                    "lookup_status": "failed",
                    "lookup_error_type": exc.error_type,
                    "graphql_errors": exc.graphql_errors,
                    "shopify_updated": False,
                },
            }
        if any(
            isinstance(item, dict)
            and item.get("lookup_status") == "query_unavailable"
            for item in mentioned_products
        ):
            reply = (
                "I could not identify a product title to search in Shopify. "
                "Please include the product's exact or partial title. "
                "No product was selected and no changes were made."
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "product_name_required",
                "result": {
                    "message": reply,
                    "lookup_status": "query_unavailable",
                    "shopify_updated": False,
                },
            }
        if intent is None:
            mentioned_products = [
                item for item in mentioned_products
                if (
                    isinstance(item, dict)
                    and (
                        item.get("ambiguous")
                        and any(
                            _product_title_is_mentioned(
                                message,
                                candidate.get("product_title", ""),
                            )
                            for candidate in item.get("matches", [])
                        )
                        or item.get("product_id")
                        and _product_title_is_mentioned(
                            message,
                            item.get("product_title", ""),
                        )
                        or item.get("not_found")
                    )
                )
            ]
        ambiguous_matches = [
            item for item in mentioned_products
            if isinstance(item, dict) and item.get("ambiguous")
        ]
        if ambiguous_matches:
            choices = [
                candidate
                for match in ambiguous_matches
                for candidate in match.get("matches", [])
            ]
            reply = (
                "I found multiple Shopify products matching that title. "
                "Please choose the correct Shopify product ID:\n"
                + "\n".join(
                    f"- {item.get('product_title')} — numeric ID "
                    f"{item.get('numeric_product_id')}; Shopify GID "
                    f"{item.get('product_gid') or item.get('product_id')}"
                    for item in choices
                )
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "needs_product_id",
                "result": {
                    "task_type": "product_selection",
                    "message": reply,
                    "description_candidates": choices,
                    "shopify_updated": False,
                },
            }
        explicit_matches = [
            item for item in mentioned_products
            if isinstance(item, dict) and item.get("product_id")
        ]
        explicit_product_matches = explicit_matches
        if len(explicit_matches) == 1:
            explicit_product_match = explicit_matches[0]
        elif has_product_id and any(
            isinstance(item, dict) and item.get("not_found")
            for item in mentioned_products
        ):
            reply = (
                "Shopify returned zero matching products for one or more "
                "requested product IDs. No other product was selected."
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "product_not_found",
                "result": {"message": reply, "shopify_updated": False},
            }
        elif not is_comparison_request and (
            _has_explicit_product_target(message)
            or bare_product_reference
            or (
                intent == "product_request"
                and any(
                    isinstance(item, dict) and item.get("not_found")
                    for item in mentioned_products
                )
            )
        ):
            no_matches = next(
                (
                    item for item in mentioned_products
                    if isinstance(item, dict)
                    and item.get("lookup_status") == "zero_matches"
                ),
                None,
            )
            searched_title = (
                no_matches.get("requested_name")
                if no_matches
                else "the requested product"
            )
            reply = (
                f"Shopify returned zero matching products for '{searched_title}'. "
                "No other product was selected."
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "product_not_found",
                "result": {
                    "message": reply,
                    "shopify_updated": False,
                },
            }
        elif intent == "catalog_suggestions":
            return await answer_catalog_suggestions_fn(
                message,
                conversation_id,
                requested_limit=extract_product_limit_fn(message, default=5),
            )

    if (
        intent == "new_proposal_request"
        and not is_selected_products_proposal_request_fn(message)
        and not explicit_product_match
        and not has_product_id
    ):
        historical_tasks = get_conversation_tasks_fn(
            conversation_id,
            limit=100,
        )
        contexts, context_error = _proposal_contexts_from_history(
            message,
            historical_tasks,
        )
        product_ids = {
            item.get("product_id")
            for item in contexts
            if item.get("product_id")
        }
        if not contexts or len(product_ids) != 1:
            reply = context_error or (
                "I found multiple products in this conversation. Please "
                "specify which product should get a new proposal."
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "needs_product_selection",
                "result": {
                    "task_type": "new_proposal",
                    "message": reply,
                    "shopify_updated": False,
                },
            }

        selected_context = contexts[0]
        product_id = next(iter(product_ids))
        product_title = selected_context.get("product_title")
        plan = {
            "task_type": "improve_catalog",
            "scope": "specific_product",
            "product_id": product_id,
            "product_names": [product_title] if product_title else [],
            "context_product_title": product_title,
            "creates_new_proposal": True,
            "replaces_proposal_id": None,
            "goals": ["Create a new proposal using current Shopify product data"],
            "requires_research": False,
            "requires_merchant_approval": True,
        }
        task_id = create_task_fn(
            message,
            plan,
            conversation_id=conversation_id,
        )
        supersede_stale_research_task_fn(conversation_id, task_id)
        save_message_fn(
            task_id,
            "merchant",
            message,
            conversation_id=conversation_id,
        )
        return await execute_planned_task(
            message,
            conversation_id,
            plan,
            task_id,
            update_task_fn=update_task_fn,
            audit_catalog_tool_fn=audit_catalog_tool_fn,
            prioritize_description_products_fn=prioritize_description_products_fn,
            extract_product_limit_fn=extract_product_limit_fn,
            inspect_product_tool_fn=inspect_product_tool_fn,
            get_suggestions_tool_fn=get_suggestions_tool_fn,
            save_message_fn=save_message_fn,
            create_shopify_facts_proposal_fn=create_shopify_facts_proposal_fn,
        )

    if intent == "proposal_detail_question":
        historical_tasks = get_conversation_tasks_fn(
            conversation_id,
            limit=100,
        )
        contexts, context_error = _proposal_contexts_from_history(
            message,
            historical_tasks,
        )
        if not contexts:
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", context_error, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "proposal_not_found",
                "result": {
                    "task_type": "proposal_details",
                    "message": context_error,
                    "shopify_updated": False,
                },
            }

        product_ids = {item.get("product_id") for item in contexts}
        product_id = next(iter(product_ids)) if len(product_ids) == 1 else None
        detail_result = get_proposal_details_fn(
            [item["proposal_id"] for item in contexts],
            product_id=product_id,
            prefer_rejected=bool(
                re.search(r"\breject(?:ed|ion)?\b", message.casefold())
            ),
        )
        proposal = detail_result.get("proposal")
        if not proposal:
            reply = detail_result.get(
                "message",
                "I could not retrieve the saved proposal details.",
            )
            selected_task_id = contexts[0].get("task_id")
            save_message_fn(
                selected_task_id,
                "merchant",
                message,
                conversation_id=conversation_id,
            )
            save_message_fn(
                selected_task_id,
                "agent",
                reply,
                conversation_id=conversation_id,
            )
            return {
                "task_id": selected_task_id,
                "conversation_id": conversation_id,
                "status": "proposal_ambiguous" if detail_result.get("ambiguous") else "proposal_not_found",
                "result": {
                    "task_type": "proposal_details",
                    "message": reply,
                    "shopify_updated": False,
                },
            }

        reply = _format_saved_proposal_details(proposal)
        selected_context = next(
            (
                item for item in contexts
                if item["proposal_id"] == proposal["proposal_id"]
            ),
            contexts[0],
        )
        task_id = selected_context.get("task_id")
        save_message_fn(
            task_id,
            "merchant",
            message,
            conversation_id=conversation_id,
        )
        save_message_fn(
            task_id,
            "agent",
            reply,
            conversation_id=conversation_id,
        )
        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": proposal["approval_status"],
            "result": {
                "task_type": "proposal_details",
                "message": reply,
                "proposal": proposal,
                "shopify_updated": False,
            },
        }

    if intent == "proposal_status_question":
        historical_tasks = get_conversation_tasks_fn(
            conversation_id,
            limit=100,
        )
        proposal_contexts, context_error = _proposal_contexts_from_history(
            message,
            historical_tasks,
        )
        if not proposal_contexts:
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", context_error, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "proposal_not_found",
                "result": {
                    "message": context_error,
                    "shopify_updated": False,
                },
            }

        saved_proposal_result = get_proposal_details_fn(
            [item["proposal_id"] for item in proposal_contexts],
            # Resolve the selected IDs against MongoDB, not task snapshots.
            # The saved record is authoritative for the product ID and status.
            product_id=None,
            prefer_rejected=bool(
                re.search(r"\breject(?:ed|ion)?\b", message.casefold())
            ),
        )
        saved_proposal = saved_proposal_result.get("proposal")
        if not saved_proposal:
            reply = saved_proposal_result.get(
                "message",
                "I could not retrieve a saved proposal record for that product.",
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": (
                    "proposal_ambiguous"
                    if saved_proposal_result.get("ambiguous")
                    else "proposal_not_found"
                ),
                "result": {
                    "task_type": "proposal_status",
                    "message": reply,
                    "shopify_updated": False,
                },
            }

        status_result = await get_proposal_status_fn(
            saved_proposal["proposal_id"]
        )
        reply = format_proposal_status(status_result)
        selected_context = next(
            (
                item for item in proposal_contexts
                if item["proposal_id"] == saved_proposal["proposal_id"]
            ),
            {},
        )
        task_id = selected_context.get("task_id") or saved_proposal.get("task_id")
        save_message_fn(
            task_id,
            "merchant",
            message,
            conversation_id=conversation_id,
        )
        save_message_fn(
            task_id,
            "agent",
            reply,
            conversation_id=conversation_id,
        )
        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": status_result.get(
                "proposal_status",
                status_result["approval_status"],
            ),
            "result": {
                "task_type": "proposal_status",
                **status_result,
                "shopify_updated": status_result["shopify_changes_applied"],
            },
        }

    # A proposal request referring to the products just suggested must reuse
    # those exact Shopify IDs and titles. Do this before active-task handling
    # and before the planner can independently select a different product.
    if is_selected_products_proposal_request_fn(message):
        latest_suggestion_task = get_latest_task_fn(conversation_id)
        selected_candidates = selected_candidates_from_suggestion_task_fn(
            latest_suggestion_task or {}
        )
        if selected_candidates:
            return await start_selected_products_proposal_workflow_fn(
                message,
                conversation_id,
                latest_suggestion_task,
                selected_candidates,
            )
        reply = (
            "I could not find a saved product selection in this conversation. "
            "Please request catalog suggestions first or name a Shopify product ID; "
            "I will not choose different products."
        )
        save_message_fn(None, "merchant", message, conversation_id=conversation_id)
        save_message_fn(None, "agent", reply, conversation_id=conversation_id)
        return {
            "task_id": None,
            "conversation_id": conversation_id,
            "status": "needs_selection",
            "result": {
                "task_type": "improve_catalog",
                "message": reply,
                "shopify_updated": False,
            },
        }

    explicit_product_id_in_message = re.search(
        r"\b(?:shopify\s+)?product\s*id\s*[:#]?\s*(?:gid://shopify/product/)?\d{6,}\b",
        message,
        re.IGNORECASE,
    )
    if intent == "active_context_question":
        history_tasks = get_conversation_tasks_fn(
            conversation_id,
            limit=100,
        )
        if explicit_product_match:
            requested_id = str(explicit_product_match["product_id"]).rstrip("/").split("/")[-1]
            active_task = next(
                (
                    task for task in history_tasks
                    if requested_id in _task_product_ids(task)
                    and _task_has_stored_evidence(task)
                ),
                None,
            )
        else:
            active_task = next(
                (
                    task for task in history_tasks
                    if _task_has_stored_evidence(task)
                ),
                active_task or get_latest_task_fn(conversation_id),
            )
        if not active_task:
            reply = (
                "There is no saved research or evidence in this conversation yet. "
                "I will not start research unless you first approve it."
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "completed",
                "result": {
                    "message": reply,
                    "shopify_updated": False,
                },
            }

    if not active_task and intent in {"status", "unsupported_mutation"}:
        latest_task = get_latest_task_fn(conversation_id)
        if intent == "status":
            status_text = (latest_task or {}).get("status", "no task has been started")
            latest_result = task_result_fn(latest_task or {})
            detail = latest_result.get("message")
            reply = f"Your latest task status is: {status_text.replace('_', ' ')}."
            if detail:
                reply += f" {detail}"
            return {
                "task_id": str(latest_task.get("_id")) if latest_task else None,
                "conversation_id": conversation_id,
                "status": status_text,
                "result": {**latest_result, "message": reply},
            }
        reply = "I can audit and recommend improvements, but I do not change prices, SKUs, barcodes or inventory. No task was started and no Shopify changes were made."
        return {"task_id": None, "conversation_id": conversation_id, "status": "unsupported", "result": {"message": reply, "shopify_updated": False}}

    if (
        active_task
        and active_task.get("status") == "awaiting_product_selection"
        and (
            selection_reply_is_valid
            or (
                not explicit_product_match
                and not has_product_id
                and not bare_product_reference
                and intent not in {
                    "product_request",
                    "catalog_suggestions",
                    "catalog_audit",
                }
                and not _has_explicit_product_target(message)
            )
        )
    ):
        selection_result = task_result_fn(active_task)
        candidates = selection_result.get("description_candidates") or []
        found, chosen = referenced_selected_candidate(
            message,
            candidates,
        )
        if not found or not chosen:
            choices = "\n".join(
                f"{index + 1}. {candidate.get('product_title')} "
                f"({candidate.get('product_id')})"
                for index, candidate in enumerate(candidates)
            )
            reply = (
                "Several Shopify products match that name. Reply with the "
                "number or exact product title to choose one:\n" + choices
            )
            save_message_fn(
                str(active_task.get("_id")),
                "agent",
                reply,
                conversation_id=conversation_id,
            )
            return {
                "task_id": str(active_task.get("_id")),
                "conversation_id": conversation_id,
                "status": "awaiting_product_selection",
                "result": {**selection_result, "message": reply},
            }

        plan = dict(active_task.get("plan") or {})
        plan["product_id"] = chosen["product_id"]
        plan["product_names"] = [chosen["product_title"]]
        plan["context_product_title"] = chosen["product_title"]
        plan["scope"] = "specific_product"
        claimed = transition_task_fn(
            task_id=str(active_task.get("_id")),
            expected_status="awaiting_product_selection",
            new_status="planning",
            extra_fields={"plan": plan},
        )
        if not claimed:
            return {
                "task_id": str(active_task.get("_id")),
                "conversation_id": conversation_id,
                "status": "awaiting_product_selection",
                "result": {
                    **selection_result,
                    "message": "The product selection changed while processing. Please retry your choice.",
                },
            }
        save_message_fn(
            str(active_task.get("_id")),
            "merchant",
            message,
            conversation_id=conversation_id,
        )
        return await execute_planned_task(
            message,
            conversation_id,
            plan,
            str(active_task.get("_id")),
            update_task_fn=update_task_fn,
            audit_catalog_tool_fn=audit_catalog_tool_fn,
            prioritize_description_products_fn=prioritize_description_products_fn,
            extract_product_limit_fn=extract_product_limit_fn,
            inspect_product_tool_fn=inspect_product_tool_fn,
            get_suggestions_tool_fn=get_suggestions_tool_fn,
            save_message_fn=save_message_fn,
            create_shopify_facts_proposal_fn=create_shopify_facts_proposal_fn,
        )

    if (
        active_task
        and not explicit_product_match
        and not explicit_product_id_in_message
        and intent not in {
            "product_request",
            "catalog_audit",
            "catalog_suggestions",
        }
    ):

        save_message_fn(
            str(active_task.get("_id")),
            "merchant",
            message,
            conversation_id=conversation_id,
        )

        handled_response = await handle_active_task_fn(
            message=message,
            conversation_id=conversation_id,
            active_task=active_task,
        )

        if handled_response:
            return handled_response

    # --------------------------------------------------
    # 3. Understand a new request
    # --------------------------------------------------

    history = get_conversation_messages_fn(
        conversation_id,
        limit=20,
    )

    if (
        explicit_product_match
        and intent == "product_request"
        and _is_read_only_product_details_lookup(message)
    ):
        product_id = explicit_product_match["product_id"]
        product_title = explicit_product_match["product_title"]
        plan = {
            "task_type": "inspect_product",
            "scope": "specific_product",
            "product_id": product_id,
            "product_names": [product_title],
            "context_product_title": product_title,
            "selected_product_ids": [product_id],
            "resolved_products": [{
                "product_id": product_id,
                "product_title": product_title,
            }],
            "requires_research": False,
            "requires_merchant_approval": False,
        }
    elif explicit_product_match and intent is None:
        product_id = explicit_product_match["product_id"]
        product_title = explicit_product_match["product_title"]
        plan = {
            "task_type": "inspect_product",
            "scope": "specific_product",
            "product_id": product_id,
            "product_names": [product_title],
            "context_product_title": product_title,
            "selected_product_ids": [product_id],
            "resolved_products": [{
                "product_id": product_id,
                "product_title": product_title,
            }],
            "requires_research": False,
            "requires_merchant_approval": False,
        }
    elif explicit_product_match and intent == "catalog_suggestions":
        product_id = explicit_product_match["product_id"]
        product_title = explicit_product_match["product_title"]
        plan = {
            "task_type": "product_suggestions",
            "scope": "specific_product",
            "product_id": product_id,
            "product_names": [product_title],
            "context_product_title": product_title,
            "selected_product_ids": [product_id],
            "resolved_products": [{
                "product_id": product_id,
                "product_title": product_title,
            }],
            "requires_research": False,
            "requires_merchant_approval": False,
        }
    elif intent == "catalog_audit":
        if _needs_filtered_audit_plan(message):
            plan = await understand_merchant_request_fn(
                message,
                conversation_history=history,
            )
            plan["task_type"] = "audit_catalog"
            plan["scope"] = "all_products"
            plan["product_id"] = None
            plan["requires_research"] = False
            plan["requires_merchant_approval"] = False
        else:
            plan = {
                "task_type": "audit_catalog",
                "scope": "all_products",
                "product_id": None,
                "goals": ["Audit every product in the Shopify catalog and report readiness issues"],
                "requires_research": False,
                "requires_merchant_approval": False,
                "field_filters": {},
            }
    else:
        plan = await understand_merchant_request_fn(
            message,
            conversation_history=history,
        )

    if explicit_product_match:
        plan["product_id"] = explicit_product_match["product_id"]
        plan["product_names"] = [explicit_product_match["product_title"]]
        plan["context_product_title"] = explicit_product_match["product_title"]
        plan["scope"] = "specific_product"
        plan["selected_product_ids"] = [explicit_product_match["product_id"]]
        plan["resolved_products"] = [{
            "product_id": explicit_product_match["product_id"],
            "product_title": explicit_product_match["product_title"],
        }]
    elif len(explicit_product_matches) > 1:
        if plan.get("task_type") != "compare_products":
            reply = (
                "I found multiple Shopify product IDs. Please ask about one "
                "product, or use a compare request to compare them."
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "needs_product_selection",
                "result": {
                    "message": reply,
                    "description_candidates": explicit_product_matches,
                    "shopify_updated": False,
                },
            }
        plan["resolved_products"] = [
            {
                "product_id": item["product_id"],
                "product_title": item["product_title"],
            }
            for item in explicit_product_matches
        ]
        plan["selected_product_ids"] = [
            item["product_id"] for item in plan["resolved_products"]
        ]
        plan["scope"] = "selected_products"

    product_names = plan.get("product_names") or []
    refers_to_saved_selection = not explicit_product_match and bool(re.search(
        r"\b(this|that|same|first|second|third|next|remaining|selected|these|those|all)\b",
        normalize_message_fn(message),
    ))
    if refers_to_saved_selection:
        product_names = []
    product_id_in_message = re.search(
       r"\b(?:(?:shopify\s+)?product\s+|numeric\s+)?id\s*[:#]?\s*(\d{6,})\b",
        message,
        re.IGNORECASE,
    )
    if explicit_product_match:
        plan["product_id"] = explicit_product_match["product_id"]
        plan["scope"] = "specific_product"
    elif len(explicit_product_matches) > 1:
        plan.pop("product_id", None)
        plan["scope"] = "selected_products"
    elif product_id_in_message:
        plan["product_id"] = product_id_in_message.group(1)
        plan["scope"] = "specific_product"
    elif not refers_to_saved_selection and (product_names or (
        plan.get("scope") == "specific_product"
        or plan.get("task_type") in {"inspect_product", "product_suggestions"}
    )):
        matches = (
            [explicit_product_match]
            if explicit_product_match
            else await search_products_by_name_fn(
                product_names,
                message=message,
            )
        )
        if not product_names and not matches:
            reply = (
                "I could not identify a Shopify product name in that request. "
                "Please include the product title or product ID; I will not "
                "choose a different product."
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "needs_product_name",
                "result": {
                    "message": reply,
                    "shopify_updated": False,
                },
            }
        ambiguous_matches = [
            match
            for match in matches
            if isinstance(match, dict) and match.get("ambiguous")
        ]
        missing_names = [
            match.get("requested_name")
            for match in matches
            if isinstance(match, dict) and match.get("not_found")
        ]
        if ambiguous_matches:
            choices = [
                candidate
                for match in ambiguous_matches
                for candidate in match.get("matches", [])
            ]
            plan["product_selection_action"] = plan.get("task_type")
            task_id = create_task_fn(message, plan, conversation_id=conversation_id)
            supersede_stale_research_task_fn(conversation_id, task_id)
            reply = "I found multiple Shopify products matching that name. Please choose one:\n" + "\n".join(
                f"{index + 1}. {item.get('product_title')} — numeric ID "
                f"{item.get('numeric_product_id')}; Shopify GID "
                f"{item.get('product_gid') or item.get('product_id')}"
                for index, item in enumerate(choices)
            )
            result = {
                "task_type": "product_selection",
                "message": reply,
                "description_candidates": choices,
                "shopify_updated": False,
            }
            update_task_fn(task_id, "awaiting_product_selection", result)
            save_message_fn(task_id, "merchant", message, conversation_id=conversation_id)
            save_message_fn(task_id, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": task_id,
                "conversation_id": conversation_id,
                "status": "awaiting_product_selection",
                "plan": plan,
                "result": result,
            }
        if missing_names or len(matches) != len(product_names):
            requested = ", ".join(missing_names or product_names)
            reply = (
                f"Shopify returned zero matching products for '{requested}'. "
                "No other product was selected."
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "product_not_found",
                "result": {
                    "message": reply,
                    "shopify_updated": False,
                },
            }
        resolved_products = [
            {
                "product_id": match["product_id"],
                "product_title": match["product_title"],
            }
            for match in matches
            if isinstance(match, dict) and match.get("product_id")
        ]
        if len(resolved_products) != len(product_names):
            raise ValueError("A requested product could not be resolved safely.")
        plan["resolved_products"] = resolved_products
        plan["selected_product_ids"] = [
            item["product_id"] for item in resolved_products
        ]
        if len(resolved_products) == 1:
            plan["product_id"] = resolved_products[0]["product_id"]
            plan["context_product_title"] = resolved_products[0]["product_title"]
            plan["scope"] = "specific_product"
        else:
            plan["scope"] = "selected_products"

    # Resolve references such as "this product", "the same product", or
    # "the first product" from the latest saved task instead of asking the
    # merchant to repeat a product ID that is already known.
    conversation_tasks = get_conversation_tasks_fn(
        conversation_id,
        limit=100,
    )
    latest_context_task = _latest_product_context_task(conversation_tasks)
    context_result = task_result_fn(latest_context_task or {})
    context_plan = (latest_context_task or {}).get("plan") or {}
    context_product = (
        context_result.get("product_details")
        or context_result.get("product")
        or {}
    )
    context_candidates = (
        context_result.get("description_candidates")
        or context_plan.get("resolved_products")
        or []
    )

    if context_result.get("task_type") == "catalog_suggestions":
        context_candidates = selected_candidates_from_suggestion_task_fn(
            latest_context_task or {}
        )

    refers_to_saved_group = bool(re.search(
        r"\b(all|remaining|these|those|selected|same)\s+(?:the\s+)?(?:\d+\s+)?products?\b|"
        r"\b(?:improve|prepare|research)\s+(?:all|these|those|selected)\b",
        normalize_message_fn(message),
    ))
    if context_candidates and refers_to_saved_group:
        current_index = context_result.get("current_candidate_index", -1)
        if not isinstance(current_index, int):
            current_index = -1
        selected_candidates = (
            context_candidates[current_index + 1:]
            if re.search(r"\bremaining\b", normalize_message_fn(message))
            else context_candidates
        )
        if selected_candidates:
            if re.search(r"\bremaining\b", normalize_message_fn(message)):
                stored_products = [
                    {
                        "product_id": item.get("product_id"),
                        "product_title": item.get("product_title"),
                        "issue_count": item.get("issue_count"),
                        "audit": item.get("audit") or item.get("audit_row") or {},
                        "suggestions": item.get("suggestions") or {},
                    }
                    for item in selected_candidates
                ]
                reply = (
                    f"Here are the {len(stored_products)} remaining products from "
                    "your saved selection:\n"
                    + "\n".join(
                        f"{index + 1}. {item['product_title']} "
                        f"({item['product_id']})"
                        for index, item in enumerate(stored_products)
                    )
                )
                save_message_fn(
                    str((latest_context_task or {}).get("_id")),
                    "merchant",
                    message,
                    conversation_id=conversation_id,
                )
                save_message_fn(
                    str((latest_context_task or {}).get("_id")),
                    "agent",
                    reply,
                    conversation_id=conversation_id,
                )
                return {
                    "task_id": str((latest_context_task or {}).get("_id")),
                    "conversation_id": conversation_id,
                    "status": "completed",
                    "result": {
                        "task_type": "catalog_suggestions",
                        "message": reply,
                        "product_suggestions": stored_products,
                        "selected_products": selected_candidates,
                        "shopify_updated": False,
                    },
                }
            plan["resolved_products"] = selected_candidates
            plan["selected_product_ids"] = [
                candidate["product_id"]
                for candidate in selected_candidates
            ]
            plan["scope"] = "selected_products"

    current_candidate_index = context_result.get("current_candidate_index")
    candidate_reference, referenced_candidate = referenced_selected_candidate(
        message,
        context_candidates,
        current_candidate_index,
    )
    implicit_product_context = bool(
        intent == "product_request"
        and not plan.get("product_id")
        and not (plan.get("product_names") or [])
        and plan.get("task_type") != "compare_products"
        and plan.get("scope") != "all_products"
        and not explicit_product_match
        and not explicit_product_id_in_message
    )
    if implicit_product_context and not candidate_reference:
        if len(context_candidates) > 1:
            candidate_reference = True
            referenced_candidate = None
        elif len(context_candidates) == 1:
            candidate_reference = True
            referenced_candidate = context_candidates[0]

    if candidate_reference and not referenced_candidate:
        choices = "\n".join(
            f"{index + 1}. {candidate.get('product_title')} "
            f"({candidate.get('product_id')})"
            for index, candidate in enumerate(context_candidates)
        )
        reply = (
            "I cannot tell which selected product you mean. Reply with the "
            "number or product title:\n"
            f"{choices}\n"
            "I will not substitute another product."
        )
        selection_plan = {
            "task_type": plan.get("task_type") or "inspect_product",
            "scope": "selected_products",
            "product_names": [],
            "selected_product_ids": [
                candidate.get("product_id")
                for candidate in context_candidates
                if candidate.get("product_id")
            ],
            "product_selection_action": plan.get("task_type") or "inspect_product",
        }
        selection_task_id = create_task_fn(
            message,
            selection_plan,
            conversation_id=conversation_id,
        )
        supersede_stale_research_task_fn(
            conversation_id,
            selection_task_id,
        )
        selection_result = {
            "task_type": "product_selection",
            "message": reply,
            "description_candidates": context_candidates,
            "shopify_updated": False,
        }
        update_task_fn(
            selection_task_id,
            "awaiting_product_selection",
            selection_result,
        )
        save_message_fn(
            selection_task_id,
            "merchant",
            message,
            conversation_id=conversation_id,
        )
        save_message_fn(
            selection_task_id,
            "agent",
            reply,
            conversation_id=conversation_id,
        )
        return {
            "task_id": selection_task_id,
            "conversation_id": conversation_id,
            "status": "awaiting_product_selection",
            "plan": selection_plan,
            "result": selection_result,
        }

    if candidate_reference:
        plan["product_id"] = str(referenced_candidate["product_id"])
        plan["scope"] = "specific_product"
        plan["context_product_title"] = referenced_candidate.get("product_title")

    explicit_context_reference = bool(re.search(
        r"\b(this product|that product|same product|selected product|first product|next product|it)\b",
        normalize_message_fn(message),
    )) or implicit_product_context
    if not plan.get("product_id") and explicit_context_reference:
        resolved_product_id = (
            context_result.get("current_product_id")
            or context_result.get("product_id")
            or context_product.get("product_id")
            or context_product.get("id")
            or context_plan.get("product_id")
            or (context_candidates[0].get("product_id") if context_candidates else None)
        )
        if resolved_product_id:
            plan["product_id"] = str(resolved_product_id)
            plan["scope"] = "specific_product"
            matching_candidate = next(
                (item for item in context_candidates
                 if str(item.get("product_id")) == str(resolved_product_id)),
                None,
            )
            if matching_candidate and matching_candidate.get("product_title"):
                plan["context_product_title"] = matching_candidate["product_title"]
            elif context_result.get("current_product_title"):
                plan["context_product_title"] = context_result["current_product_title"]
            elif context_product.get("title"):
                plan["context_product_title"] = context_product["title"]
            elif context_plan.get("context_product_title"):
                plan["context_product_title"] = context_plan["context_product_title"]
            elif context_candidates:
                plan["context_product_title"] = context_candidates[0].get("product_title")

    # The planner may already have supplied a product ID. Still replace a
    # generic planner label with the actual title from the selected list.
    if plan.get("product_id") and context_candidates:
        matching_candidate = next(
            (item for item in context_candidates
             if str(item.get("product_id")) == str(plan["product_id"])),
            None,
        )
        if matching_candidate and matching_candidate.get("product_title"):
            plan["context_product_title"] = matching_candidate["product_title"]

    # --------------------------------------------------
    # 4. Create task
    # --------------------------------------------------

    task_id = create_task_fn(
        message,
        plan,
        conversation_id=conversation_id,
    )

    # Preserve old task records while ensuring a fresh request is not blocked.
    supersede_stale_research_task_fn(conversation_id, task_id)

    save_message_fn(
        task_id,
        "merchant",
        message,
        conversation_id=conversation_id,
    )

    return await execute_planned_task(
        message,
        conversation_id,
        plan,
        task_id,
        update_task_fn=update_task_fn,
        audit_catalog_tool_fn=audit_catalog_tool_fn,
        prioritize_description_products_fn=prioritize_description_products_fn,
        extract_product_limit_fn=extract_product_limit_fn,
        inspect_product_tool_fn=inspect_product_tool_fn,
        get_suggestions_tool_fn=get_suggestions_tool_fn,
        save_message_fn=save_message_fn,
        create_shopify_facts_proposal_fn=create_shopify_facts_proposal_fn,
    )
