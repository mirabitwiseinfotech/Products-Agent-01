"""Verifies Shopify App Bridge session tokens (HS256 JWT) using only the standard library."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from urllib.parse import urlparse

from . import config

SHOP_RE = re.compile(r"^[a-z0-9][a-z0-9\-]*\.myshopify\.com$")


class AuthError(Exception):
    pass


def _b64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def verify_session_token(token: str) -> str:
    """Returns the shop domain (e.g. greenroot-vaezy4pd.myshopify.com) or raises AuthError."""
    if not config.SHOPIFY_API_SECRET or not config.SHOPIFY_API_KEY:
        raise AuthError("SHOPIFY_API_KEY / SHOPIFY_API_SECRET are not set")
    try:
        head, body, sig = token.split(".")
        expected = hmac.new(config.SHOPIFY_API_SECRET.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _b64(sig)):
            raise AuthError("bad signature")
        payload = json.loads(_b64(body))
    except (ValueError, json.JSONDecodeError) as exc:
        raise AuthError("malformed token") from exc

    now = time.time()
    if payload.get("exp", 0) < now - 10 or payload.get("nbf", 0) > now + 10:
        raise AuthError("token expired")
    if payload.get("aud") != config.SHOPIFY_API_KEY:
        raise AuthError("wrong audience")
    shop = urlparse(payload.get("dest", "")).netloc
    if not SHOP_RE.match(shop):
        raise AuthError("bad shop")
    return shop
