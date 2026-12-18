"""Execute a planned task and persist its result."""

import re

from app.agent.audit_summary import summarize_catalog_results
from app.agent.prioritizer import prioritize_products_for_target_fields


def _apply_audit_filters(audit_results: list, field_filters: dict) -> list:
    if not field_filters:
        return audit_results

    matching = []
    for product in audit_results:
        if not isinstance(product, dict):
            continue
        fields = product.get("fields") or []
        fields_by_name = {
            str(item.get("field", "")).casefold(): item
            for item in fields
            if isinstance(item, dict)
        }
        statuses = {
            k: str(v.get("status", "")).casefold()
            for k, v in fields_by_name.items()
        }

        matches_all = True
        for field, target_status in field_filters.items():
            normalized_field = str(field or "").casefold()
            target = str(target_status or "").casefold()
            if normalized_field == "seo" and target in {"issue", "ok"}:
                seo_has_issue = any(statuses.get(k) == "issue" for k in ("seo", "seo_title", "seo_description"))
                if (target == "issue" and not seo_has_issue) or (target == "ok" and seo_has_issue):
                    matches_all = False
                    break
                continue
            field_obj = fields_by_name.get(normalized_field)
            if not field_obj:
                matches_all = False
                break
            status = statuses.get(normalized_field)
            if target in {"issue", "ok"}:
                if status != target:
                    matches_all = False
                    break
            elif target == "missing":
                if normalized_field in {"description", "descriptionhtml"}:
                    if product.get("has_description") is True:
                        matches_all = False
                        break
                    val = field_obj.get("value")
                    text = val.get("text", "") if isinstance(val, dict) else str(val or "")
                    if re.sub(r"<[^>]*>", " ", text).strip():
                        matches_all = False
                        break
                elif normalized_field in {"images", "image"}:
                    if product.get("has_images") is True and product.get("images_count", 0) > 0:
                        matches_all = False
                        break
                    val = field_obj.get("value")
                    count = val.get("image_count", 0) if isinstance(val, dict) else 0
                    if count > 0:
                        matches_all = False
                        break
                elif status != "issue":
                    matches_all = False
                    break
            elif target == "weak":
                if normalized_field in {"description", "descriptionhtml"}:
                    if product.get("description_status") != "weak":
                        matches_all = False
                        break
                elif status != "issue":
                    matches_all = False
                    break
        if matches_all:
            matching.append(product)
    return matching


def _format_product_inspection_message(product_details: dict, readiness: dict) -> tuple[str, list[str], list[str], list[str]]:
    title = product_details.get("title") or readiness.get("title") or "Product"
    prod_id = product_details.get("id") or readiness.get("product_id") or ""
    numeric_id = str(prod_id).rstrip("/").split("/")[-1]
    score = readiness.get("readiness_score", 0)

    missing_items: list[str] = []
    weak_items: list[str] = []
    recommendations: list[str] = []

    # 1. Description assessment
    has_desc = readiness.get("has_description", False)
    desc_status = readiness.get("description_status")
    word_count = readiness.get("description_word_count", 0)
    if not has_desc or desc_status == "missing":
        missing_items.append("Product description is completely missing.")
        recommendations.append("Generate a rich, species-accurate product description based on verified facts.")
    elif desc_status == "weak" or word_count < 35:
        weak_items.append(f"Product description is brief or weak ({word_count} words; minimum 35 recommended).")
        recommendations.append("Expand the description with verified care instructions, dimensions, and botanical features.")

    # 2. Images and alt text assessment
    has_images = readiness.get("has_images", False)
    img_count = readiness.get("images_count", 0)
    images_nodes = (product_details.get("images") or {}).get("nodes", [])
    if not has_images or img_count == 0 or not images_nodes:
        missing_items.append("No product images found in Shopify.")
        recommendations.append("Add a high-resolution, species-authentic product image with descriptive accessibility alt text.")
    else:
        missing_alts = sum(1 for img in images_nodes if not (img.get("altText") or "").strip())
        if missing_alts > 0:
            weak_items.append(f"{missing_alts} of {len(images_nodes)} image(s) lack accessibility alt text.")
            recommendations.append("Add descriptive alt text to all product images for accessibility and image search optimization.")

    # 3. SEO assessment
    seo = product_details.get("seo") or {}
    seo_title = (seo.get("title") or "").strip()
    seo_desc = (seo.get("description") or "").strip()
    if not seo_title:
        missing_items.append("SEO title is missing.")
        recommendations.append("Add a search-engine-optimized SEO title (under 70 characters).")
    if not seo_desc:
        missing_items.append("SEO meta description is missing.")
        recommendations.append("Add an SEO meta description highlighting key benefits and search keywords.")

    # 4. Tags and Product Type assessment
    tags = product_details.get("tags") or []
    ptype = (product_details.get("productType") or "").strip()
    if not ptype:
        missing_items.append("Product type/category is missing.")
        recommendations.append("Assign a standardized product type.")
    if not tags:
        weak_items.append("Product has no organizational tags.")
        recommendations.append("Add relevant category and search tags.")

    lines = [
        f"### Product Readiness Inspection: **{title}**",
        f"**Shopify ID**: `{numeric_id}` (GID: `{prod_id}`) | **Readiness Score**: **{score}%**\n",
    ]

    if missing_items:
        lines.append("**Missing Information:**")
        for item in missing_items:
            lines.append(f"- ❌ {item}")
        lines.append("")

    if weak_items:
        lines.append("**Weak Content:**")
        for item in weak_items:
            lines.append(f"- ⚠️ {item}")
        lines.append("")

    if recommendations:
        lines.append("**Improvement Recommendations:**")
        for rec in recommendations:
            lines.append(f"- 💡 {rec}")
        lines.append("")

    if not missing_items and not weak_items:
        lines.append("✨ All primary content fields (description, images, alt text, SEO, and tags) meet readiness standards!\n")

    lines.append(
        "**Which issues would you like me to improve?**\n"
        "You can tell me:\n"
        "- *'Improve image and description'*\n"
        "- *'Improve description'*\n"
        "- *'Suggest a better image'*\n"
        "- *'Improve SEO'*\n"
        "- *'Fix all issues'*"
    )

    return "\n".join(lines), missing_items, weak_items, recommendations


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
                _seen_rpids: set[str] = set()
                candidates = []
                for item in plan["resolved_products"]:
                    if not isinstance(item, dict) or not item.get("product_id"):
                        continue
                    _npid = str(item["product_id"]).rstrip("/").split("/")[-1].strip()
                    if not _npid or _npid in _seen_rpids:
                        continue
                    _seen_rpids.add(_npid)
                    candidates.append({
                        "product_id": str(item["product_id"]),
                        "product_title": item.get("product_title") or (item.get("product") or {}).get("title") or f"Product #{_npid}",
                        "priority": "merchant_selected",
                        "reason": "Resolved from the merchant's exact Shopify product name.",
                        "product": item.get("product"),
                    })
                audit_results = []
                audit_summary = None
            elif (
                task_type == "improve_catalog"
                and plan.get("scope") == "specific_product"
                and plan.get("product_id")
            ):
                candidates = [{
                    "product_id": str(plan["product_id"]),
                    "product_title": plan.get("context_product_title") or str(plan["product_id"]).split("/")[-1],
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
                if task_type == "improve_catalog":
                    target_fields = plan.get("target_fields") or []
                    # Check if merchant message specifies an exact issue filter (e.g. missing descriptions vs weak descriptions)
                    from app.agent.catalog.issue_report import issue_filter_from_message
                    from app.agent.catalog.issue_analyzer import matches_issue_filter
                    explicit_issue_filter = issue_filter_from_message(message)

                    _preserve_order = bool(plan.get("improvement_type") == "combined" or plan.get("scope") == "all_products")
                    if explicit_issue_filter and explicit_issue_filter in {"missing_description", "weak_description", "description", "seo", "image", "tags", "title"}:
                        filtered_audit = [p for p in audit_results if matches_issue_filter(p, explicit_issue_filter)]
                        if target_fields:
                            candidates = prioritize_products_for_target_fields(filtered_audit, target_fields, preserve_order=_preserve_order)
                        else:
                            candidates = prioritize_description_products_fn(filtered_audit)
                    elif target_fields:
                        candidates = prioritize_products_for_target_fields(audit_results, target_fields, preserve_order=_preserve_order)
                    else:
                        candidates = prioritize_description_products_fn(audit_results)
                else:
                    candidates = []

                has_explicit_limit = bool(re.search(r"\b(\d+)\s+products?\b", message, re.IGNORECASE))
                max_allowed = len(candidates) if (plan.get("scope") == "all_products" and not has_explicit_limit) else 50
                requested_limit = extract_product_limit_fn(
                    message,
                    default=len(candidates),
                    maximum=max(max_allowed, 1) if candidates else 50,
                )
                if task_type == "improve_catalog" and plan.get("scope") != "specific_product":
                    candidates = candidates[:requested_limit]
                    plan["product_limit"] = requested_limit
                full_catalog_summary = summarize_catalog_results(audit_results)
                audit_summary = {
                    **full_catalog_summary,
                    "target_fields": plan.get("target_fields") or [],
                    "matching_candidates_count": len(candidates),
                    "affected_products_count": len(candidates),
                }

            if task_type == "improve_catalog":

                if candidates and create_shopify_facts_proposal_fn:
                    imp_type = plan.get("improvement_type")
                    tgt_fields = plan.get("target_fields") or ["descriptionHtml"]

                    if (imp_type == "missing_information" or tgt_fields == ["missing_information"]) and candidates:
                        target_candidates = [candidates[0]] if plan.get("scope") == "specific_product" else candidates
                        missing_reports = []
                        from app.agent_guides.missing_info import classify_product_field_completeness
                        status_icons = {
                            "present": "✅ Present",
                            "missing": "❌ Missing",
                            "incomplete": "⚠️ Incomplete",
                            "conflicting": "🛑 Conflicting",
                        }
                        for candidate in target_candidates:
                            prod_id = candidate["product_id"]
                            inspection = await inspect_product_tool_fn(prod_id)
                            prod_details = inspection.get("product") if isinstance(inspection, dict) else (inspection or {})
                            if not prod_details or not isinstance(prod_details, dict):
                                prod_details = {"id": prod_id, "title": candidate.get("product_title")}
                            comp = classify_product_field_completeness(prod_details)
                            report_lines = [
                                f"### Missing Information Report: **{comp.get('product_title') or candidate.get('product_title')}**",
                                f"**Product ID:** `{prod_id}`",
                                "",
                                "**Field Completeness Assessment:**",
                            ]
                            for field_name, f_data in comp.get("field_classifications", {}).items():
                                label = field_name.replace("_", " ").title()
                                st = f_data.get("status", "unknown")
                                st_display = status_icons.get(st, st)
                                val = f_data.get("value")
                                detail = f" — *{val[:60]}...*" if (val and len(str(val)) > 60) else (f" — *{val}*" if val else "")
                                if "count" in f_data:
                                    detail = f" ({f_data['count']} items)"
                                report_lines.append(f"- **{label}:** {st_display}{detail}")

                            if comp.get("unverified_facts_missing"):
                                report_lines.append("\n**Unverified Specification Gaps:**")
                                for gap in comp.get("unverified_facts_missing", []):
                                    report_lines.append(f"- ℹ️ {gap}")

                            if comp.get("conflict", {}).get("conflict"):
                                report_lines.append(f"\n**Critical Conflict:** 🛑 {comp['conflict']['reason']}")

                            report_lines.append(f"\n**Readiness Decision:** {comp.get('summary_reason')}")
                            missing_reports.append("\n".join(report_lines))

                        combined_report = "\n\n---\n\n".join(missing_reports)
                        task_msg = combined_report
                        task_status = "completed"
                        result = {
                            "task_type": "improve_catalog",
                            "improvement_type": "missing_information",
                            "target_fields": ["missing_information"],
                            "message": task_msg,
                            "description_candidates": candidates,
                            "current_candidate_index": 0,
                            "current_product_id": candidates[0]["product_id"] if candidates else None,
                            "current_product_title": candidates[0].get("product_title") if candidates else None,
                            "proposals": [],
                            "total_products_found": len(audit_results) if audit_results else len(candidates),
                            "total_selected": len(candidates),
                            "products_inspected": len(target_candidates),
                            "products_needing_improvement": len(candidates),
                            "proposals_prepared": 0,
                            "next_action": "none",
                            "shopify_updated": False,
                            "approval_required": False,
                            **({"audit_summary": audit_summary} if audit_summary else {}),
                        }
                        update_task_fn(task_id, task_status, result)
                        save_message_fn(task_id, "agent", task_msg, conversation_id=conversation_id, data=result)
                        return {
                            "task_id": task_id,
                            "conversation_id": conversation_id,
                            "status": task_status,
                            "plan": plan,
                            "result": result,
                        }

                    target_candidates = [candidates[0]] if plan.get("scope") == "specific_product" else candidates

                    # If this is a bulk catalog improvement task (multi-product), delegate batch processing through BulkJobService
                    if plan.get("scope") != "specific_product" and len(candidates) > 1:
                        from app.services.bulk_job_service import BulkJobService, DEFAULT_BULK_BATCH_SIZE
                        from app.agent.task_manager import get_task
                        from app.key_usage.context import current_shop_domain
                        task_record = get_task(task_id) or {}
                        app_id = task_record.get("application_id")
                        store_domain = task_record.get("store") or current_shop_domain.get()
                        if not store_domain:
                            raise ValueError("Authenticated store context is required for bulk catalog improvement.")

                        job = BulkJobService.create_or_resume_bulk_job(
                            task_id=task_id,
                            conversation_id=conversation_id,
                            store=store_domain,
                            application_id=app_id,
                            improvement_type=imp_type,
                            target_fields=tgt_fields,
                            candidates=candidates,
                            batch_size=DEFAULT_BULK_BATCH_SIZE,
                        )

                        batch_res = await BulkJobService.process_next_batch(
                            job["job_id"],
                            create_proposal_fn=create_shopify_facts_proposal_fn,
                            message=message,
                        )

                        job = batch_res.get("job") or job
                        proposals_list = batch_res.get("batch_proposals", [])
                        batch_skipped_ineligible = batch_res.get("batch_skipped_ineligible") or []
                        inspected_count = job.get("current_index", len(proposals_list))
                        already_good_count = sum(
                            1 for p in proposals_list
                            if isinstance(p, dict) and (p.get("approval_status") == "already_good" or p.get("is_already_good"))
                        )
                        needing_info_count = len(job.get("needing_info_product_ids", []))
                        failed_count = len(job.get("failed_product_ids", []))
                        prepared_count = len(job.get("completed_product_ids", []))

                        # Backfill real product titles on candidates from proposals / tracking / skipped items
                        _title_by_pid = {}
                        for p in proposals_list:
                            if isinstance(p, dict) and p.get("product_id") and p.get("product_title"):
                                _title_by_pid[str(p["product_id"]).rstrip("/").split("/")[-1]] = p["product_title"]
                        for s in batch_skipped_ineligible:
                            if isinstance(s, dict) and s.get("product_id") and s.get("product_title"):
                                _title_by_pid.setdefault(str(s["product_id"]).rstrip("/").split("/")[-1], s["product_title"])
                        for _trk_pid, _trk in (job.get("product_tracking") or {}).items():
                            if isinstance(_trk, dict) and _trk.get("product_title"):
                                _title_by_pid.setdefault(str(_trk_pid).rstrip("/").split("/")[-1], _trk["product_title"])
                        for cand in candidates:
                            _cnid = str(cand.get("product_id") or "").rstrip("/").split("/")[-1]
                            if _cnid in _title_by_pid and (not cand.get("product_title") or cand.get("product_title") in {"Selected product", f"Product #{_cnid}"}):
                                cand["product_title"] = _title_by_pid[_cnid]
                                cand["title"] = _title_by_pid[_cnid]
                    else:
                        proposals_list = []
                        inspected_count = 0
                        already_good_count = 0
                        needing_info_count = 0
                        failed_count = 0

                        for candidate in target_candidates:
                            inspected_count += 1
                            try:
                                proposal_kwargs = {
                                    "task_id": task_id,
                                    "conversation_id": conversation_id,
                                    "improvement_type": imp_type,
                                    "target_fields": tgt_fields,
                                    "message": message,
                                }
                                if candidate.get("product"):
                                    proposal_kwargs["product_data"] = candidate["product"]
                                if plan.get("seo_mode"):
                                    proposal_kwargs["seo_mode"] = plan["seo_mode"]
                                try:
                                    proposal = await create_shopify_facts_proposal_fn(
                                        candidate["product_id"],
                                        **proposal_kwargs,
                                    )
                                except TypeError:
                                    proposal_kwargs.pop("product_data", None)
                                    proposal = await create_shopify_facts_proposal_fn(
                                        candidate["product_id"],
                                        **proposal_kwargs,
                                    )
                                proposal_summary = {
                                    "proposal_id": proposal.get("proposal_id"),
                                    "product_id": proposal.get("product_id"),
                                    "product_title": proposal.get("product_title") or candidate.get("product_title"),
                                    "improvement_type": proposal.get("improvement_type") or imp_type,
                                    "target_fields": proposal.get("target_fields") or tgt_fields,
                                    "approval_status": proposal.get("approval_status"),
                                    "lifecycle_status": proposal.get(
                                        "lifecycle_status",
                                        proposal.get("approval_status"),
                                    ),
                                    "proposal_version": proposal.get("proposal_version", 1),
                                    "updated_at": proposal.get("updated_at"),
                                    "research_status": proposal.get("research_status", "not_requested"),
                                    "evidence_status": proposal.get("evidence_status", "shopify_data_only"),
                                    "current_values": proposal.get("current_values", {}),
                                    "proposed_updates": proposal.get("proposed_updates", {}),
                                    "before_and_after": proposal.get("before_and_after", {}),
                                    "evidence": proposal.get("evidence", {}),
                                    "research": proposal.get("research", {}),
                                    "missing_information": proposal.get("missing_information", []),
                                    "explanations": proposal.get("explanations", []),
                                    "field_reasons": proposal.get("field_reasons", {}),
                                    "seo_metadata": proposal.get("seo_metadata", {}),
                                    "keyword_research": proposal.get("keyword_research", {}),
                                    "audit": proposal.get("audit", {}),
                                    "generation_prompt": proposal.get("generation_prompt") or proposal.get("prompt"),
                                    "prompt": proposal.get("prompt") or proposal.get("generation_prompt"),
                                    "negative_prompt": proposal.get("negative_prompt"),
                                    "alt_text": proposal.get("alt_text"),
                                    "image_status": proposal.get("image_status"),
                                    "prompt_status": proposal.get("prompt_status", "Prompt Generated"),
                                    "is_read_only": proposal.get("is_read_only", False),
                                    "shopify_admin_url": proposal.get("shopify_admin_url"),
                                    "image_analysis": proposal.get("image_analysis"),
                                    "generated_image": proposal.get("generated_image"),
                                    "category_proposal": proposal.get("category_proposal"),
                                    "alt_text_proposals": proposal.get("alt_text_proposals") or [],
                                    "extras_notes": proposal.get("extras_notes") or [],
                                    "downgrade_message": proposal.get("downgrade_message"),
                                    "validation_failed": bool(proposal.get("validation_failed")),
                                    "reason": proposal.get("reason"),
                                }
                                _cand_prod = candidate.get("product") or {}
                                _cand_imgs = _cand_prod.get("images")
                                _has_existing_img = bool(
                                    proposal_summary.get("current_image_urls")
                                    or (_cand_prod.get("featuredImage") or {}).get("url")
                                    or (isinstance(_cand_imgs, dict) and _cand_imgs.get("nodes"))
                                    or (isinstance(_cand_imgs, list) and _cand_imgs)
                                )
                                if (
                                    imp_type == "combined"
                                    and not _has_existing_img
                                    and proposal_summary.get("generation_prompt")
                                    and not proposal_summary.get("generated_image")
                                ):
                                    try:
                                        from bson import ObjectId
                                        from app.services.merchant_image_generator.service import (
                                            generate_and_store_product_image,
                                            build_alt_text_from_summary,  # option-b
                                        )
                                        from app.db.mongodb import proposal_collection

                                        _img_task = {}
                                        try:
                                            from app.agent.task_manager import get_task
                                            _img_task = get_task(task_id) or {}
                                        except Exception:
                                            _img_task = {}
                                        from app.core.config import settings as _img_settings
                                        from app.key_usage.context import current_shop_domain as _img_ctx_shop
                                        _img_store_domain = (
                                            locals().get("store_domain")
                                            or locals().get("shop_domain")
                                            or _img_task.get("store")
                                            or _img_ctx_shop.get()
                                        )
                                        if not _img_store_domain:
                                            raise RuntimeError("Store could not be verified for image generation.")

                                        from app.services.image_prompt_builder import build_safe_object_prompt
                                        _safe_cat = ""
                                        if isinstance(proposal_summary.get("category_proposal"), dict):
                                            _safe_cat = str((proposal_summary["category_proposal"].get("proposed") or {}).get("fullName") or "")
                                        _safe_ptype = str((proposal_summary.get("current_values") or {}).get("productType") or "")
                                        img_res = await generate_and_store_product_image(
                                            prompt=proposal_summary["generation_prompt"],
                                            store_id=_img_store_domain,
                                            product_id=str(proposal_summary["product_id"]),
                                            fallback_prompt=build_safe_object_prompt(
                                                proposal_summary.get("product_title") or "Product",
                                                product_type=_safe_ptype,
                                                category=_safe_cat,
                                            ),
                                        )
                                        file_id = img_res["file_id"]
                                        gen_img = {
                                            "image_id": file_id,
                                            "image_url": f"/api/v1/merchant-images/{file_id}",
                                            "product_id": img_res["product_id"],
                                            "product_title": proposal_summary.get("product_title") or "Product",
                                            "status": img_res.get("status", "generated_pending_merchant_approval"),
                                            "shopify_uploaded": False,
                                            "alt_text": proposal_summary.get("alt_text") or build_alt_text_from_summary(proposal_summary),
                                        }
                                        proposal_summary["generated_image"] = gen_img
                                        proposal_summary["is_read_only"] = False
                                        if proposal_summary.get("proposal_id") and ObjectId.is_valid(str(proposal_summary["proposal_id"])):
                                            proposal_collection.update_one(
                                                {"_id": ObjectId(str(proposal_summary["proposal_id"]))},
                                                {"$set": {"generated_image": gen_img, "is_read_only": False}},
                                            )
                                        elif not proposal_summary.get("proposal_id"):
                                            _dup_q = {
                                                "store": _img_store_domain,
                                                "product_id": proposal_summary.get("product_id"),
                                                "approval_status": "pending",
                                            }
                                            if task_id:
                                                _dup_q["task_id"] = task_id
                                            _ex_doc = proposal_collection.find_one(_dup_q)
                                            if _ex_doc:
                                                _persisted_id = str(_ex_doc["_id"])
                                                proposal_collection.update_one(
                                                    {"_id": _ex_doc["_id"]},
                                                    {"$set": {"generated_image": gen_img, "is_read_only": False}},
                                                )
                                            else:
                                                _ins = proposal_collection.insert_one({
                                                    "store": _img_store_domain,
                                                    "application_id": _img_task.get("application_id"),
                                                    "product_id": proposal_summary.get("product_id"),
                                                    "product_title": proposal_summary.get("product_title") or candidate.get("product_title"),
                                                    "improvement_type": proposal_summary.get("improvement_type") or imp_type or "combined",
                                                    "target_fields": proposal_summary.get("target_fields") or tgt_fields or [],
                                                    "approval_status": "pending",
                                                    "lifecycle_status": "pending",
                                                    "status": "pending",
                                                    "is_already_good": False,
                                                    "is_read_only": False,
                                                    "proposal_version": 1,
                                                    "proposed_updates": proposal_summary.get("proposed_updates") or {},
                                                    "current_values": proposal_summary.get("current_values") or {},
                                                    "generation_prompt": proposal_summary.get("generation_prompt"),
                                                    "prompt": proposal_summary.get("prompt"),
                                                    "alt_text": proposal_summary.get("alt_text"),
                                                    "generated_image": gen_img,
                                                    **({"task_id": task_id} if task_id else {}),
                                                    **({"conversation_id": conversation_id} if conversation_id else {}),
                                                })
                                                _persisted_id = str(_ins.inserted_id)
                                            proposal_summary["proposal_id"] = _persisted_id
                                            proposal_summary["approval_status"] = "pending"
                                            proposal_summary["lifecycle_status"] = "pending"
                                            proposal_summary["status"] = "pending"
                                            proposal["proposal_id"] = _persisted_id
                                            proposal["approval_status"] = "pending"
                                    except Exception as img_exc:
                                        proposal_summary["generated_image_error"] = str(img_exc) or "Could not generate product image."
                                _has_prop_changes = bool(
                                    proposal.get("proposed_updates")
                                    or proposal.get("category_proposal")
                                    or proposal.get("alt_text_proposals")
                                    or proposal_summary.get("generated_image")
                                )
                                if proposal.get("approval_status") == "pending" and _has_prop_changes:
                                    proposals_list.append(proposal_summary)
                                elif proposal.get("improvement_type") == "image" or proposal.get("target_fields") == ["media"]:
                                    proposals_list.append(proposal_summary)
                                elif proposal.get("approval_status") == "validation_failed":
                                    failed_count += 1
                                    proposal_summary["status"] = "failed"
                                    if not proposal_summary.get("reason"):
                                        proposal_summary["reason"] = "; ".join(proposal_summary.get("missing_information") or []) or "SEO validation failed."
                                    proposals_list.append(proposal_summary)
                                elif proposal.get("approval_status") in {"needs_information", "conflicting_information"}:
                                    needing_info_count += 1
                                    proposal_summary["status"] = "needs_information"
                                    if not proposal_summary.get("reason"):
                                        proposal_summary["reason"] = "; ".join(proposal_summary.get("missing_information") or []) or "Missing required product details."
                                    proposals_list.append(proposal_summary)
                                elif proposal.get("approval_status") == "already_good" or proposal.get("is_already_good"):
                                    already_good_count += 1
                                    proposals_list.append(proposal_summary)
                                else:
                                    _no_prop_reason = (
                                        proposal.get("reason")
                                        or "; ".join(proposal.get("missing_information") or [])
                                        or "; ".join(proposal.get("explanations") or [])
                                        or "No actionable proposal could be generated."
                                    )
                                    failed_count += 1
                                    proposal_summary["approval_status"] = "failed"
                                    proposal_summary["lifecycle_status"] = "failed"
                                    proposal_summary["status"] = "failed"
                                    proposal_summary["reason"] = _no_prop_reason
                                    proposal_summary["error"] = _no_prop_reason
                                    proposals_list.append(proposal_summary)
                            except Exception as _prop_exc:
                                import logging as _logging_task
                                _logging_task.getLogger("uvicorn.error").warning(
                                    "Proposal generation failed for product %s: %s",
                                    candidate.get("product_id"),
                                    _prop_exc,
                                )
                                failed_count += 1
                                proposals_list.append({
                                    "proposal_id": None,
                                    "product_id": candidate.get("product_id"),
                                    "product_title": candidate.get("product_title") or "Product",
                                    "improvement_type": imp_type,
                                    "target_fields": tgt_fields,
                                    "approval_status": "failed",
                                    "lifecycle_status": "failed",
                                    "status": "failed",
                                    "proposed_updates": {},
                                    "reason": str(_prop_exc) or "Proposal generation failed.",
                                    "error": str(_prop_exc) or "Proposal generation failed.",
                                    "missing_information": [str(_prop_exc)] if str(_prop_exc) else [],
                                })

                        is_image_bulk = imp_type == "image" or tgt_fields == ["media"]
                        if is_image_bulk:
                            prepared_count = sum(1 for p in proposals_list if p.get("generation_prompt") or p.get("prompt"))
                        else:
                            prepared_count = sum(
                                1 for p in proposals_list
                                if (
                                    p.get("proposed_updates")
                                    or p.get("category_proposal")
                                    or p.get("alt_text_proposals")
                                    or p.get("generated_image")
                                )
                                and p.get("approval_status") == "pending"
                            )

                    if plan.get("scope") == "specific_product":
                        prod_title = (proposals_list[0].get('product_title') if proposals_list else candidates[0]['product_title'])
                        is_image_workflow = any(p.get("improvement_type") == "image" or p.get("target_fields") == ["media"] for p in proposals_list)
                        if is_image_workflow:
                            task_msg = (
                                f"I generated an AI e-commerce image generation prompt for **{prod_title}** based on its verified Shopify details. "
                                "You can copy the prompt below to generate product photography using your preferred external AI image tool."
                            )
                            task_status = "completed"
                        elif prepared_count > 0:
                            _downgrade_msg = next(
                                (p.get("downgrade_message") for p in proposals_list if p.get("downgrade_message")),
                                None,
                            )
                            task_msg = _downgrade_msg or (
                                f"I prepared an improvement proposal for {prod_title}. "
                                "Review the proposed updates below. "
                                "No Shopify changes have been made yet."
                            )
                            task_status = "awaiting_proposal_approval"
                        elif already_good_count > 0:
                            eval_note = ""
                            if proposals_list:
                                expl = proposals_list[0].get("explanations") or []
                                if expl:
                                    eval_note = f" {expl[0]}"
                            task_msg = (
                                f"The {prod_title} already meets high-quality readiness standards.{eval_note} "
                                "No changes are necessary."
                            )
                            task_status = "completed"
                        else:
                            _first_prop = proposals_list[0] if proposals_list else {}
                            if _first_prop.get("validation_failed") or _first_prop.get("approval_status") == "validation_failed":
                                task_msg = (
                                    f"I could not generate a valid SEO proposal for {prod_title}: "
                                    + (_first_prop.get("reason") or "; ".join(_first_prop.get("missing_information") or []) or "SEO validation failed.")
                                )
                                task_status = "completed"
                            else:
                                task_msg = (
                                    f"I could not safely prepare a Shopify-data-only proposal for {prod_title}. "
                                    + " ".join(_first_prop.get("missing_information", []))
                                )
                                task_status = "awaiting_information"
                    else:
                        fields_desc = " and ".join(
                            "Description" if f in {"descriptionHtml", "description"}
                            else "SEO" if f == "seo"
                            else "Title" if f == "title"
                            else "Tags" if f == "tags"
                            else "Image" if f in {"media", "image"}
                            else "Categories" if f in {"category", "categories"}
                            else "Alt text" if f in {"alt_text", "altText", "image_alt_text"}
                            else f
                            for f in tgt_fields
                        )
                        is_image_bulk = imp_type == "image" or tgt_fields == ["media"]
                        if is_image_bulk:
                            if failed_count == 0:
                                task_msg = (
                                    f"I inspected all {inspected_count} products with missing images and generated "
                                    f"{prepared_count} tailored e-commerce image prompts using verified Shopify details.\n\n"
                                    "Review and copy each prompt below to generate product photography using your preferred external tool."
                                )
                            else:
                                task_msg = (
                                    f"I inspected {inspected_count} products with missing images and generated "
                                    f"{prepared_count} image prompts. {failed_count} product(s) could not be processed.\n\n"
                                    "Review and copy the generated prompts below."
                                )
                            task_status = "completed"
                            try:
                                _gen_n = sum(1 for _p in (proposals_list or []) if isinstance(_p, dict) and _p.get("generated_image"))
                            except Exception:
                                _gen_n = 0
                            if _gen_n:
                                task_msg = (
                                    f"I inspected {inspected_count} products with missing images and generated {_gen_n} product images for your review.\n\n"
                                    "Each image is waiting for your approval and has not been uploaded to Shopify. Click Approve & Apply to Shopify on the images you want."
                                )
                        else:
                            remaining_count = max(0, len(candidates) - inspected_count)
                            if prepared_count > 0:
                                task_msg = (
                                    f"I inspected {inspected_count} products for {fields_desc}. "
                                    f"Prepared {prepared_count} improvement proposals using verified Shopify facts."
                                )
                                if already_good_count > 0:
                                    task_msg += f" {already_good_count} products already meet readiness standards."
                                if needing_info_count > 0:
                                    _ni_reasons = [
                                        f"{_p.get('product_title') or _p.get('product_id')}: {_p.get('reason') or '; '.join(_p.get('missing_information') or []) or 'missing details'}"
                                        for _p in (proposals_list or [])
                                        if isinstance(_p, dict) and _p.get("approval_status") in {"needs_information", "conflicting_information"}
                                    ]
                                    task_msg += f" {needing_info_count} product(s) need additional details" + (f" ({'; '.join(_ni_reasons[:3])})." if _ni_reasons else ".")
                                if failed_count > 0:
                                    _fail_reasons = [
                                        f"{_p.get('product_title') or _p.get('product_id')}: {_p.get('reason')}"
                                        for _p in (proposals_list or [])
                                        if isinstance(_p, dict) and (_p.get("validation_failed") or _p.get("approval_status") == "validation_failed") and _p.get("reason")
                                    ]
                                    task_msg += f" {failed_count} product(s) failed validation" + (f" ({'; '.join(_fail_reasons[:3])})." if _fail_reasons else ".")
                                task_msg += "\n\n"
                                if remaining_count > 0:
                                    task_msg += (
                                        f"Batch 1 prepared {prepared_count} improvement proposals ({remaining_count} remaining in job). "
                                        "Review and approve eligible proposals below, or click Next 10 Products to process the next batch. No Shopify changes have been made yet."
                                    )
                                else:
                                    task_msg += "Review and approve individual proposals below. No Shopify changes have been made yet."
                                task_status = "awaiting_proposal_approval"
                            elif needing_info_count > 0:
                                _info_lines = []
                                for _p in (proposals_list or []):
                                    if not isinstance(_p, dict):
                                        continue
                                    _st = str(_p.get("approval_status") or "").lower()
                                    if _st in {"needs_information", "conflicting_information", "validation_failed", "failed"}:
                                        _ptitle = _p.get("product_title") or _p.get("product_id") or "Product"
                                        _preason = (
                                            _p.get("reason")
                                            or _p.get("error")
                                            or ("; ".join(_p.get("missing_information") or []))
                                            or "Missing required product details."
                                        )
                                        _info_lines.append(f"- **{_ptitle}**: {_preason}")
                                task_msg = (
                                    f"I inspected {inspected_count} products for {fields_desc}, "
                                    f"and {needing_info_count} product(s) could not be completed:\n\n"
                                    + ("\n".join(_info_lines) if _info_lines else "Please provide the missing product details so I can prepare accurate proposals.")
                                )
                                task_status = "awaiting_information"
                            else:
                                _reason_lines = []
                                for _p in (proposals_list or []):
                                    if not isinstance(_p, dict):
                                        continue
                                    _ptitle = _p.get("product_title") or _p.get("product_id") or "Product"
                                    _preason = (
                                        _p.get("reason")
                                        or _p.get("error")
                                        or ("; ".join(_p.get("missing_information") or []))
                                        or ("; ".join(_p.get("explanations") or []))
                                    )
                                    if _preason:
                                        _reason_lines.append(f"- **{_ptitle}**: {_preason}")
                                _skipped_list = batch_skipped_ineligible if "batch_skipped_ineligible" in locals() else []
                                for _s in _skipped_list:
                                    if not isinstance(_s, dict):
                                        continue
                                    _stitle = _s.get("product_title") or _s.get("product_id") or "Product"
                                    _sreason = _s.get("reason") or "Skipped during eligibility check."
                                    _reason_lines.append(f"- **{_stitle}**: {_sreason}")
                                if _reason_lines:
                                    task_msg = (
                                        f"No {fields_desc} proposals could be generated for {inspected_count or len(candidates)} inspected products:\n\n"
                                        + "\n".join(_reason_lines)
                                    )
                                elif already_good_count > 0 and failed_count == 0:
                                    task_msg = (
                                        f"I inspected {inspected_count} products for {fields_desc}. "
                                        "All inspected products already meet high-quality commerce readiness standards."
                                    )
                                else:
                                    task_msg = (
                                        f"No {fields_desc} proposals were generated for the {inspected_count or len(candidates)} selected products."
                                    )
                                task_status = "completed"

                    _job_dict = job if ("job" in locals() and isinstance(job, dict)) else None
                    _batch_gate = (
                        batch_res.get("batch_gate")
                        if ("batch_res" in locals() and isinstance(batch_res, dict))
                        else None
                    )
                    _progress_counts = (
                        batch_res.get("counts")
                        if ("batch_res" in locals() and isinstance(batch_res, dict))
                        else None
                    )
                    result = {
                        "task_type": "improve_catalog",
                        "improvement_type": imp_type,
                        "target_fields": tgt_fields,
                        "message": task_msg,
                        "job_id": _job_dict.get("job_id") if _job_dict else None,
                        "batch_number": _job_dict.get("batch_number", 1) if _job_dict else None,
                        "batch_size": _job_dict.get("batch_size", 10) if _job_dict else None,
                        "batches": _job_dict.get("batches", []) if _job_dict else [],
                        "product_tracking": _job_dict.get("product_tracking", {}) if _job_dict else {},
                        **({"batch_gate": _batch_gate} if _batch_gate else {}),
                        **({"progress_counts": _progress_counts} if _progress_counts else {}),
                        "description_candidates": candidates,
                        "current_candidate_index": 0,
                        "current_product_id": candidates[0]["product_id"] if candidates else None,
                        "current_product_title": candidates[0].get("product_title") if candidates else None,
                        "current_proposal_id": proposals_list[0].get("proposal_id") if (proposals_list and proposals_list[0].get("proposed_updates")) else None,
                        "proposals": proposals_list,
                        "total_products_found": len(audit_results) if audit_results else len(candidates),
                        "total_selected": len(candidates),
                        "products_inspected": inspected_count,
                        "products_with_missing_information": needing_info_count,
                        "products_needing_improvement": len(candidates),
                        "proposals_prepared": prepared_count,
                        "products_already_good": already_good_count,
                        "products_needing_information": needing_info_count,
                        "products_requiring_merchant_information": needing_info_count,
                        "products_failed": failed_count,
                        "remaining_products": max(0, len(candidates) - inspected_count),
                        "is_incomplete": inspected_count < len(candidates),
                        "next_action": "merchant_review_and_individual_proposal_approval" if prepared_count > 0 else "none",
                        "shopify_updated": False,
                        "approval_required": prepared_count > 0,
                        **({"audit_summary": audit_summary} if audit_summary else {}),
                    }
                    update_task_fn(task_id, task_status, result)
                    save_message_fn(task_id, "agent", task_msg, conversation_id=conversation_id, data=result)
                    return {
                        "task_id": task_id,
                        "conversation_id": conversation_id,
                        "status": task_status,
                        "plan": plan,
                        "result": result,
                    }

                scope = plan.get("scope")
                category_keyword = plan.get("category_keyword")
                unmatched = plan.get("unmatched_products") or []
                unmatched_notice = ""
                if unmatched:
                    unmatched_notice = f" (Note: no matching Shopify products found for {', '.join(repr(m) for m in unmatched)})."

                if scope == "specific_product":
                    msg = (
                        f"I selected {candidates[0].get('product_title') or 'the product'} "
                        "from our conversation. Would you like me to research it "
                        "and prepare one improvement proposal? No Shopify changes "
                        "will be made without separate approval."
                    )
                elif category_keyword:
                    msg = (
                        f"I found {len(candidates)} products matching '{category_keyword}' in your Shopify catalog.{unmatched_notice} "
                        "Would you like me to research these products and prepare improvement proposals? "
                        "I will handle one product at a time."
                    )
                elif scope == "selected_products":
                    msg = (
                        f"I identified {len(candidates)} selected products in your Shopify catalog.{unmatched_notice} "
                        "Would you like me to research these products and prepare improvement proposals? "
                        "I will handle one product at a time."
                    )
                else:
                    msg = (
                        f"I audited your catalog and found {len(candidates)} products "
                        f"needing improvement.{unmatched_notice} Would you like me to research "
                        "these products and prepare improvement proposals? "
                        "I will handle one product at a time."
                    )

                result = {
                    "task_type": "improve_catalog",
                    "message": msg,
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

                readiness = (
                    product_report.get("readiness")
                    if isinstance(product_report, dict)
                    else (product_report or {})
                )
                product_details = (
                    product_report.get("product")
                    if isinstance(product_report, dict)
                    else {}
                )
                prod_title = product_details.get("title") or readiness.get("title") or "Product"
                formatted_message, missing_items, weak_items, recommendations = _format_product_inspection_message(
                    product_details,
                    readiness,
                )

                from app.agent.audit import audit_product_issues
                from app.agent.gemini_fix import get_individual_product_recommendations
                from app.agent.report import format_individual_report

                raw_prod = product_details if (product_details and isinstance(product_details, dict) and product_details.get("title")) else (readiness if isinstance(readiness, dict) else {})
                audit_res = audit_product_issues(raw_prod)
                confirmed_issues = audit_res.get("confirmed_issues", [])
                try:
                    gemini_recs = await get_individual_product_recommendations(raw_prod, confirmed_issues)
                except Exception as exc:
                    gemini_recs = []

                report_md = format_individual_report(audit_res, gemini_recs)

                result = {
                    "task_type": "inspect_product",
                    "report_type": "individual_report",
                    "message": report_md,
                    "report_markdown": report_md,
                    "product_id": str(product_id),
                    "product_title": audit_res.get("product_title") or prod_title,
                    "numeric_id": audit_res.get("numeric_id", ""),
                    "readiness_score": audit_res.get("readiness_score", 0),
                    "is_complete": audit_res.get("is_complete", False),
                    "confirmed_issues_count": len(confirmed_issues),
                    "total_inspected": 1,
                    "total_incomplete": 0 if audit_res.get("is_complete") else 1,
                    "total_confirmed_issues": len(confirmed_issues),
                    "audit": audit_res,
                    "recommendations": gemini_recs,
                    "current_product_id": str(product_id),
                    "current_product_title": prod_title,
                    "issue_count": len(confirmed_issues),
                    "is_ready": audit_res.get("is_complete", False),
                    "missing_items": missing_items,
                    "weak_items": weak_items,
                    "issues": readiness.get("issues", []),
                    "fields": readiness.get("fields", []),
                    "product": readiness,
                    "product_details": product_details,
                    "next_action": "merchant_select_improvements",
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
