"""Shopify Admin GraphQL client (async, httpx)."""
from __future__ import annotations

import asyncio
from typing import Any

import httpx

from . import config

PRODUCTS_QUERY = """
query DashboardProducts($first: Int!, $after: String) {
  products(first: $first, after: $after, sortKey: UPDATED_AT, reverse: true) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id
      title
      handle
      vendor
      productType
      status
      tags
      description
      descriptionHtml
      updatedAt
      seo { title description }
      mediaCount { count }
      category { id name fullName }
      featuredImage { url altText }
      images(first: 250) { nodes { id url altText } }
      media(first: 20) { nodes { mediaContentType alt } }
      featuredMedia { preview { image { url } } }
    }
  }
}
"""

BILLING_QUERY = """
query DashboardBilling {
  shop { name myshopifyDomain }
  currentAppInstallation {
    activeSubscriptions { name status currentPeriodEnd test }
    metafield(namespace: "$app", key: "credits") { value }
  }
}
"""


class ShopifyGraphQLError(RuntimeError):
    pass


class ShopifyGraphQL:
    def __init__(self, shop: str, token: str, client: httpx.AsyncClient):
        self.url = f"https://{shop}/admin/api/{config.SHOPIFY_API_VERSION}/graphql.json"
        self.headers = {"X-Shopify-Access-Token": token, "Content-Type": "application/json"}
        self.client = client

    async def query(self, query: str, variables: dict | None = None, retries: int = 4) -> dict[str, Any]:
        for attempt in range(retries):
            resp = await self.client.post(self.url, headers=self.headers, json={"query": query, "variables": variables or {}}, timeout=30)
            if resp.status_code in (429, 502, 503):
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            resp.raise_for_status()
            body = resp.json()
            errors = body.get("errors") or []
            if any((e.get("extensions") or {}).get("code") == "THROTTLED" for e in errors):
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            if errors:
                raise ShopifyGraphQLError(str(errors)[:500])
            cost = (body.get("extensions") or {}).get("cost", {}).get("throttleStatus", {})
            if cost and cost.get("currentlyAvailable", 1000) < 200:  # back off before we get throttled
                await asyncio.sleep(1)
            return body["data"]
        raise ShopifyGraphQLError("Shopify kept throttling the request")

    async def fetch_products(self) -> list[dict[str, Any]]:
        products: list[dict[str, Any]] = []
        after = None
        for _ in range(config.MAX_PRODUCT_PAGES * 10):
            data = await self.query(PRODUCTS_QUERY, {"first": 25, "after": after})
            block = data["products"]
            for n in block["nodes"]:
                if n.get("status") == "ARCHIVED":
                    continue
                seo = n.get("seo") or {}
                image = (((n.get("featuredMedia") or {}).get("preview") or {}).get("image") or {}).get("url")
                products.append({
                    "id": n["id"],
                    "title": n.get("title") or "",
                    "handle": n.get("handle") or "",
                    "vendor": n.get("vendor") or "",
                    "productType": n.get("productType") or "",
                    "description": n.get("description") or "",
                    "descriptionHtml": n.get("descriptionHtml") or "",
                    "tags": n.get("tags") or [],
                    "seo": seo,
                    "seo_title": seo.get("title") or "",
                    "seo_description": seo.get("description") or "",
                    "featuredImage": n.get("featuredImage"),
                    "images": n.get("images"),
                    "media_count": (n.get("mediaCount") or {}).get("count", 0),
                    "image_url": image,
                    "category": n.get("category"),
                    "missing_alt_images": sum(
                        1 for m in ((n.get("media") or {}).get("nodes") or [])
                        if m.get("mediaContentType") == "IMAGE" and not (m.get("alt") or "").strip()
                    ),
                    "status": n.get("status"),
                    "updated_at": n.get("updatedAt"),
                })
            if not block["pageInfo"]["hasNextPage"]:
                break
            after = block["pageInfo"]["endCursor"]
        return products

    async def fetch_billing(self) -> dict[str, Any]:
        import json

        data = await self.query(BILLING_QUERY)
        inst = data["currentAppInstallation"]
        subs = [s for s in inst["activeSubscriptions"] if s.get("status") == "ACTIVE"]
        sub = subs[0] if subs else None
        renews_at = sub.get("currentPeriodEnd") if sub else None
        if not renews_at:
            raw_meta = (inst.get("metafield") or {}).get("value")
            if raw_meta:
                try:
                    renews_at = json.loads(raw_meta).get("periodEnd")
                except Exception:
                    pass
        return {
            "shop_name": data["shop"]["name"],
            "plan_name": sub["name"] if sub else "Free",
            "status": sub["status"] if sub else "ACTIVE",
            "renews_at": renews_at,
        }
