"""ShopifyGraphQL that self-heals when the stored token is rejected (401)."""
from __future__ import annotations

import httpx

from .shopify_graphql import ShopifyGraphQL


async def _fresh_token(shop: str, rejected: str) -> str | None:
    """Get a valid token from the main client's auth manager (primary store only)."""
    from app.core.config import settings
    from app.shopify.access import shopify_client

    if shop.lower() != settings.SHOPIFY_STORE_DOMAIN.lower():
        return None
    auth = shopify_client.auth
    token = await auth.get_access_token()
    if token == rejected:
        await auth.invalidate(rejected)
        token = await auth.get_access_token()
    return token


class ShopifyGraphQLAutoRefresh(ShopifyGraphQL):
    def __init__(self, shop: str, token: str, client: httpx.AsyncClient):
        super().__init__(shop, token, client)
        self._shop = shop

    async def query(self, query, variables=None, retries: int = 4):
        try:
            return await super().query(query, variables, retries)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 401:
                raise
            rejected = self.headers.get("X-Shopify-Access-Token", "")
            fresh = await _fresh_token(self._shop, rejected)
            if not fresh:
                raise
            self.headers["X-Shopify-Access-Token"] = fresh
            return await super().query(query, variables, retries)
