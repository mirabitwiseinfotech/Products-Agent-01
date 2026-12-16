"""Builds the live dashboard snapshot from Shopify GraphQL + MongoDB. No static numbers."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from . import config
from .scoring import improvement_areas, score_all
from .store import Store


def _day(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d")


def _pct_change(now: float, before: float | None) -> float | None:
    if before in (None, 0):
        return None
    return round(100 * (now - before) / before, 1)


def plan_limit(plan_name: str) -> int:
    name = plan_name.lower()
    for key in ("pro", "growth", "starter", "free"):
        if key in name:
            return config.PLAN_CREDITS[key]
    return config.PLAN_CREDITS["free"]


def usage_period_start(renews_at: str | None, now: datetime) -> datetime:
    if renews_at:
        try:
            return datetime.fromisoformat(renews_at.replace("Z", "+00:00")) - timedelta(days=30)
        except ValueError:
            pass
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def derive_activity(products: list[dict[str, Any]], limit: int = 6) -> list[dict[str, Any]]:
    """Fallback when no agent activity is recorded yet: recent Shopify product updates."""
    rows = sorted([p for p in products if p.get("updated_at")], key=lambda p: p["updated_at"], reverse=True)[:limit]
    return [{"ts": p["updated_at"], "label": f"{p['title'][:48]} updated", "kind": "Shopify", "count": 1} for p in rows]


def _scoped(scored, now, range_days):
    """Products touched (updated in Shopify) inside the selected range. Agent changes land here."""
    cutoff = now - timedelta(days=range_days)
    out = []
    for p in scored:
        try:
            u = datetime.fromisoformat((p.get("updated_at") or "").replace("Z", "+00:00"))
        except ValueError:
            continue
        if u >= cutoff:
            out.append(p)
    return out

def build_snapshot(
    *, shop: str, products: list[dict[str, Any]], billing: dict[str, Any], used_credits: float,
    history: list[dict[str, Any]], benchmark: dict[str, float], activity: list[dict[str, Any]],
    range_days: int, now: datetime,
) -> dict[str, Any]:
    scored = score_all(products)
    total = len(scored)
    improved = sum(
        1 for p in scored
        if p["score"] >= config.IMPROVED_THRESHOLD
        and not (
            p["issues"]["missing_alt_text"]
            or p["issues"]["missing_category"]
            or p["issues"]["weak_seo"]
        )
    )
    remaining = total - improved
    avg_score = round(sum(p["score"] for p in scored) / total, 1) if total else 0.0
    today = _day(now)

    # Daily history inside the range, with today's live numbers replacing today's stored point.
    past = [h for h in history if h["day"] != today]
    live_point = {"day": today, "total": total, "improved": improved, "remaining": remaining, "avg_score": avg_score}
    series = past + [live_point]
    baseline = past[0] if past else None

    def kpi(key: str, value: int) -> dict[str, Any]:
        return {"value": value, "delta_pct": _pct_change(value, baseline[key] if baseline else None),
                "series": [s[key] for s in series]}

    pct_improved = round(100 * improved / total) if total else 0
    optimized_change = _pct_change(improved, baseline["improved"] if baseline else None)
    if optimized_change is None:
        banner = {"tone": "info", "title": "Tracking your growth",
                  "message": "We are collecting daily snapshots. Your growth comparison appears after the first day of history.",
                  "change_pct": None}
    elif optimized_change > 0:
        banner = {"tone": "success", "title": "Your Store is Growing!",
                  "message": "The Product Growth Agent has helped you improve your catalog and boost readiness.",
                  "change_pct": optimized_change}
    else:
        banner = {"tone": "attention", "title": "Time to optimize",
                  "message": f"{remaining} products still need work. Run the agent to raise your readiness score.",
                  "change_pct": optimized_change}

    plan_name = billing["plan_name"]
    limit = plan_limit(plan_name)
    used = round(used_credits, 2)

    # Trend: platform average = mean score of other shops that use this app, per day.
    labels = [s["day"] for s in series]
    bench_vals = [round(benchmark[d], 1) if d in benchmark else None for d in labels]
    has_bench = any(v is not None for v in bench_vals)

    base_scores = (baseline or {}).get("scores", {})
    top = sorted(scored, key=lambda p: p["score"], reverse=True)[:4]
    top_products = [{
        "id": p["id"], "title": p["title"], "image": p["image_url"], "score": p["score"],
        "delta": (p["score"] - base_scores[p["id"]]) if p["id"] in base_scores else None,
    } for p in top]

    return {
        "shop": shop,
        "shop_name": billing["shop_name"],
        "generated_at": now.isoformat(),
        "range_days": range_days,
        "banner": banner,
        "kpis": {
            "total": kpi("total", total),
            "improved": kpi("improved", improved),
            "remaining": kpi("remaining", remaining),
            "plan": {"name": plan_name, "status": billing["status"], "renews_at": billing["renews_at"]},
        },
        "progress": {"pct": pct_improved, "improved": improved, "remaining": remaining},
        "usage": {"used": used, "limit": limit, "left": max(round(limit - used, 2), 0),
                  "pct": min(round(100 * used / limit), 100) if limit else 0, "plan_name": plan_name, "unit": "credits"},
        "trend": {"labels": labels, "store": [s["avg_score"] for s in series],
                  "benchmark": bench_vals if has_bench else None, "threshold": config.IMPROVED_THRESHOLD},
        "areas": improvement_areas(scored),
        "activity": activity[:6] if activity else derive_activity(products),
        "activity_source": "agent" if activity else "shopify",
        "top_products": top_products,
        "_scores": {p["id"]: p["score"] for p in scored},
    }


class DashboardService:
    def __init__(self, store: Store, products_fetcher: Callable[[str], Awaitable[list[dict]]],
                 billing_fetcher: Callable[[str], Awaitable[dict]]):
        self.store = store
        self._products_fetcher = products_fetcher
        self._billing_fetcher = billing_fetcher
        self._product_cache: dict[str, tuple[float, list[dict]]] = {}
        self._billing_cache: dict[str, tuple[float, dict]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._last_write: dict[str, float] = {}

    def invalidate(self, shop: str) -> None:
        """Call from Shopify webhooks (products/update etc.) or approvals to refresh immediately."""
        self._product_cache.pop(shop, None)
        self._last_write.pop(shop, None)

    async def _cached(self, cache: dict, shop: str, ttl: int, fetch):
        lock = self._locks.setdefault(shop, asyncio.Lock())
        async with lock:
            hit = cache.get(shop)
            if hit and time.monotonic() - hit[0] < ttl:
                return hit[1]
            value = await fetch(shop)
            cache[shop] = (time.monotonic(), value)
            return value

    async def snapshot(self, shop: str, range_days: int = 30) -> dict[str, Any]:
        products, billing = await asyncio.gather(
            self._cached(self._product_cache, shop, config.PRODUCT_CACHE_SECONDS, self._products_fetcher),
            self._cached(self._billing_cache, shop, 20, self._billing_fetcher),
        )
        now = datetime.now(timezone.utc)
        since_day = _day(now - timedelta(days=range_days))
        period_start = usage_period_start(billing["renews_at"], now)
        history, benchmark, used, activity = await asyncio.gather(
            asyncio.to_thread(self.store.history, shop, since_day),
            asyncio.to_thread(self.store.benchmark, shop, since_day),
            asyncio.to_thread(self.store.usage_credits, shop, period_start),
            asyncio.to_thread(self.store.recent_activity, shop, 6),
        )
        snap = build_snapshot(shop=shop, products=products, billing=billing, used_credits=used, history=history,
                              benchmark=benchmark, activity=activity, range_days=range_days, now=now)
        await self._maybe_write_day(shop, now, snap)
        snap.pop("_scores", None)
        return snap

    async def _maybe_write_day(self, shop: str, now: datetime, snap: dict[str, Any]) -> None:
        if time.monotonic() - self._last_write.get(shop, 0) < config.SNAPSHOT_WRITE_EVERY_SECONDS:
            return
        self._last_write[shop] = time.monotonic()
        k = snap["kpis"]
        doc = {"total": k["total"]["value"], "improved": k["improved"]["value"], "remaining": k["remaining"]["value"],
               "avg_score": snap["trend"]["store"][-1], "scores": snap["_scores"]}
        await asyncio.to_thread(self.store.upsert_day, shop, _day(now), doc)


def to_csv(snap: dict[str, Any]) -> str:
    rows = [["metric", "value"],
            ["shop", snap["shop"]], ["generated_at", snap["generated_at"]], ["range_days", snap["range_days"]],
            ["total_products", snap["kpis"]["total"]["value"]], ["improved", snap["kpis"]["improved"]["value"]],
            ["remaining", snap["kpis"]["remaining"]["value"]], ["plan", snap["kpis"]["plan"]["name"]],
            ["credits_used", snap["usage"]["used"]], ["credits_limit", snap["usage"]["limit"]]]
    rows += [[f"issue_{a['key']}_pct", a["pct"]] for a in snap["areas"]]
    rows += [["top_product", f"{p['title']} ({p['score']})"] for p in snap["top_products"]]
    rows += [["day", f"{d}: {v}"] for d, v in zip(snap["trend"]["labels"], snap["trend"]["store"])]
    return "\n".join(",".join('"' + str(c).replace('"', '""') + '"' for c in r) for r in rows)
