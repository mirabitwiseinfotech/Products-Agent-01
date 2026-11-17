"""Configured shared Shopify API client for application services."""

from app.core.config import settings
from app.shopify.client import ShopifyClient


shopify_client = ShopifyClient(
    shop_domain=settings.SHOPIFY_STORE_DOMAIN,
)
