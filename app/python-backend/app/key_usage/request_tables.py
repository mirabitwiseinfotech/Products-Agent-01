"""Request summary and per-call usage rows for the billing page."""

from datetime import timezone

from app.db.mongodb import ai_usage_collection
from app.key_usage.pricing import estimate_cost
from app.repositories.workflow_state import message_collection
from app.services.ai_usage_service import _period_start

CREDIT_USD = 0.001


def _iso(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _call(r):
    merchant = r.get("credential_source") == "merchant"
    success = r.get("success") is not False
    prompt = r.get("prompt_tokens") or 0
    completion = r.get("completion_tokens") or 0
    credits = r.get("credits_charged")
    if credits is None:  # records saved before credits were stored
        if r.get("provider") == "gemini":
            cost = estimate_cost(r.get("model"), prompt, completion)
        else:
            cost = r.get("estimated_cost_usd") or 0.0
        credits = 0.0 if (merchant or not success) else cost / CREDIT_USD
    elif merchant or not success:
        credits = 0.0
    return {
        "request_key": str(r.get("parent_request_id") or r.get("request_id") or r.get("_id")),
        "created_at": _iso(r.get("created_at")),
        "agent": r.get("agent_name") or "unknown",
        "provider": r.get("provider"),
        "model": r.get("model"),
        "usage_type": r.get("usage_type") or "text",
        "feature": r.get("feature"),
        "key_source": "merchant" if merchant else "platform",
        "input_tokens": prompt,
        "output_tokens": completion,
        "total_tokens": r.get("total_tokens") or 0,
        "images": r.get("image_count") or 0,
        "credits": round(float(credits), 4),
        "success": success,
    }


def _load(shop, days, own_key, tz_offset_minutes):
    since = _period_start(days, tz_offset_minutes)
    query = {"shop_domain": shop, "created_at": {"$gte": since}}
    calls = [_call(r) for r in ai_usage_collection.find(query)]
    hidden = set()
    if not own_key:
        hidden = {c["request_key"] for c in calls if c["key_source"] == "merchant"}
        calls = [c for c in calls if c["key_source"] != "merchant"]
    return since, calls, hidden


def _page(items, page, page_size):
    start = (page - 1) * page_size
    return items[start:start + page_size]


def calls_table(shop, days=30, own_key=False, tz_offset_minutes=0, page=1, page_size=25):
    _, calls, _ = _load(shop, days, own_key, tz_offset_minutes)
    calls.sort(key=lambda c: c["created_at"] or "", reverse=True)
    return {"total": len(calls), "page": page, "rows": _page(calls, page, page_size)}


def requests_table(shop, days=30, own_key=False, tz_offset_minutes=0, page=1, page_size=25):
    since, calls, hidden = _load(shop, days, own_key, tz_offset_minutes)
    rows = {}

    def row_for(key):
        return rows.setdefault(key, {"request_id": key, "request": None, "created_at": None, "calls": []})

    messages = message_collection.find({
        "store": shop, "role": "merchant",
        "created_at": {"$gte": since}, "parent_request_id": {"$exists": True},
    })
    for m in sorted(messages, key=lambda m: m["created_at"]):
        key = str(m["parent_request_id"])
        if key in hidden and not any(c["request_key"] == key for c in calls):
            continue
        row = row_for(key)
        if row["request"] is None:
            row["request"] = str(m.get("content") or "")[:200]
            row["created_at"] = _iso(m["created_at"])

    for c in sorted(calls, key=lambda c: c["created_at"] or ""):
        row = row_for(c["request_key"])
        row["created_at"] = row["created_at"] or c["created_at"]
        row["calls"].append(c)

    for row in rows.values():
        items = row["calls"]
        failed = sum(1 for c in items if not c["success"])
        if not items:
            row["status"] = "no AI used"
        elif failed == len(items):
            row["status"] = "failed"
        else:
            row["status"] = "partial" if failed else "success"
        row["request"] = row["request"] or "(" + str(items[0]["feature"] or "activity") + ")"
        row["agents"] = sorted({c["agent"] for c in items})
        row["ai_calls"] = sum(1 for c in items if c["usage_type"] != "image")
        for field in ("images", "input_tokens", "output_tokens", "total_tokens"):
            row[field] = sum(c[field] for c in items)
        row["credits"] = round(sum(c["credits"] for c in items), 4)

    ordered = sorted(rows.values(), key=lambda r: r["created_at"] or "", reverse=True)
    totals = {"requests": len(ordered), "requests_with_ai": sum(1 for r in ordered if r["calls"])}
    for field in ("ai_calls", "images", "total_tokens"):
        totals[field] = sum(r[field] for r in ordered)
    totals["credits"] = round(sum(r["credits"] for r in ordered), 4)
    return {"total": len(ordered), "page": page, "totals": totals, "rows": _page(ordered, page, page_size)}


def credits_by_group(shop, days, feature, own_key, tz_offset_minutes):
    """Saved credits per (provider, model, key source), for the older tables."""
    query = {"shop_domain": shop, "created_at": {"$gte": _period_start(days, tz_offset_minutes)}}
    if feature:
        query["feature"] = feature
    totals = {}
    for r in ai_usage_collection.find(query):
        c = _call(r)
        if own_key or c["key_source"] != "merchant":
            key = (r.get("provider"), r.get("model"), c["key_source"])
            totals[key] = totals.get(key, 0.0) + c["credits"]
    return totals
