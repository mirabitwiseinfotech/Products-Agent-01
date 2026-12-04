"""Bind a follow-up request to the merchant request that created its task."""

import logging

from bson import ObjectId

from app.core.config import settings
from app.key_usage.context import current_parent_request_id
from app.repositories import workflow_state
from app.schemas.shopify_connection import normalize_shop_domain

logger = logging.getLogger(__name__)


def bind_origin(task_id, shop_domain=None):
    """Never raises: tracking must not break the merchant's action."""
    try:
        if not task_id:
            return
        store = normalize_shop_domain(shop_domain) if shop_domain else settings.SHOPIFY_STORE_DOMAIN
        task = workflow_state.task_collection.find_one(
            {"_id": ObjectId(task_id), "store": store}, {"origin_request_id": 1}
        )
        if task and task.get("origin_request_id"):
            current_parent_request_id.set(task["origin_request_id"])
    except Exception as exc:
        logger.warning("Could not link follow-up request: %s", exc)
