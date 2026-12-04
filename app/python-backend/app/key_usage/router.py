"""GET /api/v1/gemini-key/usage: usage of the merchant's own Gemini key (Pro plan)."""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query, Request

from app.db.mongodb import ai_usage_collection
from app.key_usage.pricing import estimate_cost
from app.schemas.shopify_connection import normalize_shop_domain

router = APIRouter(prefix="/gemini-key", tags=["gemini-key"])

_index_ready = False


def _ensure_index() -> None:
    global _index_ready
    if _index_ready:
        return
    try:
        ai_usage_collection.create_index(
            [("credential_source", 1), ("shop_domain", 1), ("created_at", -1)]
        )
        _index_ready = True
    except Exception:
        pass


def _iso(value) -> str | None:
    if not value:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


@router.get("/usage")
def gemini_key_usage(request: Request, days: int = Query(30, ge=1, le=365)):
    raw_shop = request.headers.get("x-shop-domain")
    if not raw_shop:
        raise HTTPException(status_code=400, detail="Missing X-Shop-Domain header.")
    try:
        shop = normalize_shop_domain(raw_shop)
    except Exception:
        shop = raw_shop.strip().lower()

    _ensure_index()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    base = {
        "credential_source": "merchant",
        "shop_domain": shop,
        "provider": "gemini",
        "created_at": {"$gte": since},
    }

    try:
        groups = list(
            ai_usage_collection.aggregate(
                [
                    {"$match": {**base, "success": True}},
                    {
                        "$group": {
                            "_id": {
                                "feature": {"$ifNull": ["$feature", "general"]},
                                "model": "$model",
                            },
                            "requests": {"$sum": 1},
                            "prompt_tokens": {"$sum": "$prompt_tokens"},
                            "completion_tokens": {"$sum": "$completion_tokens"},
                            "last_used": {"$max": "$created_at"},
                        }
                    },
                    {"$sort": {"last_used": -1}},
                ]
            )
        )
        failed = ai_usage_collection.count_documents({**base, "success": False})
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Usage data unavailable: {exc}")

    rows = []
    totals = {"requests": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cost_usd": 0.0}
    last_used = None

    for g in groups:
        model = g["_id"].get("model")
        p, c = int(g["prompt_tokens"]), int(g["completion_tokens"])
        cost = estimate_cost(model, p, c)
        rows.append(
            {
                "feature": g["_id"]["feature"],
                "model": model,
                "requests": g["requests"],
                "prompt_tokens": p,
                "completion_tokens": c,
                "total_tokens": p + c,
                "cost_usd": round(cost, 6),
                "last_used": _iso(g["last_used"]),
            }
        )
        totals["requests"] += g["requests"]
        totals["prompt_tokens"] += p
        totals["completion_tokens"] += c
        totals["total_tokens"] += p + c
        totals["cost_usd"] += cost
        if g["last_used"] and (last_used is None or g["last_used"] > last_used):
            last_used = g["last_used"]

    totals["cost_usd"] = round(totals["cost_usd"], 6)
    totals["failed_requests"] = failed

    return {"shop": shop, "days": days, "totals": totals, "rows": rows, "last_used": _iso(last_used)}