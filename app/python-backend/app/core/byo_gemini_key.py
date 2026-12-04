"""Per-request Gemini API key (Pro plan: the merchant's own key).

The Shopify app server sends the key in the X-Gemini-Api-Key header, only for
shops on the Pro plan that saved a key. While that request is handled, every
google.genai Client that gets created uses that key. Requests without the
header keep using the built-in key from .env, exactly as before.
"""

import logging
from contextvars import ContextVar
from typing import Optional

logger = logging.getLogger("uvicorn.error")

_HEADER = b"x-gemini-api-key"
current_gemini_key: ContextVar[Optional[str]] = ContextVar(
    "current_gemini_key", default=None
)


class ByoGeminiKeyMiddleware:
    """Pure ASGI middleware: keeps the header value for this request only."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        key = None
        for name, value in scope.get("headers", []):
            if name == _HEADER:
                key = value.decode("latin-1").strip() or None
                break

        token = current_gemini_key.set(key)
        try:
            await self.app(scope, receive, send)
        finally:
            current_gemini_key.reset(token)


def install_client_override() -> None:
    """Make google.genai.Client use the request's key when one is present."""
    try:
        from google import genai
    except Exception:
        logger.warning("google.genai is not available; own-key override disabled")
        return

    if getattr(genai.Client, "_byo_key_patched", False):
        return

    original_client = genai.Client

    def client_with_request_key(*args, **kwargs):
        key = current_gemini_key.get()
        if key:
            kwargs["api_key"] = key
            logger.info("Gemini client created with merchant key ending %s", key[-4:])
        return original_client(*args, **kwargs)

    client_with_request_key._byo_key_patched = True
    genai.Client = client_with_request_key