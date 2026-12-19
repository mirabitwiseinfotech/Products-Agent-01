"""Route a new merchant message into the appropriate task workflow."""

from __future__ import annotations

import json
import logging
import re

from app.core.config import settings
from app.agent.approval_history import (
    build_approved_changes_payload,
    build_pending_proposals_payload,
    is_approval_history_question,
    is_pending_proposals_question,
)
from app.agent.intent_router import classify_product_intent
from app.agent.workflows.image_request_intent import is_actual_image_request
from app.agent.workflows.conversational_intents import (
    _format_saved_proposal_details,
    _needs_filtered_audit_plan,
    _proposal_context_from_history,
    _proposal_contexts_from_history,
    format_saved_proposal_details,
    needs_filtered_audit_plan,
    proposal_context_from_history,
    proposal_contexts_from_history,
)
from app.agent.workflows.product_matcher import (
    _has_explicit_product_target,
    _is_bare_product_reference,
    _is_read_only_product_details_lookup,
    _latest_product_context_task,
    _normalize_product_reference,
    _product_search_text,
    _product_title_is_mentioned,
    _task_has_product_context,
    _task_has_stored_evidence,
    _task_product_ids,
    extract_explicit_product_names,
    has_explicit_product_target,
    is_bare_product_reference,
    is_read_only_product_details_lookup,
    latest_product_context_task,
    normalize_product_reference,
    product_search_text,
    product_title_is_mentioned,
    task_has_product_context,
    task_has_stored_evidence,
    task_product_ids,
)
from app.agent.workflows.product_selection import (
    referenced_selected_candidate,
)
from app.agent.workflows.shopify_change_response import format_proposal_status
from app.agent.workflows.task_execution import (
    execute_planned_task,
)
from app.shopify.client import ShopifyProductSearchError

__all__ = [
    "run_merchant_request",
    "_needs_filtered_audit_plan",
    "_has_explicit_product_target",
    "_normalize_product_reference",
    "_product_search_text",
    "_product_title_is_mentioned",
    "_is_bare_product_reference",
    "_is_read_only_product_details_lookup",
    "_proposal_context_from_history",
    "_proposal_contexts_from_history",
    "_format_saved_proposal_details",
    "_task_has_product_context",
    "_latest_product_context_task",
    "_task_product_ids",
    "_task_has_stored_evidence",
    "needs_filtered_audit_plan",
    "proposal_context_from_history",
    "proposal_contexts_from_history",
    "format_saved_proposal_details",
    "has_explicit_product_target",
    "normalize_product_reference",
    "product_search_text",
    "product_title_is_mentioned",
    "is_bare_product_reference",
    "is_read_only_product_details_lookup",
    "task_has_product_context",
    "latest_product_context_task",
    "task_product_ids",
    "task_has_stored_evidence",
]


async def run_merchant_request(
    message: str,
    conversation_id: str | None = None,
    *,
    scope: str | None = None,
    product_ids: list[str] | None = None,
    target_fields: list[str] | None = None,
    application_id: str | None = None,
    shop_domain: str | None = None,
    proposal_collection=None,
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
    seo_mode: str | None = None,
    **kwargs,
):
    """
    Coordinate the Shopify Commerce Readiness Agent.
    """

    # --------------------------------------------------
    # 1. Resolve persistent conversation & store isolation
    # --------------------------------------------------

    if shop_domain:
        try:
            from app.schemas.shopify_connection import normalize_shop_domain
            resolved_store = normalize_shop_domain(shop_domain)
        except Exception:
            resolved_store = str(shop_domain).strip().lower()
    else:
        resolved_store = settings.SHOPIFY_STORE_DOMAIN

    from app.db.mongodb import proposal_collection as default_proposal_collection
    active_proposal_collection = (
        proposal_collection if proposal_collection is not None else default_proposal_collection
    )

    if conversation_id:
        validate_conversation_fn(conversation_id)
    else:
        conversation_id = create_conversation_fn()

    # --------------------------------------------------
    # 2. Handle deterministic conversational intents first
    # --------------------------------------------------

    intent = classify_message_fn(message)
    
    if intent == "pending_proposals_question" or is_pending_proposals_question(message):
        res_payload = build_pending_proposals_payload(
            active_proposal_collection,
            store=resolved_store,
            application_id=application_id,
        )
        task_id = res_payload.get("task_id")
        status = res_payload.get("status", "completed")
        result = res_payload.get("result", {})
        save_message_fn(task_id, "merchant", message, conversation_id=conversation_id)
        save_message_fn(task_id, "agent", result.get("message", ""), conversation_id=conversation_id, data=result)
        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": status,
            "result": result,
        }

    if intent == "greeting":
        save_message_fn(None, "merchant", message, conversation_id=conversation_id)
        reply = "Hello! I can audit your Shopify catalog, inspect a product, identify missing product information, research verified improvements, and prepare proposals. I will always ask before changing a product. What would you like me to check?"
        save_message_fn(None, "agent", reply, conversation_id=conversation_id)
        return {"task_id": None, "conversation_id": conversation_id, "status": "completed", "result": {"task_type": "greeting", "message": reply, "shopify_updated": False}}

    # Check if merchant is requesting actual AI image generation
    raw_product_ids = list(dict.fromkeys(
        str(p).rstrip("/").split("/")[-1].strip()
        for p in (product_ids or [])
        if str(p).strip()
    ))
    is_media_target = bool(target_fields and target_fields == ["media"])
    val_msg = (message or "").lower()
    from app.agent.workflows.image_intent_router import wants_real_image_for_product as _wants_real_img_for_product
    is_prompt_only_msg = bool(re.search(r"\b(prompts?|image[\s-]*prompts?|photo[\s-]*prompts?)\b", val_msg))
    is_actual_img = (
        (
            is_media_target
            or is_actual_image_request(message)
            or _wants_real_img_for_product(message)
            or bool(re.search(
                r"\b(actual\s+(?:product\s+)?(?:images?|photos?|photographs?|pictures?|renders?|shots?)|"
                r"(?:generate|create|produce|render|take)\s+(?:an?\s+)?actual\s+(?:product\s+)?(?:images?|photos?|photographs?|pictures?)|"
                r"generate\s+(?:an?\s+)?(?:product\s+)?image\s+using\s+(?:our\s+agent|local\s+ai|stable\s+diffusion|ai)|"
                r"regenerate\s+(?:the\s+|this\s+)?(?:product\s+)?(?:images?|photos?|photographs?))\b",
                val_msg,
            ))
        )
        and not is_prompt_only_msg
    )

    def _match_candidate_by_id(candidates: list, pids: list[str]) -> dict | None:
        if not candidates or not pids:
            return None
        wanted = {str(p).strip().rstrip("/").split("/")[-1] for p in pids if str(p).strip()}
        for item in candidates:
            if not isinstance(item, dict):
                continue
            for key in ("numeric_product_id", "product_id", "product_gid"):
                val = str(item.get(key) or "").strip().rstrip("/").split("/")[-1]
                if val and val in wanted:
                    matched = dict(item)
                    if not matched.get("product_id"):
                        matched["product_id"] = matched.get("product_gid") or matched.get("numeric_product_id")
                    return matched
        return None

    active_task = get_active_task_fn(conversation_id)
    selection_reply_is_valid = False
    if active_task and active_task.get("status") == "awaiting_product_selection":
        selection_result = task_result_fn(active_task)
        selection_candidates = selection_result.get("description_candidates") or []
        if raw_product_ids:
            selection_reply_is_valid = _match_candidate_by_id(selection_candidates, raw_product_ids) is not None
        else:
            selection_reply_is_valid, _ = referenced_selected_candidate(
                message,
                selection_candidates,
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
        "pending_proposals_question",
    }
    if intent not in proposal_lookup_intents and not selection_reply_is_valid and (
       raw_product_ids
       or is_actual_img
       or intent == "product_request"
        or (
            intent == "catalog_suggestions"
            and _has_explicit_product_target(message)
        )
    
    ):
        try:
            if raw_product_ids:
                # ID-first: when product_ids are known, resolve directly by ID and never match by name.
                # For large bulk selections (>10), defer live inspection to BulkJobService batch-by-batch.
                mentioned_products = []
                if len(raw_product_ids) <= 10 or scope != "selected_products":
                    for requested_pid in raw_product_ids[:10]:
                        resolved_item = None
                        try:
                            _insp = await inspect_product_tool_fn(f"gid://shopify/Product/{requested_pid}")
                            _insp_prod = _insp.get("product") if isinstance(_insp, dict) and _insp.get("product") else _insp
                            if isinstance(_insp_prod, dict) and (_insp_prod.get("id") or _insp_prod.get("title")):
                                _feat = _insp_prod.get("featuredImage") or {}
                                _imgs = (_insp_prod.get("images") or {}).get("nodes") or []
                                _thumb = _feat.get("url") or (_imgs[0].get("url") if _imgs and isinstance(_imgs[0], dict) else None)
                                resolved_item = {
                                    "product_id": requested_pid,
                                    "numeric_product_id": requested_pid,
                                    "product_gid": f"gid://shopify/Product/{requested_pid}",
                                    "product_title": str(_insp_prod.get("title") or f"Product {requested_pid}"),
                                    "product": _insp_prod,
                                    "image_url": _thumb,
                                }
                        except Exception:
                            resolved_item = None
                        if not resolved_item:
                            id_matches = await search_products_by_name_fn(
                                [],
                                message=f"product id: {requested_pid}",
                            )
                            for m in id_matches or []:
                                if isinstance(m, dict) and m.get("product_id"):
                                    resolved_item = m
                                    break
                        if resolved_item:
                            mentioned_products.append(resolved_item)
                        else:
                            mentioned_products.append({"not_found": True, "requested_name": requested_pid})
            else:
                extracted_names = extract_explicit_product_names(message)
                mentioned_products = await search_products_by_name_fn(
                    extracted_names or [],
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
            # Attempt to resolve product context ONLY if merchant explicitly refers to conversational context
            recovered_match = None
            is_referring_to_context = bool(
                re.search(
                    r"\b(this|the|that)\s+product\b|\bthis\b|\bfor\s+it\b|\babout\s+it\b|\bthese\s+products\b",
                    message,
                    re.IGNORECASE,
                )
            )
            if is_referring_to_context:
                try:
                    historical_tasks = get_conversation_tasks_fn(conversation_id, limit=20)
                    context_task = _latest_product_context_task(historical_tasks) if historical_tasks else None
                    if not context_task and active_task and _task_has_product_context(active_task):
                        context_task = active_task

                    if context_task:
                        c_res = task_result_fn(context_task)
                        c_plan = context_task.get("plan") or {}
                        c_prod = c_res.get("product") or c_res.get("product_details") or {}
                        ctx_prod_id = (
                            c_res.get("current_product_id")
                            or c_res.get("product_id")
                            or c_plan.get("product_id")
                            or (c_prod.get("id") or c_prod.get("product_id") if isinstance(c_prod, dict) else None)
                        )
                        ctx_prod_title = (
                            c_res.get("current_product_title")
                            or c_res.get("product_title")
                            or c_plan.get("context_product_title")
                            or (c_prod.get("title") or c_prod.get("name") if isinstance(c_prod, dict) else None)
                        )
                        if ctx_prod_id:
                            clean_id = str(ctx_prod_id).rstrip("/").split("/")[-1]
                            clean_gid = f"gid://shopify/Product/{clean_id}"
                            recovered_match = {
                                "product_id": clean_id,
                                "product_gid": clean_gid,
                                "numeric_product_id": clean_id,
                                "product_title": str(ctx_prod_title or f"Product {clean_id}"),
                            }
                except Exception:
                    recovered_match = None

            if recovered_match:
                mentioned_products = [recovered_match]
            else:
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
        if intent is None and not raw_product_ids:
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
        if ambiguous_matches and not raw_product_ids:
            choices = []
            for match in ambiguous_matches:
                for candidate in match.get("matches", []):
                    c = dict(candidate)
                    if not c.get("image_url"):
                        _cp = c.get("product") or {}
                        _cf = _cp.get("featuredImage") or {}
                        _ci = (_cp.get("images") or {}).get("nodes") or []
                        c["image_url"] = _cf.get("url") or (_ci[0].get("url") if _ci and isinstance(_ci[0], dict) else None)
                    choices.append(c)
            reply = (
                "I found multiple Shopify products matching that title. "
                "Please choose the product to continue:"
            )
            parsed_intent = classify_product_intent(message)
            ambig_imp_type = parsed_intent.get("improvement_type") or "description"
            ambig_tgt_fields = target_fields or parsed_intent.get("target_fields") or (["media"] if (ambig_imp_type == "image" or is_actual_img) else ["descriptionHtml"])
            selection_plan = {
                "task_type": "improve_catalog" if intent in {"product_request", "catalog_improvement"} else (intent or "improve_catalog"),
                "scope": "specific_product",
                "requested_intent": intent,
                "target_fields": ambig_tgt_fields,
                "improvement_type": "image" if is_actual_img else ambig_imp_type,
                "original_message": message,
                "product_selection_action": intent or "improve_catalog",
            }
            selection_result = {
                "task_type": "product_selection",
                "message": reply,
                "description_candidates": choices,
                "original_message": message,
                "target_fields": ambig_tgt_fields,
                "seo_mode": seo_mode,
                "shopify_updated": False,
            }
            task_id = None
            if create_task_fn:
                import inspect
                if seo_mode:  # seo-mode-flow
                    selection_plan["seo_mode"] = seo_mode
                created = create_task_fn(
                    message,
                    selection_plan,
                    conversation_id=conversation_id,
                )
                if inspect.iscoroutine(created):
                    created = await created
                task_id = str(created.get("_id") or created.get("task_id") or "") if isinstance(created, dict) else str(created or "")
            if task_id and supersede_stale_research_task_fn:
                supersede_stale_research_task_fn(conversation_id, task_id)
            if task_id and update_task_fn:
                update_task_fn(task_id, "awaiting_product_selection", selection_result)
            save_message_fn(task_id, "merchant", message, conversation_id=conversation_id)
            save_message_fn(task_id, "agent", reply, conversation_id=conversation_id)
            return {
                "task_id": task_id,
                "conversation_id": conversation_id,
                "status": "awaiting_product_selection",
                "plan": selection_plan,
                "result": selection_result,
            }
        explicit_matches = [
            item for item in mentioned_products
            if isinstance(item, dict) and item.get("product_id")
        ]
        explicit_product_matches = explicit_matches
        unmatched_items = [
            item.get("requested_name")
            for item in mentioned_products
            if isinstance(item, dict) and item.get("not_found") and item.get("requested_name")
        ]
        if len(explicit_matches) == 1 and not unmatched_items:
            explicit_product_match = explicit_matches[0]
        elif not explicit_matches and has_product_id and any(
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
        elif not explicit_matches and not is_comparison_request and (
            _has_explicit_product_target(message)
            or bare_product_reference
            or (
                (intent == "product_request" or is_actual_img)
                and any(
                    isinstance(item, dict) and item.get("not_found")
                    for item in mentioned_products
                )
            )
        ):
            searched_title = (
                ", ".join(unmatched_items)
                if unmatched_items
                else "the requested product"
            )
            reply = (
                f"Shopify returned zero matching products for '{searched_title}'. "
                "Please check the product title or ID in your Shopify store. "
                "No task was started and no changes were made."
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


    # Generate an actual image only after Shopify product matching succeeds.
    if is_actual_img and not (explicit_product_match or explicit_product_matches):
        from app.agent.workflows.image_intent_router import wants_real_images_for_catalog as _wants_imgs_catalog
        if _wants_imgs_catalog(message):
            scope = "all_products"
    if is_actual_img and (explicit_product_match or explicit_product_matches or not (scope in {"all_products", "incomplete_products"})):
        target_matches = (
            [explicit_product_match]
            if explicit_product_match
            else list(explicit_product_matches or [])
        )
        if (
            not target_matches
            and active_task
            and active_task.get("status") == "awaiting_product_selection"
            and selection_reply_is_valid
        ):
            _sel_res = task_result_fn(active_task)
            _sel_cands = _sel_res.get("description_candidates") or []
            _chosen = (
                _match_candidate_by_id(_sel_cands, raw_product_ids)
                if raw_product_ids
                else referenced_selected_candidate(message, _sel_cands)[1]
            )
            if _chosen:
                target_matches = [_chosen]
                transition_task_fn(
                    task_id=str(active_task.get("_id")),
                    expected_status="awaiting_product_selection",
                    new_status="completed",
                )
        if not target_matches:
            reply = (
                "Please select a product or provide the exact Shopify product name so I can "
                "generate the correct product image."
            )
            result = {
                "task_type": "actual_image_generation",
                "message": reply,
                "shopify_updated": False,
            }
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", reply, conversation_id=conversation_id, data=result)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "needs_product_selection",
                "result": result,
            }

        from datetime import datetime, timezone
        from app.services.image_generator_service import ImageService
        from app.services.image_prompt_builder import (
            build_ecommerce_image_prompt,
            generate_ai_image_prompt,
        )
        from app.services.merchant_image_generator.service import (
            build_product_image_alt_text,
            generate_and_store_product_image,
        )

        batch_targets = target_matches[:10]
        force_generate = bool(
            re.search(r"\b(generate\s+(?:an?\s+)?actual|regenerate)\b", message or "", re.IGNORECASE)
        )

        generated_proposals: list[dict[str, Any]] = []
        skipped_good: list[dict[str, Any]] = []
        failed_items: list[dict[str, Any]] = []

        for match_item in batch_targets:
            pid = str(match_item["product_id"]).rstrip("/").split("/")[-1]
            ptitle = str(match_item.get("product_title") or "Shopify product")
            product_data = match_item.get("product") or {}
            full_product = dict(product_data) if isinstance(product_data, dict) else {}
            try:
                _insp = await inspect_product_tool_fn(f"gid://shopify/Product/{pid}")
                _insp_prod = _insp.get("product") if isinstance(_insp, dict) and _insp.get("product") else _insp
                if isinstance(_insp_prod, dict) and _insp_prod.get("title"):
                    full_product = _insp_prod
                    ptitle = str(_insp_prod.get("title") or ptitle)
            except Exception:
                pass
            full_product.setdefault("id", f"gid://shopify/Product/{pid}")
            full_product.setdefault("title", ptitle)

            featured_img = full_product.get("featuredImage") or {}
            images_nodes = (full_product.get("images") or {}).get("nodes") or []
            existing_urls: list[str] = []
            if isinstance(featured_img, dict) and featured_img.get("url"):
                existing_urls.append(featured_img["url"])
            for node in images_nodes:
                u = node.get("url") if isinstance(node, dict) else None
                if u and u not in existing_urls:
                    existing_urls.append(u)

            is_missing = len(existing_urls) == 0
            analysis = {"is_weak": False}
            if not is_missing:
                try:
                    analysis = await ImageService.analyze_existing_images_vision(full_product, existing_urls)
                except Exception:
                    analysis = {"is_weak": False}
            is_weak = bool(analysis.get("is_weak"))
            image_status = "missing" if is_missing else ("weak" if is_weak else "good")

            if not force_generate and not is_missing and not is_weak:
                skipped_good.append({
                    "product_id": pid,
                    "product_title": ptitle,
                    "reason": "image already good",
                })
                continue

            _prefs = re.sub(re.escape(ptitle), " ", message or "", flags=re.IGNORECASE)
            _prefs = re.sub(
                r"\b(please|generate|create|make|produce|render|regenerate|take|improve|an?|the|actual|real|product|images?|photos?|photographs?|pictures?|for|of|selected|products|using|our|agent|ai)\b",
                " ",
                _prefs,
                flags=re.IGNORECASE,
            )
            _prefs = re.sub(r"\s+", " ", _prefs).strip(" .,-:")
            _prefs = _prefs if len(_prefs.split()) >= 2 else None

            prompt = ""
            alt_text = ""
            negative_prompt = ""
            try:
                prompt_res = await generate_ai_image_prompt(
                    full_product,
                    merchant_preferences=_prefs,
                    image_analysis=analysis,
                )
                prompt = str(prompt_res.get("prompt") or "").strip()
                alt_text = str(prompt_res.get("alt_text") or "").strip()
                negative_prompt = str(prompt_res.get("negative_prompt") or "").strip()
            except Exception:
                prompt_res = build_ecommerce_image_prompt(
                    full_product,
                    merchant_preferences=_prefs,
                    image_analysis=analysis,
                )
                prompt = str(prompt_res.get("prompt") or "").strip()
                alt_text = str(prompt_res.get("alt_text") or "").strip()
                negative_prompt = str(prompt_res.get("negative_prompt") or "").strip()

            if not prompt or len(prompt) > 2000:
                fallback_res = build_ecommerce_image_prompt(
                    full_product,
                    merchant_preferences=_prefs,
                    image_analysis=analysis,
                )
                prompt = str(fallback_res.get("prompt") or "").strip()
                if not alt_text:
                    alt_text = str(fallback_res.get("alt_text") or "").strip()
            if len(prompt) > 2000:
                prompt = prompt[:2000].rsplit(" ", 1)[0]
            if not alt_text:
                alt_text = build_product_image_alt_text(ptitle, prompt)

            try:
                generated = await generate_and_store_product_image(
                    prompt=prompt,
                    store_id=resolved_store,
                    product_id=pid,
                )
                image_id = generated["file_id"]
                image_url = f"/api/v1/merchant-images/{image_id}"
                gen_image = {
                    "image_id": image_id,
                    "image_url": image_url,
                    "product_id": pid,
                    "product_title": ptitle,
                    "status": "generated_pending_merchant_approval",
                    "storage": "mongodb_gridfs",
                    "shopify_uploaded": False,
                    "alt_text": alt_text,
                }

                now_dt = datetime.now(timezone.utc)
                admin_url = f"https://{resolved_store}/admin/products/{pid}" if resolved_store and pid else None
                proposal_doc = {
                    "product_id": f"gid://shopify/Product/{pid}",
                    "numeric_product_id": pid,
                    "product_title": ptitle,
                    "store": resolved_store,
                    "application_id": application_id,
                    "conversation_id": conversation_id,
                    "improvement_type": "image",
                    "target_fields": ["media"],
                    "current_values": {
                        "media": {
                            "urls": existing_urls,
                            "featured_image": existing_urls[0] if existing_urls else "",
                            "count": len(existing_urls),
                            "is_missing": is_missing,
                        }
                    },
                    "proposed_updates": {
                        "media": {
                            "action": "generate_image",
                            "image_id": image_id,
                            "image_url": image_url,
                            "alt_text": alt_text,
                        }
                    },
                    "before_and_after": {
                        "media": {
                            "before": {
                                "url": existing_urls[0] if existing_urls else "",
                                "status": image_status,
                                "altText": (featured_img.get("altText") if isinstance(featured_img, dict) else "") or "",
                            },
                            "prompt": prompt,
                        }
                    },
                    "generation_prompt": prompt,
                    "prompt": prompt,
                    "negative_prompt": negative_prompt,
                    "alt_text": alt_text,
                    "image_status": image_status,
                    "status": "pending",
                    "approval_status": "pending",
                    "lifecycle_status": "pending",
                    "is_read_only": False,
                    "shopify_admin_url": admin_url,
                    "current_image_urls": existing_urls,
                    "generated_image": gen_image,
                    "created_at": now_dt,
                    "updated_at": now_dt,
                }
                proposal_id_str = f"img_{pid}_{image_id}"
                if active_proposal_collection is not None:
                    try:
                        ins = active_proposal_collection.insert_one(proposal_doc)
                        proposal_id_str = str(ins.inserted_id)
                    except Exception as db_exc:
                        logging.getLogger(__name__).warning("Could not insert image proposal: %s", db_exc)

                generated_proposals.append({
                    "proposal_id": proposal_id_str,
                    "product_id": f"gid://shopify/Product/{pid}",
                    "numeric_product_id": pid,
                    "product_title": ptitle,
                    "improvement_type": "image",
                    "target_fields": ["media"],
                    "approval_status": "pending",
                    "status": "pending",
                    "is_read_only": False,
                    "image_status": image_status,
                    "current_image_urls": existing_urls,
                    "current_values": proposal_doc["current_values"],
                    "proposed_updates": proposal_doc["proposed_updates"],
                    "before_and_after": proposal_doc["before_and_after"],
                    "generation_prompt": prompt,
                    "prompt": prompt,
                    "alt_text": alt_text,
                    "shopify_admin_url": admin_url,
                    "generated_image": gen_image,
                })
            except Exception as exc:
                logging.getLogger(__name__).exception("Product image generation failed for %s.", pid)
                reason = str(exc) if isinstance(exc, RuntimeError) else "Image generation failed."
                failed_items.append({"product_id": pid, "product_title": ptitle, "error": reason})

        checked_count = len(batch_targets)
        if checked_count == 1 and len(generated_proposals) == 1:
            p0 = generated_proposals[0]
            reply = (
                f"Generated a product image for **{p0['product_title']}** (#{p0['numeric_product_id']}). "
                "Review the preview and click Approve & Apply to Shopify."
            )
        elif checked_count == 1 and len(skipped_good) == 1:
            reply = (
                f"Checked **{skipped_good[0]['product_title']}** (#{skipped_good[0]['product_id']}): "
                "image already good (skipped)."
            )
        else:
            parts = [
                f"Checked {checked_count} product{'s' if checked_count != 1 else ''}: "
                f"{len(generated_proposals)} image{'s' if len(generated_proposals) != 1 else ''} generated for review, "
                f"{len(skipped_good)} already good."
            ]
            if skipped_good:
                good_names = ", ".join(f"{s['product_title']} (#{s['product_id']})" for s in skipped_good)
                parts.append(f"Skipped (already good): {good_names}.")
            if failed_items:
                fail_names = ", ".join(f"{f['product_title']} ({f['error']})" for f in failed_items)
                parts.append(f"Failed: {fail_names}.")
            if len(target_matches) > 10:
                parts.append(f"Processed first 10 of {len(target_matches)} selected products (max 10 per batch).")
            reply = " ".join(parts)

        result: dict[str, Any] = {
            "task_type": "improve_catalog",
            "message": reply,
            "proposals": generated_proposals,
            "skipped_products": skipped_good,
            "failed_products": failed_items,
            "shopify_updated": False,
        }

        save_message_fn(None, "merchant", message, conversation_id=conversation_id)
        save_message_fn(None, "agent", reply, conversation_id=conversation_id, data=result)

        return {
            "task_id": None,
            "conversation_id": conversation_id,
            "status": (
                "awaiting_proposal_approval"
                if generated_proposals
                else ("completed" if skipped_good else "failed")
            ),
            "result": result,
        }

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
        product_id = None
        product_title = None

        is_referring_to_context = bool(
            re.search(
                r"\b(this|the|that)\s+product\b|\bthis\b|\bthe\s+suggestions?\b|\bthese\s+suggestions?\b|\bfor\s+it\b",
                message,
                re.IGNORECASE,
            )
        )

        latest_task_with_prod = _latest_product_context_task(historical_tasks)
        if latest_task_with_prod and is_referring_to_context:
            lt_res = latest_task_with_prod.get("result") or {}
            lt_plan = latest_task_with_prod.get("plan") or {}
            lt_prod = lt_res.get("product") or lt_res.get("product_details") or {}
            cand_id = (
                (lt_prod.get("id") or lt_prod.get("product_id"))
                if isinstance(lt_prod, dict)
                else None
            ) or lt_res.get("current_product_id") or lt_res.get("product_id") or lt_plan.get("product_id")
            cand_title = (
                (lt_prod.get("title") or lt_prod.get("name"))
                if isinstance(lt_prod, dict)
                else None
            ) or lt_res.get("current_product_title") or lt_res.get("product_title") or lt_plan.get("context_product_title") or ((lt_plan.get("product_names") or [None])[0])
            if cand_id:
                product_id = str(cand_id).rstrip("/").split("/")[-1]
                product_title = cand_title

        if not product_id:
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
                if latest_task_with_prod:
                    lt_res = latest_task_with_prod.get("result") or {}
                    lt_plan = latest_task_with_prod.get("plan") or {}
                    lt_prod = lt_res.get("product") or lt_res.get("product_details") or {}
                    cand_id = (
                        (lt_prod.get("id") or lt_prod.get("product_id"))
                        if isinstance(lt_prod, dict)
                        else None
                    ) or lt_res.get("current_product_id") or lt_res.get("product_id") or lt_plan.get("product_id")
                    cand_title = (
                        (lt_prod.get("title") or lt_prod.get("name"))
                        if isinstance(lt_prod, dict)
                        else None
                    ) or lt_res.get("current_product_title") or lt_res.get("product_title") or lt_plan.get("context_product_title") or ((lt_plan.get("product_names") or [None])[0])
                    if cand_id:
                        product_id = str(cand_id).rstrip("/").split("/")[-1]
                        product_title = cand_title

                if not product_id:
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
            else:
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
        if seo_mode:  # seo-mode-flow
            plan["seo_mode"] = seo_mode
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

    if intent == "proposal_status_question" or is_approval_history_question(message):
        if is_approval_history_question(message):
            approved_payload = build_approved_changes_payload(
                active_proposal_collection,
                store=resolved_store,
                application_id=application_id,
            )
            save_message_fn(None, "merchant", message, conversation_id=conversation_id)
            save_message_fn(None, "agent", approved_payload["message"], conversation_id=conversation_id, data=approved_payload)
            return {
                "task_id": None,
                "conversation_id": conversation_id,
                "status": "approved",
                "result": approved_payload,
            }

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
            has_current_context = (
                active_task
                and (
                    _task_has_stored_evidence(active_task)
                    or bool((active_task.get("result") or {}).get("proposals"))
                    or bool((active_task.get("result") or {}).get("current_proposal_id"))
                    or active_task.get("status") == "awaiting_proposal_approval"
                )
            )
            if not has_current_context:
                active_task = next(
                    (
                        task for task in history_tasks
                        if _task_has_stored_evidence(task)
                        or bool((task.get("result") or {}).get("proposals"))
                        or bool((task.get("result") or {}).get("current_proposal_id"))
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
                    "catalog_improvement",
                }
                and not _has_explicit_product_target(message)
            )
        )
    ):
        selection_result = task_result_fn(active_task)
        candidates = selection_result.get("description_candidates") or []
        if raw_product_ids:
            chosen = _match_candidate_by_id(candidates, raw_product_ids)
            found = chosen is not None
        else:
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
        chosen_pid = chosen.get("product_id") or chosen.get("product_gid") or chosen.get("numeric_product_id")
        chosen_title = chosen.get("product_title") or "Selected product"
        plan["product_id"] = chosen_pid
        plan["product_names"] = [chosen_title]
        plan["context_product_title"] = chosen_title
        plan["scope"] = "specific_product"
        plan["selected_product_ids"] = [chosen_pid]
        plan["resolved_products"] = [{
            "product_id": chosen_pid,
            "product_title": chosen_title,
        }]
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
        effective_message = (
            plan.get("original_message")
            or selection_result.get("original_message")
            or message
        )
        return await execute_planned_task(
            effective_message,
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
            "catalog_improvement",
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
        limit=settings.CONVERSATION_HISTORY_LIMIT,
    )

    if (
        explicit_product_match
        and intent == "product_request"
        and (
            _is_read_only_product_details_lookup(message)
            or classify_product_intent(message).get("action_type") == "inspect"
        )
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
                "product": explicit_product_match.get("product"),
            }],
            "requires_research": False,
            "requires_merchant_approval": False,
        }
    elif (
        explicit_product_match
        and (intent == "product_request" or intent == "catalog_improvement")
        and classify_product_intent(message).get("action_type") == "improve"
    ):
        prod_intent = classify_product_intent(message)
        imp_type = prod_intent.get("improvement_type") or "description"
        tgt_fields = prod_intent.get("target_fields") or ["descriptionHtml"]
        product_id = explicit_product_match["product_id"]
        product_title = explicit_product_match["product_title"]
        plan = {
            "task_type": "improve_catalog",
            "scope": "specific_product",
            "product_id": product_id,
            "product_names": [product_title],
            "context_product_title": product_title,
            "selected_product_ids": [product_id],
            "resolved_products": [{
                "product_id": product_id,
                "product_title": product_title,
                "product": explicit_product_match.get("product"),
            }],
            "improvement_type": imp_type,
            "target_fields": tgt_fields,
            "goals": [f"Prepare {imp_type} improvement proposal for {product_title}."],
            "requires_research": False,
            "requires_merchant_approval": True,
        }
    elif intent == "catalog_improvement":
        catalog_intent = classify_product_intent(message)
        imp_type = catalog_intent.get("improvement_type") or "description"
        tgt_fields = catalog_intent.get("target_fields") or ["descriptionHtml"]
        plan = {
            "task_type": "improve_catalog",
            "scope": "all_products",
            "product_id": None,
            "product_names": [],
            "goals": [
                f"Audit the catalog and prepare {imp_type} improvement proposals for products with issues."
            ],
            "requires_research": True,
            "requires_merchant_approval": True,
            "improvement_type": imp_type,
            "target_fields": tgt_fields,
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
        prod_intent_early = classify_product_intent(message)
        if prod_intent_early.get("improvement_type") and prod_intent_early["improvement_type"] != "general":
            plan["improvement_type"] = prod_intent_early["improvement_type"]
            plan["target_fields"] = prod_intent_early.get("target_fields", [])
            if prod_intent_early.get("action_type") == "improve":
                plan["task_type"] = "improve_catalog"

    # Explicit UI Scope and Target Fields take precedence
    if scope:
        plan["scope"] = scope
        plan["task_type"] = "improve_catalog"
        if scope == "all_products":
            plan["product_id"] = None
            plan["product_names"] = []
            plan["resolved_products"] = []
        elif scope == "specific_product" and product_ids:
            plan["product_id"] = product_ids[0]
            plan["selected_product_ids"] = [product_ids[0]]
            plan["resolved_products"] = [{"product_id": product_ids[0], "product_title": None}]
            plan["requires_research"] = False
        elif scope == "selected_products" and product_ids:
            plan["selected_product_ids"] = product_ids
            plan["resolved_products"] = [{"product_id": pid, "product_title": None} for pid in product_ids]
            plan["requires_research"] = False

    if target_fields:
        plan["target_fields"] = target_fields
        if len(target_fields) >= 3 or (
            {"descriptionHtml", "seo", "tags", "title", "media"}.issubset(set(target_fields))
        ):
            plan["improvement_type"] = "combined"
        elif "descriptionHtml" in target_fields and "seo" in target_fields:
            plan["improvement_type"] = "description_and_seo"
        elif "descriptionHtml" in target_fields:
            plan["improvement_type"] = "description"
        elif "seo" in target_fields:
            plan["improvement_type"] = "seo"
        elif "tags" in target_fields:
            plan["improvement_type"] = "tags"
        elif "title" in target_fields:
            plan["improvement_type"] = "title"
        elif "media" in target_fields:
            plan["improvement_type"] = "image"

    if explicit_product_match:
        plan["product_id"] = explicit_product_match["product_id"]
        plan["product_names"] = [explicit_product_match["product_title"]]
        plan["context_product_title"] = explicit_product_match["product_title"]
        plan["scope"] = "specific_product"
        plan["selected_product_ids"] = [explicit_product_match["product_id"]]
        plan["resolved_products"] = [{
            "product_id": explicit_product_match["product_id"],
            "product_title": explicit_product_match["product_title"],
            "product": explicit_product_match.get("product"),
        }]
        product_intent = classify_product_intent(message)
        if product_intent.get("improvement_type") in {"image", "missing_information", "description", "seo", "description_and_seo", "image_and_description", "tags", "title", "tags_and_type", "combined"}:
            plan["improvement_type"] = product_intent["improvement_type"]
            plan["target_fields"] = product_intent.get("target_fields") or plan.get("target_fields")
            if product_intent.get("action_type") == "improve":
                plan["task_type"] = "improve_catalog"
    elif len(explicit_product_matches) > 1:
        extracted_names = extract_explicit_product_names(message)
        is_multi_product_workflow = (
            bool(extracted_names)
            or plan.get("task_type") in {"improve_catalog", "catalog_improvement", "audit_catalog", "product_suggestions"}
            or plan.get("scope") == "selected_products"
        )
        if not is_multi_product_workflow and plan.get("task_type") != "compare_products":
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
        plan["task_type"] = "improve_catalog"
        if unmatched_items:
            plan["unmatched_products"] = unmatched_items

    if not plan.get("product_names"):
        extracted_names = extract_explicit_product_names(message)
        if extracted_names:
            plan["product_names"] = extracted_names
            if len(extracted_names) > 1:
                plan["scope"] = "selected_products"
                plan["task_type"] = plan.get("task_type") or "improve_catalog"
    product_names = plan.get("product_names") or []
    refers_to_saved_selection = (
        not explicit_product_match
        and not product_names
        and bool(re.search(
            r"\b(this|that|same|first|second|third|next|remaining|selected|these|those|all)\b",
            normalize_message_fn(message),
        ))
    )
    if refers_to_saved_selection:
        product_names = []
    product_id_in_message = re.search(
       r"\b(?:(?:shopify\s+)?product\s+|numeric\s+)?id\s*[:#]?\s*(\d{6,})\b",
        message,
        re.IGNORECASE,
    )
    # Explicit UI Scope and Target Fields take precedence
    if scope:
        plan["scope"] = scope
        plan["task_type"] = "improve_catalog"
        if scope == "all_products":
            plan["product_id"] = None
            plan["product_names"] = []
            plan["resolved_products"] = []
        elif scope == "specific_product" and product_ids:
            plan["product_id"] = product_ids[0]
            plan["selected_product_ids"] = [product_ids[0]]
            plan["resolved_products"] = [{"product_id": product_ids[0], "product_title": None}]
            plan["requires_research"] = False
        elif scope == "selected_products" and product_ids:
            plan["selected_product_ids"] = product_ids
            plan["resolved_products"] = [{"product_id": pid, "product_title": None} for pid in product_ids]
            plan["requires_research"] = False

    if target_fields:
        plan["target_fields"] = target_fields
        if len(target_fields) >= 3 or (
            {"descriptionHtml", "seo", "tags", "title", "media"}.issubset(set(target_fields))
        ):
            plan["improvement_type"] = "combined"
        elif "descriptionHtml" in target_fields and "seo" in target_fields:
            plan["improvement_type"] = "description_and_seo"
        elif "descriptionHtml" in target_fields:
            plan["improvement_type"] = "description"
        elif "seo" in target_fields:
            plan["improvement_type"] = "seo"
        elif "tags" in target_fields:
            plan["improvement_type"] = "tags"
        elif "title" in target_fields:
            plan["improvement_type"] = "title"
        elif "media" in target_fields:
            plan["improvement_type"] = "image"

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
        # If the user requested an improvement across a category or keyword (e.g. 'Improve description for pots'),
        # resolve the matched products into a selected-products workflow rather than halting with a 'choose one' prompt.
        if ambiguous_matches and len(product_names) == 1 and plan.get("task_type") in {"improve_catalog", "audit_catalog", "product_suggestions"}:
            choices = [
                candidate
                for match in ambiguous_matches
                for candidate in match.get("matches", [])
            ]
            seen_choice_ids = set()
            unique_choices = []
            for c in choices:
                cid = c.get("product_id")
                if cid and cid not in seen_choice_ids:
                    seen_choice_ids.add(cid)
                    unique_choices.append({
                        "product_id": cid,
                        "product_title": c.get("product_title") or "Untitled product",
                    })
            if unique_choices:
                plan["resolved_products"] = unique_choices
                plan["selected_product_ids"] = [c["product_id"] for c in unique_choices]
                plan["scope"] = "selected_products"
                plan["task_type"] = "improve_catalog"
                plan["category_keyword"] = product_names[0]
                ambiguous_matches = []

        if ambiguous_matches:
            choices = [
                candidate
                for match in ambiguous_matches
                for candidate in match.get("matches", [])
            ]
            plan["product_selection_action"] = plan.get("task_type")
            if seo_mode:  # seo-mode-flow
                plan["seo_mode"] = seo_mode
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

        resolved_products = [
            {
                "product_id": match["product_id"],
                "product_title": match["product_title"],
            }
            for match in matches
            if isinstance(match, dict) and match.get("product_id")
        ]
        if not resolved_products:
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

        if missing_names:
            plan["unmatched_products"] = missing_names

        plan["resolved_products"] = resolved_products
        plan["selected_product_ids"] = [
            item["product_id"] for item in resolved_products
        ]
        if len(resolved_products) == 1 and not missing_names:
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

    is_catalog_wide_request = bool(
        plan.get("scope") == "all_products"
        or plan.get("task_type") in {"audit_catalog", "catalog_improvement"}
        or re.search(
            r"\b(all|entire|whole|every)\s+(?:catalog|store|inventory|products?|items?)\b|\ball\s+products\b",
            normalize_message_fn(message),
        )
    )

    refers_to_saved_group = bool(
        not is_catalog_wide_request
        and not plan.get("resolved_products")
        and not plan.get("product_names")
        and not product_names
        and re.search(
            r"\b(remaining|these|those|selected|same)\s+(?:the\s+)?(?:\d+\s+)?products?\b|"
            r"\ball\s+(?:of\s+)?(?:these|those|the\s+selected)\s+products?\b|"
            r"\b(?:improve|prepare|research)\s+(?:these|those|selected|remaining)\b",
            normalize_message_fn(message),
        )
    )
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
        not is_catalog_wide_request
        and intent == "product_request"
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
        if seo_mode:  # seo-mode-flow
            selection_plan["seo_mode"] = seo_mode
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

    explicit_context_reference = (
        not is_catalog_wide_request
        and (
            bool(re.search(
                r"\b(this product|that product|same product|selected product|first product|next product|it)\b",
                normalize_message_fn(message),
            ))
            or implicit_product_context
        )
    )
    if not is_catalog_wide_request and not plan.get("product_id") and explicit_context_reference:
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

    if seo_mode:  # seo-mode-flow
        plan["seo_mode"] = seo_mode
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