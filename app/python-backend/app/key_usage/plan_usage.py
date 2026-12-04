"""Per-plan AI usage, built with pandas and numpy. (plan-usage)

Groups one shop's ai_usage rows by the billing plan that was active when each
request was made. Rows saved before plan tracking have no plan_key and show as
"unassigned".
"""

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import pandas as pd

from app.schemas.shopify_connection import normalize_shop_domain
from app.services.ai_usage_service import ai_usage_collection

UNASSIGNED = "unassigned"
PLAN_ORDER = ["free", "starter", "growth", "pro", UNASSIGNED]
MAX_ROWS = 200_000

_PROJECTION = {
    "_id": 0, "plan_key": 1, "provider": 1, "model": 1, "credential_source": 1,
    "success": 1, "request_id": 1, "prompt_tokens": 1, "completion_tokens": 1,
    "total_tokens": 1, "estimated_cost_usd": 1, "created_at": 1,
}
_NUMERIC = ["prompt_tokens", "completion_tokens", "total_tokens", "estimated_cost_usd"]


def _records(df: pd.DataFrame) -> list:
    return json.loads(df.to_json(orient="records", date_format="iso"))


def _empty(days: int, plan) -> dict:
    return {
        "days": days, "plan": plan, "by_plan": [], "rows": [],
        "totals": {"requests": 0, "answers": 0, "total_tokens": 0, "credits_used": 0},
    }


def _plan_sort(df: pd.DataFrame, extra=None, extra_asc=True) -> pd.DataFrame:
    order = {k: i for i, k in enumerate(PLAN_ORDER)}
    df = df.copy()
    df["_o"] = df["plan_key"].map(lambda k: order.get(k, len(order)))
    cols, asc = ["_o"], [True]
    if extra:
        cols.append(extra)
        asc.append(extra_asc)
    return df.sort_values(cols, ascending=asc).drop(columns="_o")


def build_plan_usage(shop_domain, days=30, feature="agent-chat", plan=None, credits_fn=None, tz_offset_minutes=0) -> dict:
    try:
        shop = normalize_shop_domain(shop_domain)
    except Exception:
        shop = str(shop_domain).strip().lower()

    now_utc = datetime.now(timezone.utc)
    if days == 1:
        offset = timedelta(minutes=int(tz_offset_minutes or 0))
        local_midnight = (now_utc - offset).replace(hour=0, minute=0, second=0, microsecond=0)
        since = local_midnight + offset
    else:
        since = now_utc - timedelta(days=days)
    match: dict[str, Any] = {"shop_domain": shop, "created_at": {"$gte": since}}
    if feature:
        match["feature"] = feature

    docs = list(ai_usage_collection.find(match, _PROJECTION).limit(MAX_ROWS))
    if not docs:
        return _empty(days, plan)

    df = pd.DataFrame(docs)
    for col in _NUMERIC:
        if col not in df:
            df[col] = 0
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)
    for col, default in (
        ("plan_key", None), ("provider", "unknown"), ("model", "unknown"),
        ("credential_source", "platform"), ("request_id", None), ("success", True),
    ):
        if col not in df:
            df[col] = default
    df["plan_key"] = df["plan_key"].fillna(UNASSIGNED).replace("", UNASSIGNED).astype(str)
    df["provider"] = df["provider"].fillna("unknown")
    df["model"] = df["model"].fillna("unknown")
    df["credential_source"] = df["credential_source"].fillna("platform")
    df["success"] = df["success"].fillna(True).astype(bool)
    df["created_at"] = pd.to_datetime(df["created_at"], utc=True)

    if plan:
        df = df[df["plan_key"] == plan]
        if df.empty:
            return _empty(days, plan)

    grouped = (
        df.groupby(["plan_key", "provider", "model", "credential_source"], sort=False)
        .agg(
            requests=("total_tokens", "size"),
            failed=("success", lambda s: int((~s).sum())),
            prompt_tokens=("prompt_tokens", "sum"),
            completion_tokens=("completion_tokens", "sum"),
            total_tokens=("total_tokens", "sum"),
            estimated_cost_usd=("estimated_cost_usd", "sum"),
            last_used=("created_at", "max"),
        )
        .reset_index()
    )
    if credits_fn is None:
        grouped["credits_used"] = 0
    else:
        grouped["credits_used"] = [
            0 if r.credential_source == "merchant"
            else int(credits_fn(r.provider, r.model, int(r.prompt_tokens), int(r.completion_tokens), float(r.estimated_cost_usd)))
            for r in grouped.itertuples(index=False)
        ]

    has_id = df["request_id"].notna() & (df["request_id"].astype(str) != "")
    answer_rows = df[df["success"] & has_id]
    answers = answer_rows.groupby("plan_key")["request_id"].nunique()
    app_answers = answer_rows[answer_rows["credential_source"] != "merchant"].groupby("plan_key")["request_id"].nunique()
    id_tokens = df[has_id].groupby("plan_key")["total_tokens"].sum()

    by_plan = grouped.groupby("plan_key", sort=False).agg(
        requests=("requests", "sum"),
        failed=("failed", "sum"),
        prompt_tokens=("prompt_tokens", "sum"),
        completion_tokens=("completion_tokens", "sum"),
        total_tokens=("total_tokens", "sum"),
        credits_used=("credits_used", "sum"),
        last_used=("last_used", "max"),
    )
    by_plan["answers"] = answers.reindex(by_plan.index).fillna(0).astype(int)
    by_plan["app_key_answers"] = app_answers.reindex(by_plan.index).fillna(0).astype(int)
    tok = id_tokens.reindex(by_plan.index).fillna(0)
    by_plan["avg_tokens_per_answer"] = np.where(by_plan["answers"] > 0, tok / by_plan["answers"].replace(0, 1), 0).astype(int)
    by_plan["avg_credits_per_answer"] = np.where(
        by_plan["app_key_answers"] > 0, by_plan["credits_used"] / by_plan["app_key_answers"].replace(0, 1), 0
    ).round(1)
    by_plan = _plan_sort(by_plan.reset_index())
    grouped = _plan_sort(grouped, "total_tokens", False)

    totals = {
        "requests": int(np.sum(by_plan["requests"])),
        "answers": int(np.sum(by_plan["answers"])),
        "total_tokens": int(np.sum(by_plan["total_tokens"])),
        "credits_used": int(np.sum(by_plan["credits_used"])),
    }
    return {
        "days": days,
        "plan": plan,
        "by_plan": _records(by_plan),
        "rows": _records(grouped.drop(columns=["estimated_cost_usd"])),
        "totals": totals,
    }