"""Execute a planned task and persist its result."""


def _apply_audit_filters(audit_results: list, field_filters: dict) -> list:
    if not field_filters:
        return audit_results

    matching = []
    for product in audit_results:
        if not isinstance(product, dict):
            continue
        fields = product.get("fields") or []
        statuses = {
            item.get("field"): item.get("status")
            for item in fields
            if isinstance(item, dict)
        }
        if all(statuses.get(field) == status for field, status in field_filters.items()):
            matching.append(product)
    return matching


async def execute_planned_task(
    message: str,
    conversation_id: str,
    plan: dict,
    task_id: str,
    *,
    update_task_fn,
    audit_catalog_tool_fn,
    prioritize_description_products_fn,
    extract_product_limit_fn,
    inspect_product_tool_fn,
    get_suggestions_tool_fn,
    save_message_fn,
    create_shopify_facts_proposal_fn=None,
):
    try:

        task_type = plan["task_type"]

        # ----------------------------------------------
        # 5. Catalog audit and improvement workflow
        # ----------------------------------------------

        if task_type in {"audit_catalog", "improve_catalog"}:

            if (
                task_type == "improve_catalog"
                and isinstance(plan.get("resolved_products"), list)
                and plan["resolved_products"]
            ):
                candidates = [
                    {
                        "product_id": str(item["product_id"]),
                        "product_title": item.get("product_title") or "Selected product",
                        "priority": "merchant_selected",
                        "reason": "Resolved from the merchant's exact Shopify product name.",
                    }
                    for item in plan["resolved_products"]
                    if isinstance(item, dict) and item.get("product_id")
                ]
                audit_results = []
                audit_summary = None
            elif (
                task_type == "improve_catalog"
                and plan.get("scope") == "specific_product"
                and plan.get("product_id")
            ):
                candidates = [{
                    "product_id": str(plan["product_id"]),
                    "product_title": plan.get("context_product_title") or "Selected product",
                    "priority": "selected",
                    "reason": "Selected from the current conversation context.",
                }]
                audit_results = []
                audit_summary = None
            elif (
                task_type == "audit_catalog"
                and plan.get("scope") == "specific_product"
                and plan.get("product_id")
            ):
                update_task_fn(task_id, "auditing")
                inspection = await inspect_product_tool_fn(
                    str(plan["product_id"])
                )
                readiness = (
                    inspection.get("readiness")
                    if isinstance(inspection, dict)
                    else inspection
                )
                audit_results = [readiness]
                candidates = []
                audit_summary = None
            else:
                update_task_fn(task_id, "auditing")
                report = await audit_catalog_tool_fn()
                audit_results = report.get("results", [])
                candidates = prioritize_description_products_fn(audit_results) if task_type == "improve_catalog" else []
                requested_limit = extract_product_limit_fn(
                    message,
                    default=len(candidates),
                    maximum=50,
                )
                if task_type == "improve_catalog" and plan.get("scope") != "specific_product":
                    candidates = candidates[:requested_limit]
                    plan["product_limit"] = requested_limit
                audit_summary = {
                    "total_products": len(audit_results),
                    "products_with_issues": sum(1 for item in audit_results if not item.get("is_ready", False)),
                    "products_with_description_issues": len(candidates),
                }

            if task_type == "improve_catalog":

                if (
                    plan.get("scope") == "specific_product"
                    and candidates
                    and create_shopify_facts_proposal_fn
                ):
                    candidate = candidates[0]
                    proposal = await create_shopify_facts_proposal_fn(
                        candidate["product_id"],
                        task_id=task_id,
                        conversation_id=conversation_id,
                    )
                    proposal_summary = {
                        "proposal_id": proposal.get("proposal_id"),
                        "product_id": proposal.get("product_id"),
                        "product_title": proposal.get("product_title"),
                        "approval_status": proposal.get("approval_status"),
                        "lifecycle_status": proposal.get(
                            "lifecycle_status",
                            proposal.get("approval_status"),
                        ),
                        "proposal_version": proposal.get("proposal_version", 1),
                        "research_status": proposal.get("research_status", "not_requested"),
                        "evidence_status": proposal.get("evidence_status", "shopify_data_only"),
                        "current_values": proposal.get("current_values", {}),
                        "proposed_updates": proposal.get("proposed_updates", {}),
                        "evidence": proposal.get("evidence", {}),
                        "research": proposal.get("research", {}),
                        "missing_information": proposal.get("missing_information", []),
                        "explanations": proposal.get("explanations", []),
                        "field_reasons": proposal.get("field_reasons", {}),
                        "audit": proposal.get("audit", {}),
                    }
                    if proposal.get("approval_status") == "pending":
                        result = {
                            "task_type": "improve_catalog",
                            "message": (
                                f"I prepared a Shopify-data-only proposal for "
                                f"{proposal.get('product_title') or candidate['product_title']}. "
                                "Review the current and proposed values. No external research "
                                "was used and no Shopify changes were made."
                            ),
                            "description_candidates": candidates,
                            "current_candidate_index": 0,
                            "current_product_id": candidate["product_id"],
                            "current_product_title": proposal.get("product_title") or candidate["product_title"],
                            "current_proposal_id": proposal.get("proposal_id"),
                            "proposals": [proposal_summary],
                            "failures": [],
                            "next_action": "merchant_review_and_individual_proposal_approval",
                            "research_started": False,
                            "shopify_updated": False,
                            "approval_required": True,
                            "remaining_products": max(0, len(candidates) - 1),
                        }
                        update_task_fn(task_id, "awaiting_proposal_approval", result)
                    else:
                        result = {
                            "task_type": "improve_catalog",
                            "message": (
                                f"I could not safely prepare a Shopify-data-only proposal for "
                                f"{candidate['product_title']}. "
                                + " ".join(proposal.get("missing_information", []))
                                + " You can provide those facts or explicitly approve external research."
                            ),
                            "description_candidates": candidates,
                            "current_candidate_index": 0,
                            "current_product_id": candidate["product_id"],
                            "current_product_title": candidate["product_title"],
                            "proposals": [],
                            "failures": [],
                            "missing_information": proposal.get("missing_information", []),
                            "evidence": proposal.get("evidence", {}),
                            "research": proposal.get("research", {}),
                            "next_action": "merchant_provide_information_or_approve_research",
                            "research_started": False,
                            "shopify_updated": False,
                            "approval_required": True,
                        }
                        update_task_fn(task_id, "awaiting_research_permission", result)

                    save_message_fn(
                        task_id,
                        "agent",
                        result["message"],
                        conversation_id=conversation_id,
                    )
                    return {
                        "task_id": task_id,
                        "conversation_id": conversation_id,
                        "status": (
                            "awaiting_proposal_approval"
                            if proposal.get("approval_status") == "pending"
                            else "awaiting_research_permission"
                        ),
                        "plan": plan,
                        "result": result,
                    }

                result = {
                    "task_type": "improve_catalog",
                    "message": (
                        (
                            f"I selected {candidates[0].get('product_title') or 'the product'} "
                            "from our conversation. Would you like me to research it "
                            "and prepare one improvement proposal? No Shopify changes "
                            "will be made without separate approval."
                        )
                        if plan.get("scope") == "specific_product"
                        else (
                            f"I audited your catalog and found {len(candidates)} products "
                            "with description problems. Would you like me to research "
                            "these products and prepare improvement proposals? "
                            "I will handle one product at a time."
                        )
                    ),
                    **({"audit_summary": audit_summary} if audit_summary else {}),
                    "description_candidates": candidates,
                    "requested_limit": plan.get("product_limit", 1 if plan.get("scope") == "specific_product" else len(candidates)),
                    "next_action": "merchant_confirmation",
                    "approval_required": True,
                    "shopify_updated": False,
                }

                update_task_fn(
                    task_id,
                    "awaiting_research_permission",
                    result,
                )

            else:

                from app.agent.audit_summary import summarize_catalog_results
                catalog_summary = summarize_catalog_results(audit_results)
                field_filters = plan.get("field_filters") or {}
                if field_filters:
                    audit_results = _apply_audit_filters(
                        audit_results,
                        field_filters,
                    )
                audit_summary = summarize_catalog_results(audit_results)
                result = {
                    "task_type": "audit_catalog",
                    "message": (
                        f"I found {len(audit_results)} of "
                        f"{catalog_summary['total_products']} products matching "
                        "the requested catalog filters."
                        if field_filters
                        else (
                            f"Product audit complete for "
                            f"{audit_results[0].get('title') or 'the selected product'}."
                            if plan.get("scope") == "specific_product"
                            and audit_results
                            else "Your Shopify catalog audit is complete."
                        )
                    ),
                    "audit_summary": audit_summary,
                    "audit_results": audit_results,
                    "catalog_summary": catalog_summary,
                    "field_filters": field_filters,
                    "shopify_updated": False,
                }

                update_task_fn(
                    task_id,
                    "completed",
                    result,
                )

        # ----------------------------------------------
        # 6. Inspect one product
        # ----------------------------------------------

        elif task_type == "inspect_product":

            product_id = plan.get("product_id")

            if not product_id:

                result = {
                    "message": (
                        "Please provide the Shopify product ID "
                        "you want me to inspect."
                    ),
                    "shopify_updated": False,
                }

                update_task_fn(
                    task_id,
                    "awaiting_information",
                    result,
                )

            else:

                update_task_fn(task_id, "inspecting")

                product_report = await inspect_product_tool_fn(
                    product_id
                )

                result = {
                    "message": "Product inspection completed.",
                    "product": (
                        product_report.get("readiness")
                        if isinstance(product_report, dict)
                        else product_report
                    ),
                    **(
                        {"product_details": product_report["product"]}
                        if isinstance(product_report, dict)
                        and isinstance(product_report.get("product"), dict)
                        else {}
                    ),
                    "shopify_updated": False,
                }

                update_task_fn(
                    task_id,
                    "completed",
                    result,
                )

        # ----------------------------------------------
        # 7. Product-specific read-only suggestions
        # ----------------------------------------------

        elif task_type == "product_suggestions":

            product_id = plan.get("product_id")

            if not product_id:

                result = {
                    "message": "Please provide a Shopify product ID.",
                    "shopify_updated": False,
                }

                update_task_fn(
                    task_id,
                    "awaiting_information",
                    result,
                )

            else:

                update_task_fn(task_id, "analyzing")

                suggestions_report = await get_suggestions_tool_fn(
                    str(product_id)
                )

                result = {
                    "task_type": "product_suggestions",
                    "message": (
                        "Product improvement suggestions are ready."
                    ),
                    "product": suggestions_report,
                    "shopify_updated": False,
                    "approval_required": False,
                }

                update_task_fn(
                    task_id,
                    "completed",
                    result,
                )

        elif task_type == "compare_products":
            selected_products = plan.get("resolved_products") or []
            if len(selected_products) < 2:
                result = {
                    "message": (
                        "Please name at least two Shopify products to compare. "
                        "No product was selected automatically."
                    ),
                    "shopify_updated": False,
                }
                update_task_fn(task_id, "awaiting_information", result)
            else:
                comparisons = []
                for selected in selected_products:
                    inspection = await inspect_product_tool_fn(
                        str(selected["product_id"])
                    )
                    comparisons.append({
                        "product_id": str(selected["product_id"]),
                        "product_title": selected.get("product_title"),
                        "product_details": (
                            inspection.get("product")
                            if isinstance(inspection, dict)
                            else None
                        ),
                        "readiness": (
                            inspection.get("readiness")
                            if isinstance(inspection, dict)
                            else inspection
                        ),
                    })
                result = {
                    "task_type": "compare_products",
                    "message": (
                        f"Compared {len(comparisons)} Shopify products using "
                        "their current product details and readiness assessments."
                    ),
                    "products": comparisons,
                    "shopify_updated": False,
                }
                update_task_fn(task_id, "completed", result)

        # ----------------------------------------------
        # 8. General question
        # ----------------------------------------------

        elif task_type == "general_question":

            result = {
                "message": plan.get("merchant_response")
                or (
                    "I am your Shopify Commerce Readiness Agent. "
                    "I can audit products, identify description "
                    "problems, research product information and "
                    "prepare changes for your approval."
                ),
                "shopify_updated": False,
            }

            update_task_fn(
                task_id,
                "completed",
                result,
            )

        # ----------------------------------------------
        # 9. Unsupported instruction
        # ----------------------------------------------

        else:

            result = {
                "message": (
                    "I cannot perform this task yet. Please give me "
                    "a Shopify catalog or product improvement instruction."
                ),
                "shopify_updated": False,
            }

            update_task_fn(
                task_id,
                "unsupported",
                result,
            )

        # ----------------------------------------------
        # 10. Save and return response
        # ----------------------------------------------

        save_message_fn(
            task_id,
            "agent",
            result["message"],
            conversation_id=conversation_id,
            data=result,
        )

        if task_type == "improve_catalog":
            response_status = "awaiting_research_permission"

        elif (
            task_type == "inspect_product"
            and not plan.get("product_id")
        ):
            response_status = "awaiting_information"

        elif task_type == "unsupported":
            response_status = "unsupported"

        else:
            response_status = "completed"

        return {
            "task_id": task_id,
            "conversation_id": conversation_id,
            "status": response_status,
            "plan": plan,
            "result": result,
        }

    except Exception as exc:

        update_task_fn(
            task_id,
            "failed",
            {"error": str(exc)},
        )

        raise
