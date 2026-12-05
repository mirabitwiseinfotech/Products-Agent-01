"""GET /api/v1/ai-usage/table: token usage for the billing page. (token-router)"""

from fastapi import APIRouter, HTTPException, Query, Request

from app.key_usage.pricing import estimate_cost
from app.schemas.shopify_connection import normalize_shop_domain
from app.services.ai_usage_service import get_token_usage_table, get_token_usage_table_fast

router = APIRouter(prefix="/ai-usage", tags=["ai-usage"])

# Same rule as billingplans.js: 1 credit = $0.001 of AI cost
CREDIT_USD = 0.001


@router.get("/table")
def ai_usage_table(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    feature: str = Query("agent-chat"),
    own_key: bool = Query(False),
    tz_offset_minutes: int = Query(0, ge=-840, le=840),
):
    raw_shop = request.headers.get("x-shop-domain")
    if not raw_shop:
        raise HTTPException(status_code=400, detail="Missing X-Shop-Domain header.")
    try:
        shop = normalize_shop_domain(raw_shop)
    except Exception:
        shop = raw_shop.strip().lower()

    data = get_token_usage_table_fast(
        shop_domain=shop,
        days=days,
        feature=feature,
        include_own_key=own_key,
        tz_offset_minutes=tz_offset_minutes,
    )

    from app.key_usage.request_tables import credits_by_group

    saved = credits_by_group(shop, days, feature, own_key, tz_offset_minutes)
    total_credits = 0
    for row in data["rows"]:
        if row["provider"] == "gemini":
            cost = estimate_cost(row["model"], row["prompt_tokens"], row["completion_tokens"])
        else:
            cost = row.get("estimated_cost_usd", 0.0)
        # Merchant-owned keys never use internal credits; provider cost is not sent to the browser.
        source = "merchant" if row["key_source"] == "merchant" else "platform"
        credits = round(saved.get((row["provider"], row["model"], source), 0.0), 2)
        row["credits_used"] = credits
        row.pop("estimated_cost_usd", None)
        total_credits += credits

    answers = data["answers"]
    data["shop"] = shop
    data["credits_used"] = round(total_credits, 2)
    data["avg_credits_per_answer"] = round(total_credits / answers, 1) if answers else 0
    return data

# --- plan-usage-route (added) ---
@router.get("/table-by-plan")
def ai_usage_table_by_plan(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    feature: str = Query("agent-chat"),
    plan: str | None = Query(None),
    tz_offset_minutes: int = Query(0, ge=-840, le=840),
):
    """Same usage as /table, split per billing plan (pandas and numpy)."""
    from app.key_usage.plan_usage import build_plan_usage

    raw_shop = request.headers.get("x-shop-domain")
    if not raw_shop:
        raise HTTPException(status_code=400, detail="Missing X-Shop-Domain header.")

    def credits_fn(provider, model, prompt_tokens, completion_tokens, est_cost_usd):
        cost = estimate_cost(model, prompt_tokens, completion_tokens) if provider == "gemini" else est_cost_usd
        return round(cost / CREDIT_USD)

    plan_key = (plan or "").strip().lower() or None
    return build_plan_usage(
        raw_shop,
        days=days,
        feature=feature,
        plan=plan_key,
        credits_fn=credits_fn,
        tz_offset_minutes=tz_offset_minutes,
    )


# --- request-tables (added) ---
def _request_shop(request: Request) -> str:
    raw = request.headers.get("x-shop-domain")
    if not raw:
        raise HTTPException(status_code=400, detail="Missing X-Shop-Domain header.")
    try:
        return normalize_shop_domain(raw)
    except Exception:
        return raw.strip().lower()


@router.get("/requests")
def ai_usage_requests(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    own_key: bool = Query(False),
    tz_offset_minutes: int = Query(0, ge=-840, le=840),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    from app.key_usage.request_tables import requests_table

    return requests_table(_request_shop(request), days, own_key, tz_offset_minutes, page, page_size)


@router.get("/calls")
def ai_usage_calls(
    request: Request,
    days: int = Query(30, ge=1, le=365),
    own_key: bool = Query(False),
    tz_offset_minutes: int = Query(0, ge=-840, le=840),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    from app.key_usage.request_tables import calls_table

    return calls_table(_request_shop(request), days, own_key, tz_offset_minutes, page, page_size)


from fastapi import Request as _PeriodRequest


@router.get("/period-credits")
def ai_usage_period_credits(request: _PeriodRequest, days: int = 30):
    """Credits recorded for platform-key requests over the last N days (display only)."""
    from app.key_usage.request_tables import credits_by_group

    shop = request.headers.get("x-shop-domain") or request.headers.get("X-Shop-Domain")
    if not shop:
        return {"credits_used": 0, "days": 0}
    start_text = request.query_params.get("since")
    if start_text:
        from app.key_usage.credit_limit import credits_since, parse_time

        start = parse_time(start_text)
        if start:
            return {"credits_used": round(credits_since(shop, start), 2), "days": days}
    days = max(1, min(int(days), 31))
    totals = credits_by_group(shop, days, None, False, 0)
    return {"credits_used": round(sum(totals.values()), 2), "days": days}
