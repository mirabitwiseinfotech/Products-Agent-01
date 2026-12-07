"""Read-only category metafield discovery.

Nothing is hardcoded: the product's category, the metafield definitions that apply
to it, their types and their allowed values all come from Shopify at run time.
This module never writes to Shopify.
"""
from __future__ import annotations

import json
from typing import Any

PRODUCT_QUERY = """
query ProductForMetafields($id: ID!) {
  product(id: $id) {
    id
    title
    category { id name fullName }
    metafields(first: 100) {
      nodes { id namespace key type value }
    }
  }
}
"""

_DEF_FIELDS = """
      pageInfo { hasNextPage endCursor }
      nodes {
        id name namespace key description
        type { name }
        validations { name value }
        constraints { key }
      }
"""

DEFINITIONS_BY_CATEGORY = (
    "query Defs($category: String!, $after: String) {"
    " metafieldDefinitions(first: 100, after: $after, ownerType: PRODUCT,"
    " constraintSubtype: {key: \"category\", value: $category},"
    " constraintStatus: CONSTRAINED_AND_UNCONSTRAINED) {" + _DEF_FIELDS + "} }"
)

DEFINITIONS_UNCONSTRAINED = (
    "query Defs($after: String) {"
    " metafieldDefinitions(first: 100, after: $after, ownerType: PRODUCT,"
    " constraintStatus: UNCONSTRAINED_ONLY) {" + _DEF_FIELDS + "} }"
)

_MAX_PAGES = 10


def _data(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict):
        raise ValueError("Unexpected Shopify response.")
    if result.get("errors"):
        raise ValueError(f"Shopify returned errors: {result['errors']}")
    data = result.get("data", result)
    return data if isinstance(data, dict) else {}


def _allowed_values(validations: list[dict] | None) -> list[str] | None:
    for item in validations or []:
        if isinstance(item, dict) and item.get("name") == "choices":
            try:
                parsed = json.loads(item.get("value") or "[]")
            except (TypeError, ValueError):
                return None
            if isinstance(parsed, list):
                return [str(v) for v in parsed]
    return None


async def _fetch_definitions(client: Any, category_id: str | None) -> list[dict]:
    found: list[dict] = []
    after = None
    for _ in range(_MAX_PAGES):
        if category_id:
            result = await client.graphql(DEFINITIONS_BY_CATEGORY, {"category": category_id, "after": after})
        else:
            result = await client.graphql(DEFINITIONS_UNCONSTRAINED, {"after": after})
        conn = _data(result).get("metafieldDefinitions") or {}
        found.extend(n for n in (conn.get("nodes") or []) if isinstance(n, dict))
        info = conn.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            break
        after = info.get("endCursor")
    return found


async def discover_product_metafields(client: Any, product_id: str) -> dict[str, Any]:
    pid = client.normalize_product_id(product_id)
    product = _data(await client.graphql(PRODUCT_QUERY, {"id": pid})).get("product")
    if not product:
        raise ValueError("Product not found in Shopify.")

    category = product.get("category") if isinstance(product.get("category"), dict) else None
    category_id = category.get("id") if category else None
    definitions = await _fetch_definitions(client, category_id)

    existing: dict[tuple[str, str], dict] = {}
    for m in ((product.get("metafields") or {}).get("nodes") or []):
        if isinstance(m, dict):
            existing[(m.get("namespace") or "", m.get("key") or "")] = m

    attributes: list[dict] = []
    covered: set[tuple[str, str]] = set()
    for d in definitions:
        key = (d.get("namespace") or "", d.get("key") or "")
        covered.add(key)
        current = existing.get(key)
        value = (current or {}).get("value")
        has_value = value is not None and str(value).strip() != ""
        attributes.append({
            "name": d.get("name"),
            "namespace": key[0],
            "key": key[1],
            "description": d.get("description"),
            "type": (d.get("type") or {}).get("name"),
            "allowed_values": _allowed_values(d.get("validations")),
            "validations": d.get("validations") or [],
            "current_value": value if has_value else None,
            "constrained": bool((d.get("constraints") or {}).get("key")),
            "status": "filled" if has_value else "missing",
        })

    other = [
        {"namespace": k[0], "key": k[1], "type": m.get("type"), "value": m.get("value")}
        for k, m in existing.items() if k not in covered and k[0] != "global"
    ]

    return {
        "product_id": product.get("id"),
        "product_title": product.get("title"),
        "category": category,
        "attributes": attributes,
        "other_metafields": other,
        "summary": {
            "applicable": len(attributes),
            "filled": sum(1 for a in attributes if a["status"] == "filled"),
            "missing": sum(1 for a in attributes if a["status"] == "missing"),
        },
    }