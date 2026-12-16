import html
import re

from app.db.mongodb import database, proposal_collection
from app.schemas.shopify_connection import normalize_shop_domain

_PATTERN = re.compile(
    r"(approved|pushed|applied)\b.*\b(changes?|updates?|proposals?)"
    r"|\b(changes?|updates?|proposals?)\b.*\b(approved|pushed|applied)"
    r"|approval history|recently (updated|changed)",
    re.IGNORECASE,
)

# Proposals that were never approved are excluded.
_INCLUDED_APPROVAL = [
    "approved", "approving", "update_started",
    "verification_required", "verification_failed", "failed",
]
_INCLUDED_LIFECYCLE = [
    "approved", "completed", "verified", "mutation_in_progress",
    "verification_required", "verification_failed",
]


def is_approval_history_question(message: str) -> bool:
    return bool(_PATTERN.search(message or ""))


def _clean(value, limit=60):
    if value is None or value == "":
        return "Not recorded"
    text = re.sub(r"<[^>]+>", "", html.unescape(str(value))).replace("|", "/").strip()
    return text[:limit] + "..." if len(text) > limit else text


def _status_label(doc) -> str:
    life = doc.get("lifecycle_status")
    appr = doc.get("approval_status")
    if life == "verified":
        return "Verified in Shopify"
    if life == "completed":
        return "Pushed to Shopify"
    if appr == "verification_failed" or life == "verification_failed":
        return "Pushed, verification failed"
    if appr == "verification_required" or life == "verification_required":
        return "Pushed, awaiting verification"
    if appr == "failed":
        return "Push failed"
    if appr in ("update_started",) or life == "mutation_in_progress":
        return "Push in progress"
    return "Approved (not pushed yet)"


def get_approval_history(store: str, application_id=None, limit: int = 20) -> list[dict]:
    query = {
        "store": store,
        "$or": [
            {"approval_status": {"$in": _INCLUDED_APPROVAL}},
            {"lifecycle_status": {"$in": _INCLUDED_LIFECYCLE}},
        ],
    }
    if application_id:
        query["application_id"] = application_id

    rows = []
    cursor = proposal_collection.find(query).sort([("updated_at", -1), ("created_at", -1)]).limit(limit)
    for doc in cursor:
        product = doc.get("product_title") or doc.get("product_name") or str(doc.get("product_id", "Unknown"))
        when = doc.get("applied_at") or doc.get("verified_at") or doc.get("updated_at") or doc.get("created_at")
        date = when.strftime("%Y-%m-%d %H:%M") if hasattr(when, "strftime") else "Not recorded"
        status = _status_label(doc)

        current = doc.get("current_values") or {}
        proposed = doc.get("proposed_updates") or {}
        if proposed:
            for field, new_val in proposed.items():
                rows.append({"product": product, "field": field, "previous": _clean(current.get(field)),
                             "new": _clean(new_val), "status": status, "date": date})
        else:  # older flat-format proposals
            rows.append({"product": product, "field": "description",
                         "previous": _clean(doc.get("current_description")),
                         "new": _clean(doc.get("proposed_description")),
                         "status": status, "date": date})
    return rows


def format_approval_history(rows: list[dict]) -> str:
    if not rows:
        return "No approved changes were found for this store yet."
    lines = [
        "| Product | Field | Previous | New | Status | Date |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(f"| {_clean(r['product'], 40)} | {r['field']} | {r['previous']} | {r['new']} | {r['status']} | {r['date']} |")
    return "\n".join(lines)


def is_pending_proposals_question(message: str) -> bool:
    val = (message or "").strip().lower()
    return bool(
        re.search(
            r"\b(?:show|list|view|get|see|check|display|what are|find)\s+(?:(?:all|my|the)\s+)?pending\s+proposals?\b|"
            r"^(?:show\s+)?pending\s+proposals?[.?!]*$",
            val,
        )
        or (
            re.search(r"\bpending\s+proposals?\b", val)
            and not re.search(r"\b(approve|reject|accept|decline)\b", val)
        )
    )


def _extract_leaf_fields(doc: dict) -> list[str]:
    proposed = doc.get("proposed_updates") or {}
    if isinstance(proposed, dict) and proposed:
        fields: list[str] = []
        for k, v in proposed.items():
            if k == "seo" and isinstance(v, dict) and v:
                fields.extend(f"seo.{sub}" for sub in v.keys())
            else:
                fields.append(str(k))
        return fields
    if doc.get("target_fields"):
        return [str(f) for f in doc.get("target_fields") if f]
    if doc.get("mutation_fields"):
        return [str(f) for f in doc.get("mutation_fields") if f]
    return ["descriptionHtml"]


def build_approved_changes_payload(
    collection,
    store: str,
    application_id: str | None = None,
    *,
    audit_collection=None,
    bulk_job_collection=None,
) -> dict:
    try:
        norm_store = normalize_shop_domain(store)
    except Exception:
        norm_store = str(store).strip().lower()

    base_query: dict = {"store": norm_store}
    app_id_str = str(application_id).strip() if application_id is not None else None
    if app_id_str is not None:
        base_query["application_id"] = app_id_str

    approved_query = {
        **base_query,
        "$or": [
            {"approval_status": {"$in": _INCLUDED_APPROVAL}},
            {"lifecycle_status": {"$in": _INCLUDED_LIFECYCLE}},
        ],
    }

    pending_query = {
        **base_query,
        "approval_status": "pending",
    }

    rejected_query = {
        **base_query,
        "approval_status": {"$in": ["rejected", "declined"]},
    }

    cursor = collection.find(approved_query)
    if hasattr(cursor, "sort"):
        cursor = cursor.sort([("updated_at", -1), ("created_at", -1)])
    approved_docs = list(cursor)

    pending_docs = list(collection.find(pending_query))
    rejected_docs = list(collection.find(rejected_query))

    rows = []
    verified_product_ids: set[str] = set()
    verified_product_fields: set[tuple[str, str]] = set()
    failed_proposal_pids: set[str] = set()

    for doc in approved_docs:
        approval = str(doc.get("approval_status") or "").strip().lower()
        lifecycle = str(doc.get("lifecycle_status") or "").strip().lower()
        ver_result = str(doc.get("verification_result") or "").strip().lower()
        ver_status = str(doc.get("verification_status") or "").strip().lower()
        error_text = doc.get("verification_error") or doc.get("mutation_error") or doc.get("error") or ""

        is_failed = (
            approval in ("verification_failed", "failed")
            or lifecycle in ("verification_failed", "failed")
            or ver_result == "mismatch"
            or ver_status in ("failed", "verification_failed")
        )
        is_verification_required = (
            not is_failed
            and (
                approval == "verification_required"
                or lifecycle == "verification_required"
                or ver_result == "unverified"
                or ver_status == "verification_required"
            )
        )
        is_verified = (
            not is_failed
            and not is_verification_required
            and (
                lifecycle == "verified"
                or ver_result == "matched"
                or ver_status == "verified"
                or doc.get("verified") is True
                or (approval == "approved" and bool(doc.get("verified_at")) and ver_result != "unverified")
            )
        )

        if is_failed:
            status_label = doc.get("status_label") or "Failed"
            shopify_result = doc.get("shopify_result") or error_text or "Verification failed"
            verified = False
            if doc.get("product_id"):
                failed_proposal_pids.add(str(doc.get("product_id")))
        elif is_verification_required:
            status_label = doc.get("status_label") or "Verification required"
            shopify_result = doc.get("shopify_result") or error_text or "Verification required"
            verified = False
        elif is_verified:
            status_label = doc.get("status_label") or "Verified"
            shopify_result = doc.get("shopify_result") or "Successfully applied"
            verified = True
        else:
            status_label = doc.get("status_label") or "Approved (not verified)"
            if doc.get("shopify_result"):
                shopify_result = doc.get("shopify_result")
            elif approval in ("applied", "completed") or lifecycle in ("applied", "completed"):
                shopify_result = "Applied in Shopify (not verified)"
            else:
                shopify_result = "Approved — not yet verified in Shopify"
            verified = False

        proposed_updates = doc.get("proposed_updates") or {}
        if isinstance(proposed_updates, dict) and proposed_updates:
            updated_fields = list(proposed_updates.keys())
        elif doc.get("target_fields"):
            updated_fields = list(doc.get("target_fields"))
        elif doc.get("mutation_fields"):
            updated_fields = list(doc.get("mutation_fields"))
        else:
            updated_fields = ["descriptionHtml"]

        product_title = (
            doc.get("product_title")
            or doc.get("product_name")
            or doc.get("title")
            or "Product"
        )
        proposal_id = str(doc.get("_id") or doc.get("proposal_id") or "")
        pid_key = str(doc.get("product_id") or proposal_id)

        if verified:
            verified_product_ids.add(pid_key)
            for leaf in _extract_leaf_fields(doc):
                verified_product_fields.add((pid_key, leaf))

        row = {
            "proposal_id": proposal_id,
            "product_id": doc.get("product_id"),
            "product_title": product_title,
            "updated_fields": updated_fields,
            "approval_status": doc.get("approval_status"),
            "lifecycle_status": doc.get("lifecycle_status"),
            "verification_result": doc.get("verification_result"),
            "verified": verified,
            "status_label": status_label,
            "shopify_result": shopify_result,
        }
        rows.append(row)

    # B. Collection SEO (audit_history)
    audit_coll = audit_collection if audit_collection is not None else database["audit_history"]
    audit_docs = list(audit_coll.find({"record_type": "collection_optimization", "shop": norm_store}))
    collection_approved = 0
    collection_verified_applied = 0
    collection_failed = 0
    collection_verification_required = 0
    verified_collection_ids: set[str] = set()

    for adoc in audit_docs:
        doc_app = adoc.get("application_id")
        if doc_app and app_id_str is not None and str(doc_app).strip() != app_id_str:
            continue
        if str(adoc.get("approval_status") or "").strip().lower() == "approved":
            collection_approved += 1
        col_key = str(adoc.get("collection_id") or adoc.get("audit_id") or adoc.get("_id") or "")
        col_has_verified = False
        for item in (adoc.get("items") or []):
            if not isinstance(item, dict):
                continue
            ist = str(item.get("status") or "").strip().lower()
            if ist == "verified":
                collection_verified_applied += 1
                col_has_verified = True
            elif ist == "failed":
                collection_failed += 1
            elif ist in ("verification_required", "unverified", "pending_verification"):
                collection_verification_required += 1
        if col_has_verified and col_key:
            verified_collection_ids.add(col_key)

    # C. Bulk job failures (bulk_jobs)
    jobs_coll = bulk_job_collection if bulk_job_collection is not None else database["bulk_jobs"]
    bulk_query: dict = {"store": norm_store}
    if app_id_str is not None:
        bulk_query["application_id"] = app_id_str
    bulk_failed_pids: set[str] = set()
    for jdoc in jobs_coll.find(bulk_query, {"failed_product_ids": 1}):
        for fpid in (jdoc.get("failed_product_ids") or []):
            if fpid:
                bulk_failed_pids.add(str(fpid))
    unrepresented_bulk_failures = bulk_failed_pids - failed_proposal_pids

    approved_count = len(rows)
    verified_count = sum(1 for r in rows if r["verified"] is True)
    unverified_count = sum(1 for r in rows if r["status_label"] == "Approved (not verified)")
    product_proposal_failed = sum(1 for r in rows if r["status_label"] == "Failed")
    product_failed = product_proposal_failed + len(unrepresented_bulk_failures)
    product_verification_required = sum(1 for r in rows if r["status_label"] == "Verification required")
    verification_required_count = product_verification_required + collection_verification_required
    failed_or_verification_required_count = product_failed + collection_failed + verification_required_count
    pending_count = len(pending_docs)
    rejected_count = len(rejected_docs)
    unique_products_updated = len(verified_product_ids)
    unique_collections_updated = len(verified_collection_ids)
    total_verified_field_updates = len(verified_product_fields) + collection_verified_applied

    if approved_count > 0 or collection_verified_applied > 0:
        lines = []
        if approved_count > 0:
            lines.append(f"{approved_count} product proposal(s) have been approved ({unique_products_updated} unique product(s) verified):")
            for r in rows[:10]:
                lines.append(f"- {r['product_title']}: {r['status_label']} ({r['shopify_result']})")
            if len(rows) > 10:
                lines.append(f"... and {len(rows) - 10} more.")
        if collection_verified_applied > 0:
            lines.append(
                f"Collection SEO: {collection_verified_applied} verified field update(s) across {unique_collections_updated} collection(s)."
            )
        message_text = "\n".join(lines)
    else:
        message_text = "No product or collection changes have been approved or applied in Shopify yet."

    return {
        "task_type": "approved_changes_status",
        "status": "approved",
        "approved_count": approved_count,
        "verified_count": verified_count,
        "unverified_count": unverified_count,
        "failed_count": product_failed + collection_failed,
        "verification_required_count": verification_required_count,
        "failed_or_verification_required_count": failed_or_verification_required_count,
        "pending_count": pending_count,
        "rejected_count": rejected_count,
        "approval_summary": {
            "total_approved": approved_count,
            "verified_applied": verified_count,
            "approved_not_verified": unverified_count,
            "failed_or_verification_required": failed_or_verification_required_count,
            "pending_approval": pending_count,
            "product_approved": approved_count,
            "product_verified_applied": verified_count,
            "product_pending": pending_count,
            "product_rejected": rejected_count,
            "product_failed": product_failed,
            "collection_approved": collection_approved,
            "collection_verified_applied": collection_verified_applied,
            "collection_failed": collection_failed,
            "collection_verification_required": collection_verification_required,
            "total_verified_field_updates": total_verified_field_updates,
            "unique_products_updated": unique_products_updated,
            "unique_collections_updated": unique_collections_updated,
            "verification_required_count": verification_required_count,
        },
        "approved_proposals": rows,
        "message": message_text,
        "shopify_updated": False,
    }


def build_pending_proposals_payload(
    collection,
    store: str,
    application_id: str | None = None,
) -> dict:
    norm_store = str(store).strip().lower()
    base_query: dict = {"store": norm_store}
    if application_id is not None:
        base_query["application_id"] = str(application_id).strip()

    pending_query = {
        **base_query,
        "approval_status": "pending",
    }
    cursor = collection.find(pending_query)
    if hasattr(cursor, "sort"):
        cursor = cursor.sort([("updated_at", -1), ("created_at", -1)])
    pending_docs = list(cursor)

    formatted_proposals = []
    for doc in pending_docs:
        doc_copy = dict(doc)
        doc_copy["_id"] = str(doc_copy.get("_id") or "")
        if "proposal_id" not in doc_copy:
            doc_copy["proposal_id"] = doc_copy["_id"]
        for dt_field in ["created_at", "updated_at", "applied_at", "verified_at"]:
            if doc_copy.get(dt_field) and hasattr(doc_copy[dt_field], "isoformat"):
                doc_copy[dt_field] = doc_copy[dt_field].isoformat()
        formatted_proposals.append(doc_copy)

    if formatted_proposals:
        titles = [p.get("product_title") or p.get("title") or "Product" for p in formatted_proposals]
        titles_summary = ", ".join(f"'{t}'" for t in titles[:5])
        if len(titles) > 5:
            titles_summary += f" and {len(titles) - 5} more"
        reply_text = (
            f"You have {len(formatted_proposals)} pending proposal(s) awaiting your approval: {titles_summary}. "
            "You can review, approve, or reject each proposal."
        )
        task_id = formatted_proposals[0].get("task_id")
        status = "awaiting_proposal_approval"
        return {
            "task_id": task_id,
            "status": status,
            "result": {
                "task_type": "pending_proposals",
                "proposals": formatted_proposals,
                "proposals_count": len(formatted_proposals),
                "requires_merchant_approval": True,
                "approval_required": True,
                "message": reply_text,
                "shopify_updated": False,
            },
        }
    else:
        reply_text = "There are no pending proposals awaiting approval for this store."
        return {
            "task_id": None,
            "status": "completed",
            "result": {
                "task_type": "pending_proposals",
                "proposals": [],
                "proposals_count": 0,
                "requires_merchant_approval": False,
                "approval_required": False,
                "message": reply_text,
                "shopify_updated": False,
            },
        }
