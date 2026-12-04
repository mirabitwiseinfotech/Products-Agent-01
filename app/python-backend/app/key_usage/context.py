"""Per-request context for usage tracking: which shop, which feature, which key."""

import re
import uuid  # token-capture
from contextvars import ContextVar
from typing import Any, Optional

from app.core.byo_gemini_key import current_gemini_key

current_shop_domain: ContextVar[Optional[str]] = ContextVar("current_shop_domain", default=None)
current_feature: ContextVar[str] = ContextVar("current_feature", default="general")
current_request_id: ContextVar[Optional[str]] = ContextVar("current_request_id", default=None)  # token-capture

_SHOP_HEADER = b"x-shop-domain"


def _feature_from_path(path: str) -> str:
    """Label calls by API area, e.g. /api/v1/agent-chat/... -> agent-chat."""
    match = re.match(r"^/api/v1/([^/]+)", path or "")
    return match.group(1) if match else "general"


class ShopContextMiddleware:
    """Pure ASGI middleware: remembers the shop and feature for this request only."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        shop = None
        for name, value in scope.get("headers", []):
            if name == _SHOP_HEADER:
                shop = value.decode("latin-1").strip().lower() or None
                break

        shop_token = current_shop_domain.set(shop)
        feature_token = current_feature.set(_feature_from_path(scope.get("path", "")))
        request_token = current_request_id.set(uuid.uuid4().hex)  # token-capture
        try:
            await self.app(scope, receive, send)
        finally:
            current_shop_domain.reset(shop_token)
            current_feature.reset(feature_token)
            current_request_id.reset(request_token)  # token-capture


def usage_extra(provider: str, res: Any = None) -> dict:
    """Extra fields for record_ai_usage: shop, feature, key source and real token counts."""
    extra: dict = {
        "shop_domain": current_shop_domain.get(),
        "feature": current_feature.get(),
        "credential_source": (
            "merchant" if str(provider).lower() == "gemini" and current_gemini_key.get() else "platform"
        ),
    }

    meta = getattr(res, "usage_metadata", None)
    if meta is not None:
        prompt = getattr(meta, "prompt_token_count", None)
        total = getattr(meta, "total_token_count", None)
        if prompt is not None and total is not None:
            extra["prompt_tokens"] = int(prompt)
            # total - prompt also counts Gemini "thinking" tokens, which are billed as output
            extra["completion_tokens"] = max(0, int(total) - int(prompt))
    # token-capture: request id + real token counts for providers that return only text
    extra["request_id"] = current_request_id.get()
    if "prompt_tokens" not in extra:
        try:
            from app.key_usage import token_capture

            captured = token_capture.pop()
        except Exception:
            captured = None
        if captured:
            extra["prompt_tokens"] = captured["prompt_tokens"]
            extra["completion_tokens"] = captured["completion_tokens"]
        else:
            extra["tokens_estimated"] = True
    return extra
# --- agent-link (added) ---
current_agent_name: ContextVar[Optional[str]] = ContextVar("current_agent_name", default=None)
current_parent_request_id: ContextVar[Optional[str]] = ContextVar("current_parent_request_id", default=None)


# --- request-link (added) ---
_call_without_parent_reset = ShopContextMiddleware.__call__


async def _call_with_parent_reset(self, scope, receive, send):
    token = current_parent_request_id.set(None)
    try:
        await _call_without_parent_reset(self, scope, receive, send)
    finally:
        current_parent_request_id.reset(token)


ShopContextMiddleware.__call__ = _call_with_parent_reset


# --- image-tracking (added) ---
current_image_size: ContextVar[Optional[tuple]] = ContextVar("current_image_size", default=None)
