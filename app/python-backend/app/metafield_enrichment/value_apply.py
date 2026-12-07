"""Apply approved attribute values to Shopify, verify by read-back, and revert.

Writes exactly one product metafield per proposal, only while that metafield does
not exist yet. Nothing is ever overwritten and no write is ever retried
automatically. Changes only metafields: no product fields are touched.
"""
from __future__ import annotations

import json
from typing import Any

from app.metafield_enrichment.proposals import _collection, _data, _now, _object_id, _scope
from app.metafield_enrichment.value_proposals import KIND

READ_QUERY = """
query ValueReadback($id: ID!, $ns: String!, $key: String!) {
  product(id: $id) { id metafield(namespace: $ns, key: $key) { id namespace key type value } }
}
"""

ENTRIES_QUERY = """
query ValueEntries($ids: [ID!]!) { nodes(ids: $ids) { id } }
"""

SET_MUTATION = """
mutation SetValue($metafields: [MetafieldsSetInput!]!) {
  metafieldsSet(metafields: $metafields) {
    metafields { id namespace key type value }
    userErrors { field message code }
  }
}
"""

DELETE_MUTATION = """
mutation DeleteValue($metafields: [MetafieldIdentifierInput!]!) {
  metafieldsDelete(metafields: $metafields) {
    deletedMetafields { key namespace ownerId }
    userErrors { field message }
  }
}
"""

_SUPPORTED = {"list.metaobject_reference", "metaobject_reference"}


def _result(proposal_id, status, verified, message, **extra) -> dict[str, Any]:
    return {"proposal_id": proposal_id, "status": status, "verified": verified, "message": message, **extra}


def _ids(doc: dict) -> list[str]:
    return [v["id"] for v in (doc.get("values") or []) if isinstance(v, dict) and v.get("id")]


def _is_list(doc: dict) -> bool:
    return str(doc.get("type")).startswith("list.")


def _build_input(doc: dict) -> dict[str, Any]:
    ids = _ids(doc)
    return {
        "ownerId": doc["product_id"],
        "namespace": doc["namespace"],
        "key": doc["key"],
        "type": doc["type"],
        "value": json.dumps(ids) if _is_list(doc) else ids[0],
        "compareDigest": None,  # create-only: Shopify refuses if the metafield already exists
    }


def _decode(mtype: Any, value: Any) -> list[str] | None:
    if value is None:
        return None
    if str(mtype).startswith("list."):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return None
        return [str(x) for x in parsed] if isinstance(parsed, list) else None
    return [str(value)]


def _matches(doc: dict, metafield: Any) -> bool:
    if not isinstance(metafield, dict) or metafield.get("type") != doc.get("type"):
        return False
    got = _decode(doc.get("type"), metafield.get("value"))
    return got is not None and sorted(got) == sorted(_ids(doc))


async def _read_metafield(client: Any, product_gid: str, namespace: str, key: str) -> Any:
    data = _data(await client.graphql(READ_QUERY, {"id": product_gid, "ns": namespace, "key": key}))
    product = data.get("product")
    if not isinstance(product, dict) or product.get("id") != product_gid:
        raise RuntimeError("Shopify did not return the exact product.")
    return product.get("metafield")


async def _missing_entries(client: Any, ids: list[str]) -> list[str]:
    nodes = _data(await client.graphql(ENTRIES_QUERY, {"ids": ids})).get("nodes") or []
    found = {n["id"] for n in nodes if isinstance(n, dict) and n.get("id")}
    return [i for i in ids if i not in found]


async def precheck_value_proposal(client: Any, doc: dict) -> dict[str, Any]:
    """Read-only. Safe to write only if the metafield does not exist and every entry still exists."""
    mf = await _read_metafield(client, doc["product_id"], doc["namespace"], doc["key"])
    missing = await _missing_entries(client, _ids(doc))
    return {"metafield_empty": mf is None, "missing_entries": missing, "ok": mf is None and not missing}


async def _verify_write(col, scope, client, doc, set_mf, mutation_error) -> dict[str, Any]:
    pid = str(doc["_id"])
    try:
        actual = await _read_metafield(client, doc["product_id"], doc["namespace"], doc["key"])
    except Exception as exc:
        col.update_one(scope, {"$set": {
            "status": "verification_required", "verification_error": str(exc),
            "mutation_error": mutation_error, "verification_attempted_at": _now(),
        }})
        return _result(pid, "verification_required", False,
                       f"Shopify read-back failed; the write was not retried: {exc}")

    set_id = (set_mf or {}).get("id")
    if _matches(doc, actual) and (not set_id or set_id == actual.get("id")):
        col.update_one(scope, {"$set": {
            "status": "verified", "verified_at": _now(), "metafield_id": actual.get("id"),
            "written_value": actual.get("value"), "mutation_error": mutation_error,
        }})
        return _result(pid, "verified", True, "Shopify value matches the approved proposal. Write verified.",
                       metafield_id=actual.get("id"))

    if actual is None and mutation_error:
        col.update_one(scope, {"$set": {"status": "failed", "mutation_error": mutation_error, "failed_at": _now()}})
        return _result(pid, "failed", False, f"The write failed and nothing was stored: {mutation_error}")

    col.update_one(scope, {"$set": {
        "status": "verification_failed", "verified_at": _now(), "observed_metafield": actual,
        "mutation_error": mutation_error,
    }})
    return _result(pid, "verification_failed", False,
                   "Shopify's value does not match the approved proposal. No automatic retry or revert was made.",
                   observed=actual)


async def apply_value_proposal(client: Any, *, store, application_id, proposal_id) -> dict[str, Any]:
    col = _collection()
    scope = {**_scope(store, application_id), "_id": _object_id(proposal_id), "kind": KIND}
    doc = col.find_one(scope)
    if not doc:
        raise ValueError("Proposal not found.")
    if doc.get("status") == "verified":
        return _result(proposal_id, "verified", True, "This proposal was already written and verified.", idempotent=True)

    ids = _ids(doc)
    if (doc.get("type") not in _SUPPORTED or not ids or not doc.get("namespace") or not doc.get("key")
            or (not _is_list(doc) and len(ids) != 1)):
        raise ValueError("This proposal cannot be written (unsupported type or no value).")

    claimed = col.find_one_and_update(
        {**scope, "status": "approved"},
        {"$set": {"status": "write_started", "write_started_at": _now()}},
    )
    if not claimed:
        raise ValueError(f"Proposal cannot be applied from status '{doc.get('status')}'; it must be approved first.")

    try:
        check = await precheck_value_proposal(client, claimed)
    except Exception:
        # Nothing was sent to Shopify, so the approval stands.
        col.update_one(scope, {"$set": {"status": "approved"}, "$unset": {"write_started_at": ""}})
        raise
    if not check["metafield_empty"]:
        col.update_one(scope, {"$set": {"status": "stale", "stale_at": _now(), "stale_reason": "metafield_already_set"}})
        raise ValueError("This attribute already has a value in Shopify. It was not overwritten; refresh and review again.")
    if check["missing_entries"]:
        col.update_one(scope, {"$set": {"status": "stale", "stale_at": _now(), "stale_reason": "entry_missing",
                                        "missing_entries": check["missing_entries"]}})
        raise ValueError("A selected entry no longer exists in Shopify; refresh and review again.")

    mutation_error = None
    set_mf = None
    try:
        data = _data(await client.graphql(SET_MUTATION, {"metafields": [_build_input(claimed)]}))
        payload = data.get("metafieldsSet")
        if not isinstance(payload, dict):
            raise RuntimeError("Shopify metafieldsSet returned a malformed response.")
        if payload.get("userErrors"):
            err = f"Shopify rejected the write: {payload['userErrors']}"
            if any(isinstance(e, dict) and e.get("code") == "STALE_OBJECT" for e in payload["userErrors"]):
                col.update_one(scope, {"$set": {"status": "stale", "stale_at": _now(), "stale_reason": "metafield_appeared_during_write", "mutation_error": err}})
                return _result(proposal_id, "stale", False, "This attribute received a value in Shopify while writing. It was not overwritten; refresh and review again.")
            col.update_one(scope, {"$set": {"status": "failed", "mutation_error": err, "failed_at": _now()}})
            return _result(proposal_id, "failed", False, err)
        nodes = payload.get("metafields") or []
        set_mf = nodes[0] if nodes and isinstance(nodes[0], dict) else None
    except Exception as exc:
        mutation_error = str(exc)  # outcome unknown: read back once, never resend

    return await _verify_write(col, scope, client, claimed, set_mf, mutation_error)


async def reverify_value_proposal(client: Any, *, store, application_id, proposal_id) -> dict[str, Any]:
    """Read-only re-check after verification_required / verification_failed. Never sends a write."""
    reverifiable = {"verification_required", "verification_failed"}
    col = _collection()
    scope = {**_scope(store, application_id), "_id": _object_id(proposal_id), "kind": KIND}
    doc = col.find_one(scope)
    if not doc:
        raise ValueError("Proposal not found.")
    if doc.get("status") == "verified":
        return _result(proposal_id, "verified", True, "This proposal was already written and verified.", idempotent=True)
    if doc.get("status") not in reverifiable:
        raise ValueError(f"Only a proposal awaiting verification can be re-checked (current status '{doc.get('status')}').")

    guard = {**scope, "status": doc["status"]}
    try:
        actual = await _read_metafield(client, doc["product_id"], doc["namespace"], doc["key"])
    except Exception as exc:
        col.update_one(guard, {"$set": {"verification_error": str(exc), "verification_attempted_at": _now()}})
        return _result(proposal_id, doc["status"], False, f"Shopify read-back failed; nothing was changed: {exc}")

    if _matches(doc, actual):
        done = col.update_one(guard, {"$set": {
            "status": "verified", "verified_at": _now(), "verification_result": "matched_on_reverify",
            "metafield_id": actual.get("id"), "written_value": actual.get("value"),
        }})
        if not done.matched_count:
            raise ValueError("Proposal changed while re-checking; refresh and review again.")
        return _result(proposal_id, "verified", True, "Shopify value matches the approved proposal. Write verified.",
                       metafield_id=actual.get("id"))

    done = col.update_one(guard, {"$set": {
        "status": "verification_failed", "verified_at": _now(),
        "verification_result": "absent" if actual is None else "mismatch", "observed_metafield": actual,
    }})
    if not done.matched_count:
        raise ValueError("Proposal changed while re-checking; refresh and review again.")
    return _result(proposal_id, "verification_failed", False,
                   "Shopify has no value for this attribute." if actual is None else
                   "Shopify's value does not match the approved proposal. No retry or revert was made.",
                   observed=actual)


async def revert_value_proposal(client: Any, *, store, application_id, proposal_id) -> dict[str, Any]:
    col = _collection()
    scope = {**_scope(store, application_id), "_id": _object_id(proposal_id), "kind": KIND}
    doc = col.find_one(scope)
    if not doc:
        raise ValueError("Proposal not found.")
    if doc.get("status") == "reverted":
        return _result(proposal_id, "reverted", True, "This write was already reverted.", idempotent=True)
    if doc.get("status") != "verified" or not doc.get("metafield_id"):
        raise ValueError(f"Only a verified write can be reverted (current status '{doc.get('status')}').")

    claimed = col.find_one_and_update(
        {**scope, "status": "verified"},
        {"$set": {"status": "revert_started", "revert_started_at": _now()}},
    )
    if not claimed:
        raise ValueError("Proposal changed while reverting; refresh and review again.")

    ns, key, owner = claimed["namespace"], claimed["key"], claimed["product_id"]
    try:
        current = await _read_metafield(client, owner, ns, key)
    except Exception:
        col.update_one(scope, {"$set": {"status": "verified"}, "$unset": {"revert_started_at": ""}})
        raise
    if current is None:
        col.update_one(scope, {"$set": {"status": "revert_refused", "revert_refused_reason": "metafield_already_absent"}})
        raise ValueError("The metafield is already absent in Shopify; nothing was deleted.")
    if current.get("id") != claimed["metafield_id"] or not _matches(claimed, current):
        col.update_one(scope, {"$set": {"status": "revert_refused", "revert_refused_reason": "metafield_changed_since_write"}})
        raise ValueError("The metafield changed after this write, so it was not deleted.")

    try:
        data = _data(await client.graphql(DELETE_MUTATION, {"metafields": [{"ownerId": owner, "namespace": ns, "key": key}]}))
        payload = data.get("metafieldsDelete")
        if not isinstance(payload, dict):
            raise RuntimeError("Shopify metafieldsDelete returned a malformed response.")
        if payload.get("userErrors"):
            err = f"Shopify rejected the delete: {payload['userErrors']}"
            col.update_one(scope, {"$set": {"status": "revert_failed", "revert_error": err, "revert_failed_at": _now()}})
            return _result(proposal_id, "revert_failed", False, err)
        mutation_error = None
    except Exception as exc:
        mutation_error = str(exc)  # outcome unknown: read back once, never resend

    try:
        after = await _read_metafield(client, owner, ns, key)
    except Exception as exc:
        col.update_one(scope, {"$set": {"status": "revert_verification_required", "revert_error": mutation_error or str(exc)}})
        return _result(proposal_id, "revert_verification_required", False,
                       f"Shopify read-back failed after the delete; it was not retried: {exc}")
    if after is None:
        col.update_one(scope, {"$set": {"status": "reverted", "reverted_at": _now(), "revert_error": mutation_error}})
        return _result(proposal_id, "reverted", True, "Metafield deleted and confirmed empty in Shopify.")
    col.update_one(scope, {"$set": {"status": "revert_verification_failed", "observed_metafield": after,
                                    "revert_error": mutation_error}})
    return _result(proposal_id, "revert_verification_failed", False,
                   "The metafield still exists after the delete. No automatic retry was made.", observed=after)