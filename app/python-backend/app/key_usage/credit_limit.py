"""Stops platform-paid AI requests once a shop has used its plan credits."""

import asyncio
import json
import logging
from datetime import datetime, timezone

logger = logging.getLogger("uvicorn.error")

# POST paths that start AI work. Approvals, rejections and history are not listed.
AI_PATHS = {
    "/api/v1/agent-chat/message",
    "/api/v1/agent-chat/next-batch",
    "/api/v1/agent-chat/research-test",
    "/api/v1/agent-chat/retry-batch",
    "/api/v1/report/product",
    "/api/v1/report/bulk",
    "/api/v1/merchant-images/generate",
    "/api/v1/collection-seo/propose",
    "/api/v1/collection-seo/propose-v2",
    "/api/v1/collection-seo/propose-v2/start",
    "/api/v1/collection-seo/category-search-phrases",
    "/api/v1/collection-seo/category-search-phrases/batch",
    "/api/v1/agent/chat",
    "/api/v1/agent/proposals",
}
# Always paid by the platform, even when the merchant has their own Gemini key.
ALWAYS_PLATFORM = {"/api/v1/merchant-images/generate"}
# Routes with an id inside the path cannot be listed exactly, so they are matched by their ending.
AI_SUFFIXES = ("/category-proposal", "/value-proposals")

MESSAGE = (
    "You have used all the AI credits in your plan for this period. "
    "Open Billing to upgrade. You can still view history and approve existing proposals."
)


def parse_time(value):
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def credits_since(shop, start):
    """Platform-key credits recorded for the shop since the period started."""
    from app.db.mongodb import ai_usage_collection
    from app.key_usage.request_tables import _call
    from app.schemas.shopify_connection import normalize_shop_domain

    try:
        shop = normalize_shop_domain(shop)
    except Exception:
        shop = shop.strip().lower()
    calls = (_call(r) for r in ai_usage_collection.find(
        {"shop_domain": shop, "created_at": {"$gte": start}}
    ))
    return sum(c["credits"] for c in calls if c["key_source"] != "merchant")


class CreditLimitMiddleware:
    """Pure ASGI middleware. If usage cannot be checked, the request is allowed and logged."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = (scope.get("path") or "").rstrip("/")
        if scope["type"] != "http" or scope.get("method") != "POST" or (path not in AI_PATHS and not path.endswith(AI_SUFFIXES)):
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v.decode("latin-1").strip() for k, v in scope.get("headers", [])}
        if headers.get(b"x-gemini-api-key") and path not in ALWAYS_PLATFORM:
            await self.app(scope, receive, send)
            return

        if await self._exhausted(headers, path):
            body = json.dumps({"detail": MESSAGE, "code": "CREDITS_EXHAUSTED"}).encode()
            await send({
                "type": "http.response.start",
                "status": 409,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            })
            await send({"type": "http.response.body", "body": body})
            return

        await self.app(scope, receive, send)

    async def _exhausted(self, headers, path):
        try:
            shop = headers.get(b"x-shop-domain")
            limit = float(headers.get(b"x-plan-credits") or "nan")
            end = parse_time(headers.get(b"x-period-end") or "")
            if not shop or not end or limit != limit:
                logger.warning("[credits] not checked, plan headers missing: %s", path)
                return False
            from datetime import timedelta

            used = await asyncio.to_thread(credits_since, shop, end - timedelta(days=30))
            return used >= limit
        except Exception as exc:
            logger.warning("[credits] check failed, request allowed: %s", exc)
            return False
