import html
import re

from app.db.mongodb import proposal_collection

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


def build_approved_changes_payload(
    collection,
    store: str,
    application_id: str | None = None,
) -> dict:
    norm_store = str(store).strip().lower()
    base_query: dict = {"store": norm_store}
    if application_id is not None:
        base_query["application_id"] = str(application_id).strip()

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

    cursor = collection.find(approved_query)
    if hasattr(cursor, "sort"):
        cursor = cursor.sort([("updated_at", -1), ("created_at", -1)])
    approved_docs = list(cursor)

    pending_cursor = collection.find(pending_query)
    pending_docs = list(pending_cursor)

    rows = []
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

    approved_count = len(rows)
    verified_count = sum(1 for r in rows if r["verified"] is True)
    unverified_count = sum(1 for r in rows if r["status_label"] == "Approved (not verified)")
    failed_count = sum(1 for r in rows if r["status_label"] == "Failed")
    verification_required_count = sum(1 for r in rows if r["status_label"] == "Verification required")
    failed_or_verification_required_count = failed_count + verification_required_count
    pending_count = len(pending_docs)

    if approved_count > 0:
        lines = [f"{approved_count} product proposal(s) have already been approved:"]
        for r in rows[:10]:
            lines.append(f"- {r['product_title']}: {r['status_label']} ({r['shopify_result']})")
        if len(rows) > 10:
            lines.append(f"... and {len(rows) - 10} more.")
        message_text = "\n".join(lines)
    else:
        message_text = "No product changes have been approved or applied in Shopify yet."

    return {
        "task_type": "approved_changes_status",
        "status": "approved",
        "approved_count": approved_count,
        "verified_count": verified_count,
        "unverified_count": unverified_count,
        "failed_count": failed_count,
        "verification_required_count": verification_required_count,
        "failed_or_verification_required_count": failed_or_verification_required_count,
        "pending_count": pending_count,
        "approval_summary": {
            "total_approved": approved_count,
            "verified_applied": verified_count,
            "approved_not_verified": unverified_count,
            "failed_or_verification_required": failed_or_verification_required_count,
            "pending_approval": pending_count,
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
