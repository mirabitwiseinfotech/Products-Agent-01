"""Attribute value proposals: store, list, approve, reject.

Stored in the same collection as category proposals with kind="value", so the
category and SEO flows are untouched. Approving only marks a proposal approved.
Nothing here writes to Shopify.
"""
from __future__ import annotations

from typing import Any

from app.metafield_enrichment.proposals import _collection, _now, _object_id, _scope, serialize  # noqa: F401

KIND = "value"


def create_value_proposals(*, store, application_id, product_id, product_title, report: dict[str, Any]) -> list[dict]:
    col = _collection()
    rows = [r for level in (report.get("proposed") or {}).values() for r in level]
    product_scope = {**_scope(store, application_id), "product_id": product_id, "kind": KIND}
    current_refs = [r["ref"] for r in rows if r.get("ref")]

    col.update_many(
        {**product_scope, "status": "pending", "ref": {"$nin": current_refs}},
        {"$set": {"status": "superseded", "superseded_at": _now()}},
    )

    created: list[dict] = []
    for row in rows:
        ids = sorted(v["id"] for v in (row.get("values") or []) if isinstance(v, dict) and v.get("id"))
        if not ids or not row.get("ref"):
            continue
        base = {**product_scope, "ref": row["ref"]}
        existing = col.find_one({**base, "status": "pending", "value_ids": ids})
        if existing:
            created.append(existing)
            continue
        col.update_many({**base, "status": "pending"}, {"$set": {"status": "superseded", "superseded_at": _now()}})
        doc = {
            **base,
            "product_title": product_title,
            "status": "pending",
            "proposal_version": 1,
            "name": row.get("name"),
            "namespace": row.get("namespace"),
            "key": row.get("key"),
            "type": row.get("type"),
            "values": row.get("values"),
            "value_ids": ids,
            "evidence": row.get("evidence"),
            "confidence": row.get("confidence"),
            "safety_sensitive": bool(row.get("safety_sensitive")),
            "reason": row.get("reason"),
            "review_level": row.get("review_level") or "mandatory",
            "requires_approval": True,
            "created_at": _now(),
        }
        doc["_id"] = col.insert_one(doc).inserted_id
        created.append(doc)
    return created


def list_value_proposals(*, store, application_id, product_id=None, status=None, limit=50):
    query = {**_scope(store, application_id), "kind": KIND}
    if product_id:
        query["product_id"] = product_id
    if status:
        query["status"] = status
    return list(_collection().find(query).sort("created_at", -1).limit(max(1, min(limit, 200))))


def approve_value_proposal(*, store, application_id, proposal_id, confirmed: bool = False) -> dict[str, Any]:
    col = _collection()
    scope = {**_scope(store, application_id), "_id": _object_id(proposal_id), "kind": KIND}
    doc = col.find_one(scope)
    if not doc:
        raise ValueError("Proposal not found.")
    if doc.get("review_level") != "none_flagged" and not confirmed:
        raise ValueError("This proposal needs explicit merchant confirmation (confirmed=true).")
    done = col.find_one_and_update(
        {**scope, "status": "pending"},
        {"$set": {"status": "approved", "approved_at": _now(), "confirmed": bool(confirmed)}},
    )
    if not done:
        raise ValueError(f"Only a pending proposal can be approved (current status '{doc.get('status')}').")
    return {"proposal_id": proposal_id, "status": "approved", "message": "Approved. Nothing has been written to Shopify yet."}


def reject_value_proposal(*, store, application_id, proposal_id) -> dict[str, Any]:
    col = _collection()
    scope = {**_scope(store, application_id), "_id": _object_id(proposal_id), "kind": KIND}
    done = col.find_one_and_update({**scope, "status": "pending"}, {"$set": {"status": "rejected", "rejected_at": _now()}})
    if not done:
        if not col.find_one(scope):
            raise ValueError("Proposal not found.")
        raise ValueError("Only a pending proposal can be rejected.")
    return {"proposal_id": proposal_id, "status": "rejected", "message": "Proposal rejected. Nothing was changed in Shopify."}