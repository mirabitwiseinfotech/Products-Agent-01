"""
Main Shopify GraphQL client interface.

Responsibilities:
- Main ShopifyClient class coordinating store authentication and GraphQL communications.
- HTTP POST request transport with 45-second timeout and automatic 401 token invalidation/renewal.
- Single-store and multi-tenant authentication injection.
- Delegation of product searches, catalog scanning, and mutations to dedicated modules.
- Preservation of existing public API contracts and exception exports.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.core.config import settings
from app.shopify.auth import MerchantTokenAuthProvider, ShopifyAuthManager
from app.shopify.catalog_scanner import (
    PRODUCT_FIELDS,
    ShopifyProductScanError,
    get_product_count as _get_product_count,
    get_products as _get_products,
    scan_all_products as _scan_all_products,
)
from app.shopify.mutations import (
    APPROVABLE_PRODUCT_FIELDS,
    ShopifyMutationError,
    create_product_media as _create_product_media,
    normalize_product_id as _normalize_product_id,
    update_product_description as _update_product_description,
    update_product_fields as _update_product_fields,
)
from app.shopify.product_search import (
    ShopifyProductSearchError,
    ShopifyProductSearchResults,
    classify_shopify_search_error,
    search_products_by_title as _search_products_by_title,
)

logger = logging.getLogger(__name__)

__all__ = [
    "ShopifyClient",
    "ShopifyMutationError",
    "ShopifyProductSearchError",
    "ShopifyProductSearchResults",
    "ShopifyProductScanError",
    "classify_shopify_search_error",
    "APPROVABLE_PRODUCT_FIELDS",
]


class ShopifyClient:
    def __init__(
        self,
        shop_domain: str,
        auth: Any = None,
        access_token: str | None = None,
    ):
        if not shop_domain:
            raise ValueError(
                "Shop domain is required."
            )

        shop_domain = shop_domain.strip().lower()

        if (
            not shop_domain.endswith(".myshopify.com")
            or "://" in shop_domain
            or "/" in shop_domain
        ):
            raise ValueError(
                "Invalid Shopify store domain."
            )

        self.shop_domain = shop_domain

        self.url = (
            f"https://{self.shop_domain}"
            f"/admin/api/{settings.SHOPIFY_API_VERSION}/graphql.json"
        )

        if auth is not None:
            self.auth = auth
        elif access_token is not None:
            self.auth = MerchantTokenAuthProvider(access_token)
        else:
            # Every Shopify operation uses this same authentication manager.
            self.auth = ShopifyAuthManager(
                shop_domain=self.shop_domain,
                client_id=settings.SHOPIFY_CLIENT_ID,
                client_secret=(
                    settings.SHOPIFY_CLIENT_SECRET.get_secret_value()
                ),
            )

    # -------------------------------------------------
    # 1. COMMON GRAPHQL REQUEST
    # -------------------------------------------------

    async def graphql(
        self,
        query: str,
        variables: dict | None = None,
        *,
        include_response: bool = False,
    ):
        async def send_request(access_token: str):
            async with httpx.AsyncClient(timeout=45) as client:
                return await client.post(
                    self.url,
                    headers={
                        "X-Shopify-Access-Token": access_token,
                        "Content-Type": "application/json",
                    },
                    json={
                        "query": query,
                        "variables": variables or {},
                    },
                )

        # Get the centrally managed access token.
        access_token = await self.auth.get_access_token()

        response = await send_request(access_token)

        # Renew only when Shopify rejects the token.
        if response.status_code == 401:
            await self.auth.invalidate(access_token)
            access_token = await self.auth.get_access_token()
            response = await send_request(access_token)

        if response.status_code != 200:
            raise RuntimeError(f"Shopify API HTTP {response.status_code}.")

        result = response.json()

        if result.get("errors"):
            if not include_response:
                raise RuntimeError("Shopify returned GraphQL errors.")

        data = result.get("data")

        if data is None and not include_response:
            raise RuntimeError(
                "Shopify returned no GraphQL data."
            )

        return result if include_response else data

    # -------------------------------------------------
    # 2. NORMALIZE PRODUCT ID
    # -------------------------------------------------

    def normalize_product_id(self, product_id: str) -> str:
        return _normalize_product_id(product_id)

    # -------------------------------------------------
    # 3. TEST SHOPIFY CONNECTION
    # -------------------------------------------------

    async def test_connection(self):
        query = """
        query {
            shop {
                name
                myshopifyDomain
            }
        }
        """

        data = await self.graphql(query)
        return data["shop"]

    # -------------------------------------------------
    # 4. REUSABLE PRODUCT FIELDS
    # -------------------------------------------------

    def product_fields(self):
        return PRODUCT_FIELDS

    # -------------------------------------------------
    # 5. GET ONE EXACT PRODUCT
    # -------------------------------------------------

    async def get_product_by_id(self, product_id: str):
        product_gid = self.normalize_product_id(product_id)

        query = """
        query GetProductReadiness($id: ID!) {
            product(id: $id) {
                """ + self.product_fields() + """
            }
        }
        """

        data = await self.graphql(
            query,
            {"id": product_gid},
        )

        product = data.get("product")

        if not product:
            raise ValueError(
                f"Shopify product not found: {product_gid}"
            )

        if product.get("id") != product_gid:
            raise RuntimeError(
                "PRODUCT_ID_MISMATCH: Shopify returned a different product."
            )

        return product

    # -------------------------------------------------
    # 6. GET ALL PRODUCTS FOR AUDIT
    # -------------------------------------------------

    async def get_products(self, limit: int = 50):
        return await _get_products(self.graphql, limit=limit)

    async def get_product_count(self):
        return await _get_product_count(self.graphql)

    async def scan_all_products(self, progress_callback=None):
        """Fetch every product page and report whether the scan is complete."""
        return await _scan_all_products(
            self.graphql,
            self.shop_domain,
            progress_callback=progress_callback,
        )

    # -------------------------------------------------
    # 7. SEARCH PRODUCTS BY TITLE
    # -------------------------------------------------

    async def search_products_by_title(self, title: str):
        """Search all Shopify title matches, following every GraphQL page."""
        return await _search_products_by_title(
            self.graphql,
            self.shop_domain,
            title,
        )

    # -------------------------------------------------
    # 8. UPDATE ONLY PRODUCT DESCRIPTION
    # -------------------------------------------------

    async def update_product_description(
        self,
        product_id: str,
        description_html: str,
    ):
        return await _update_product_description(
            self.graphql,
            self.normalize_product_id,
            product_id,
            description_html,
        )

    # -------------------------------------------------
    # 9. UPDATE APPROVED PRODUCT FIELDS
    # -------------------------------------------------

    async def update_product_fields(
        self,
        product_id: str,
        updates: dict,
        *,
        return_response: bool = False,
    ):
        return await _update_product_fields(
            self.graphql,
            self.normalize_product_id,
            product_id,
            updates,
            return_response=return_response,
        )

    # -------------------------------------------------
    # 10. CREATE PRODUCT MEDIA (IMAGE ADDITION)
    # -------------------------------------------------

    async def create_product_media(
        self,
        product_id: str,
        media: dict | list,
        *,
        return_response: bool = False,
    ):
        return await _create_product_media(
            self.graphql,
            self.normalize_product_id,
            product_id,
            media,
            return_response=return_response,
        )
