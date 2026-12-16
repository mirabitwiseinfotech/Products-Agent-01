"""Stores collection optimisation history in the EXISTING `audit_history` collection
(record_type = "collection_optimization"). No other collection is created."""
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import config
from app.schemas.shopify_connection import normalize_shop_domain

_client = None


def _norm_shop(shop: str) -> str:
    try:
        return normalize_shop_domain(shop)
    except ValueError:
        return str(shop or "").strip().lower()


def _collection():
    global _client
    from pymongo import MongoClient

    if _client is None:
        _client = MongoClient(config.mongodb_uri(), serverSelectionTimeoutMS=5000)
    return _client[config.mongodb_db_name()][config.AUDIT_COLLECTION_NAME]


def _now():
    return datetime.now(timezone.utc).isoformat()


def _clean(doc):
    if doc:
        doc.pop("_id", None)
    return doc


def _overall_status(items):
    statuses = [item.get("status") for item in items]
    if statuses and all(s == "verified" for s in statuses):
        return "verified"
    if statuses and all(s == "failed" for s in statuses):
        return "failed"
    if any(s == "failed" for s in statuses):
        return "partial"
    return "verification_required"


def create_audit(payload) -> Dict[str, Any]:
    shop = _norm_shop(payload.shop)
    items = list(payload.items)
    restorable = any(item.get("status") != "failed" for item in items)
    doc = {
        "audit_id": uuid.uuid4().hex,
        "record_type": config.RECORD_TYPE,
        "shop": shop,
        "collection_id": payload.collection_id,
        "collection_title": payload.collection_title,
        "collection_handle": payload.collection_handle,
        "batch_id": payload.batch_id,
        "items": items,
        "approval_status": "approved",
        "lifecycle_status": "applied",
        "verification_status": _overall_status(items),
        "restoration_status": "available" if restorable else "unavailable",
        "restoration_results": [],
        "created_at": _now(),
        "restored_at": None,
    }
    _collection().insert_one(dict(doc))
    return doc


def list_history(shop: str, collection_ids: Optional[List[str]] = None, limit: int = 50) -> List[Dict[str, Any]]:
    query: Dict[str, Any] = {"record_type": config.RECORD_TYPE, "shop": _norm_shop(shop)}
    if collection_ids:
        query["collection_id"] = {"$in": collection_ids}
    cursor = _collection().find(query).sort("created_at", -1).limit(max(1, min(limit, 200)))
    return [_clean(doc) for doc in cursor]


def get_audit(shop: str, audit_id: str) -> Optional[Dict[str, Any]]:
    return _clean(_collection().find_one({"record_type": config.RECORD_TYPE, "shop": _norm_shop(shop), "audit_id": audit_id}))


def update_restoration(shop: str, audit_id: str, status: str, results: List[Dict[str, Any]]):
    fields = {"restoration_status": status, "restoration_results": results, "restored_at": _now()}
    outcome = _collection().update_one(
        {"record_type": config.RECORD_TYPE, "shop": _norm_shop(shop), "audit_id": audit_id}, {"$set": fields}
    )
    return outcome.matched_count > 0
