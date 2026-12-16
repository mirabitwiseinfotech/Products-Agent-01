"""Category proposals: store, apply and verify.

Proposals live in their own collection so the SEO proposal flow is untouched.
Nothing is applied without an explicit approve call, and a proposal is called
verified only after a fresh Shopify read-back matches.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId

COLLECTION_NAME = "metafield_proposals"

CATEGORY_MUTATION = """
mutation SetProductCategory($product: ProductUpdateInput!) {
  productUpdate(product: $product) {
    product { id category { id fullName } }
    userErrors { field message }
  }
}
"""

READBACK_QUERY = """
query CategoryReadback($id: ID!) {
  product(id: $id) { id category { id fullName } }
}
"""

_RECHECKABLE = {"update_started", "verification_required", "verification_failed"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _collection():
    from app.db.mongodb import database

    return database[COLLECTION_NAME]


def _data(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict):
        raise RuntimeError("Unexpected Shopify response.")
    if result.get("errors"):
        raise RuntimeError(f"Shopify returned errors: {result['errors']}")
    data = result.get("data", result)
    return data if isinstance(data, dict) else {}


def _scope(store: str, application_id: str | None) -> dict[str, Any]:
    query: dict[str, Any] = {"store": store}
    if application_id:
        query["application_id"] = {"$in": [application_id, None]}
    return query


def _object_id(proposal_id: str) -> ObjectId:
    try:
        return ObjectId(proposal_id)
    except (InvalidId, TypeError):
        raise ValueError("Invalid proposal ID.")


def _category_id(category: Any) -> str | None:
    if isinstance(category, dict):
        cid = category.get("id")
        if cid and not str(cid).endswith("/na"):
            return str(cid)
    return None


def serialize(doc: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in doc.items() if k != "_id"}
    out["proposal_id"] = str(doc["_id"])
    return out


def create_category_proposal(*, store, application_id, product_id, product_title, current_category, suggestion):
    category = suggestion.get("category") if isinstance(suggestion, dict) else None
    if not isinstance(category, dict) or suggestion.get("status") != "suggested":
        raise ValueError("No category suggestion is available for this product.")
    col = _collection()
    proposed = {"id": category["id"], "fullName": category["fullName"]}
    base = {**_scope(store, application_id), "product_id": product_id, "kind": "category"}

    existing = col.find_one({**base, "status": "pending", "proposed.id": proposed["id"]})
    if existing:
        return existing
    col.update_many({**base, "status": "pending"}, {"$set": {"status": "superseded", "superseded_at": _now()}})

    cur = current_category if isinstance(current_category, dict) else {}
    doc = {
        "store": store,
        "application_id": application_id,
        "product_id": product_id,
        "kind": "category",
        "product_title": product_title,
        "status": "pending",
        "proposal_version": 1,
        "current": {"id": _category_id(cur), "fullName": cur.get("fullName")},
        "proposed": proposed,
        "confidence": suggestion.get("confidence"),
        "reason": suggestion.get("reason"),
        "created_at": _now(),
    }
    doc["_id"] = col.insert_one(doc).inserted_id
    return doc


def get_category_proposal(*, store, application_id, proposal_id):
    doc = _collection().find_one({**_scope(store, application_id), "_id": _object_id(proposal_id), "kind": "category"})
    if not doc:
        raise ValueError("Proposal not found.")
    return doc


def list_category_proposals(*, store, application_id, product_id=None, status=None, limit=50):
    query = {**_scope(store, application_id), "kind": "category"}
    if product_id:
        query["product_id"] = product_id
    if status:
        query["status"] = status
    return list(_collection().find(query).sort("created_at", -1).limit(max(1, min(limit, 200))))


async def _read_category(client: Any, product_gid: str) -> Any:
    data = _data(await client.graphql(READBACK_QUERY, {"id": product_gid}))
    product = data.get("product")
    if not isinstance(product, dict) or product.get("id") != product_gid:
        raise RuntimeError("Shopify did not return the exact product.")
    return product.get("category")


async def _verify(col, scope, client, proposal, mutation_error=None) -> dict[str, Any]:
    expected = proposal["proposed"]["id"]
    pid = str(proposal["_id"])
    try:
        actual = await _read_category(client, proposal["product_id"])
    except Exception as exc:
        col.update_one(scope, {"$set": {
            "status": "verification_required",
            "verification_error": str(exc),
            "mutation_error": mutation_error,
            "verification_attempted_at": _now(),
        }})
        return {"proposal_id": pid, "status": "verification_required", "verified": False,
                "message": f"Shopify read-back failed; no mutation was retried: {exc}"}

    if isinstance(actual, dict) and actual.get("id") == expected:
        col.update_one(scope, {"$set": {
            "status": "verified",
            "verified_at": _now(),
            "verification_result": "matched",
            "updated_category": actual,
            "mutation_error": mutation_error,
        }})
        return {"proposal_id": pid, "status": "verified", "verified": True, "category": actual,
                "message": "Shopify category matches the approved proposal. Update verified."}

    col.update_one(scope, {"$set": {
        "status": "verification_failed",
        "verified_at": _now(),
        "verification_result": "mismatch",
        "observed_category": actual,
        "mutation_error": mutation_error,
    }})
    return {"proposal_id": pid, "status": "verification_failed", "verified": False, "category": actual,
            "message": "Shopify category does not match the approved proposal. No automatic retry was made."}


async def apply_category_proposal(client: Any, *, store, application_id, proposal_id) -> dict[str, Any]:
    col = _collection()
    scope = {**_scope(store, application_id), "_id": _object_id(proposal_id), "kind": "category"}

    claimed = col.find_one_and_update(
        {**scope, "status": "pending"},
        {"$set": {"status": "update_started", "approved_at": _now()}},
    )
    if not claimed:
        existing = col.find_one(scope)
        if not existing:
            raise ValueError("Proposal not found.")
        if existing.get("status") == "verified":
            return {"proposal_id": proposal_id, "status": "verified", "verified": True, "idempotent": True,
                    "message": "This proposal was already approved and verified."}
        raise ValueError(f"Proposal cannot be approved from status '{existing.get('status')}'.")

    try:
        before = await _read_category(client, claimed["product_id"])
    except Exception:
        col.update_one(scope, {"$set": {"status": "pending"}, "$unset": {"approved_at": ""}})
        raise
    if _category_id(before) != (claimed.get("current") or {}).get("id"):
        col.update_one(scope, {"$set": {"status": "stale", "stale_at": _now()}})
        raise ValueError("The product's category changed after this proposal was made; refresh and review again.")

    expected = claimed["proposed"]["id"]
    mutation_error = None
    rejected = False
    try:
        data = _data(await client.graphql(CATEGORY_MUTATION, {"product": {"id": claimed["product_id"], "category": expected}}))
        payload = data.get("productUpdate")
        if not isinstance(payload, dict):
            raise RuntimeError("Shopify productUpdate returned a malformed response.")
        if payload.get("userErrors"):
            rejected = True
            raise RuntimeError(f"Shopify rejected the update: {payload['userErrors']}")
    except Exception as exc:
        mutation_error = str(exc)

    if rejected:
        col.update_one(scope, {"$set": {"status": "failed", "mutation_error": mutation_error, "failed_at": _now()}})
        return {"proposal_id": proposal_id, "status": "failed", "verified": False, "message": mutation_error}

    return await _verify(col, scope, client, claimed, mutation_error)


async def verify_category_proposal(client: Any, *, store, application_id, proposal_id) -> dict[str, Any]:
    col = _collection()
    proposal = get_category_proposal(store=store, application_id=application_id, proposal_id=proposal_id)
    if proposal.get("status") == "verified":
        return {"proposal_id": proposal_id, "status": "verified", "verified": True, "idempotent": True,
                "message": "This proposal was already approved and verified."}
    if proposal.get("status") not in _RECHECKABLE:
        raise ValueError(f"Proposal cannot be verified from status '{proposal.get('status')}'.")
    scope = {**_scope(store, application_id), "_id": proposal["_id"], "kind": "category"}
    return await _verify(col, scope, client, proposal, proposal.get("mutation_error"))


def reject_category_proposal(*, store, application_id, proposal_id) -> dict[str, Any]:
    col = _collection()
    scope = {**_scope(store, application_id), "_id": _object_id(proposal_id), "kind": "category"}
    done = col.find_one_and_update({**scope, "status": "pending"}, {"$set": {"status": "rejected", "rejected_at": _now()}})
    if not done:
        if not col.find_one(scope):
            raise ValueError("Proposal not found.")
        raise ValueError("Only a pending proposal can be rejected.")
    return {"proposal_id": proposal_id, "status": "rejected", "message": "Proposal rejected. Nothing was changed in Shopify."}