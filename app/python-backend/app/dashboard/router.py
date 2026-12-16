"""FastAPI routes: /api/dashboard/snapshot, /stream (live SSE), /export.csv"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse, StreamingResponse

from . import config
from .auth import SHOP_RE, AuthError, verify_session_token
from .service import DashboardService, to_csv
from .shopify_graphql import ShopifyGraphQL
from .shopify_graphql_refresh import ShopifyGraphQLAutoRefresh
from .store import MongoStore

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

_store = MongoStore()
_http = httpx.AsyncClient()


def _client_for(shop: str) -> ShopifyGraphQL:
    token = _store.access_token(shop)
    if not token and config.ALLOW_DEV_AUTH:
        from app.core.config import settings

        if shop.lower() == settings.SHOPIFY_STORE_DOMAIN.lower():
            token = config.DEV_ADMIN_TOKEN
    if not token:
        raise HTTPException(404, f"No access token stored for {shop}")
    return ShopifyGraphQLAutoRefresh(shop, token, _http)


async def _products(shop: str):
    return await _client_for(shop).fetch_products()


async def _billing(shop: str):
    return await _client_for(shop).fetch_billing()


service = DashboardService(_store, _products, _billing)


def current_shop(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        try:
            return verify_session_token(header[7:])
        except AuthError as exc:
            raise HTTPException(401, str(exc))
    dev_shop = request.query_params.get("shop", "")
    if config.ALLOW_DEV_AUTH and SHOP_RE.match(dev_shop):
        return dev_shop
    raise HTTPException(401, "Missing session token")


def _range(value: int) -> int:
    return value if value in (1, 7, 30, 90) else 30


@router.get("/snapshot")
async def snapshot(request: Request, range: int = 30):
    return await service.snapshot(current_shop(request), _range(range))


@router.get("/export.csv", response_class=PlainTextResponse)
async def export_csv(request: Request, range: int = 30):
    snap = await service.snapshot(current_shop(request), _range(range))
    return PlainTextResponse(to_csv(snap), headers={"Content-Disposition": 'attachment; filename="growth-report.csv"'})


@router.get("/stream")
async def stream(request: Request, range: int = 30):
    shop = current_shop(request)
    days = _range(range)

    async def _events():
        started, last_hash, last_ping = time.monotonic(), "", 0.0
        while time.monotonic() - started < config.STREAM_MAX_SECONDS:
            if await request.is_disconnected():
                return
            try:
                snap = await service.snapshot(shop, days)
                body = json.dumps({k: v for k, v in snap.items() if k != "generated_at"}, separators=(",", ":"))
                digest = hashlib.md5(body.encode()).hexdigest()
                if digest != last_hash:  # only push when something actually changed
                    last_hash = digest
                    yield f"event: snapshot\ndata: {json.dumps(snap, separators=(',', ':'))}\n\n"
                elif time.monotonic() - last_ping > 10:
                    last_ping = time.monotonic()
                    yield f"event: ping\ndata: {snap['generated_at']}\n\n"
            except Exception as exc:  # keep the stream alive, tell the client
                yield f"event: problem\ndata: {json.dumps({'message': str(exc)[:200]})}\n\n"
            await asyncio.sleep(config.STREAM_INTERVAL_SECONDS)

    async def events():
        try:
            async for chunk in _events():
                yield chunk
        except asyncio.CancelledError:
            return

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
