"""Remembers the billing plan of the request being handled. (plan-context)"""

import re
from contextvars import ContextVar

_plan_key: ContextVar = ContextVar("plan_key", default=None)
_VALID = re.compile(r"^[a-z0-9_-]{1,32}$")


def _clean(value):
    v = (value or "").strip().lower()
    return v if _VALID.match(v) else None


def get_current_plan_key():
    return _plan_key.get()


class PlanKeyMiddleware:
    """Pure ASGI middleware: reads X-Plan-Key and keeps it for the whole request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        raw = None
        for name, value in scope.get("headers", []):
            if name == b"x-plan-key":
                raw = value.decode("latin-1")
                break
        token = _plan_key.set(_clean(raw))
        try:
            await self.app(scope, receive, send)
        finally:
            _plan_key.reset(token)