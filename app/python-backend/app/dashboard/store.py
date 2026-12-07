"""Storage for dashboard history. MongoStore for production, MemoryStore for tests."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol

from . import config


class Store(Protocol):
    def history(self, shop: str, since_day: str) -> list[dict[str, Any]]: ...
    def upsert_day(self, shop: str, day: str, doc: dict[str, Any]) -> None: ...
    def benchmark(self, shop: str, since_day: str) -> dict[str, float]: ...
    def usage_credits(self, shop: str, since: datetime) -> float: ...
    def recent_activity(self, shop: str, limit: int) -> list[dict[str, Any]]: ...
    def add_activity(self, shop: str, label: str, kind: str, count: int = 1) -> None: ...
    def access_token(self, shop: str) -> str | None: ...


class MongoStore:
    def __init__(self, uri: str | None = None, db_name: str | None = None):
        from pymongo import MongoClient  # already used by the backend

        self.db = MongoClient(uri or config.MONGODB_URI)[db_name or config.MONGODB_DB]
        self.snaps = self.db[config.SNAPSHOT_COLLECTION]
        self.snaps.create_index([("shop", 1), ("day", 1)], unique=True)
        self.acts = self.db[config.ACTIVITY_COLLECTION]
        self.acts.create_index([("shop", 1), ("ts", -1)])

    def history(self, shop, since_day):
        return list(self.snaps.find({"shop": shop, "day": {"$gte": since_day}}, {"_id": 0}).sort("day", 1))

    def upsert_day(self, shop, day, doc):
        self.snaps.update_one({"shop": shop, "day": day}, {"$set": {**doc, "shop": shop, "day": day}}, upsert=True)

    def benchmark(self, shop, since_day):
        pipeline = [
            {"$match": {"shop": {"$ne": shop}, "day": {"$gte": since_day}}},
            {"$group": {"_id": "$day", "avg": {"$avg": "$avg_score"}}},
        ]
        return {r["_id"]: r["avg"] for r in self.snaps.aggregate(pipeline)}

    def usage_credits(self, shop, since):
        # Same source as the Billing page: the backend's own period-credits endpoint.
        import logging, math, os
        import httpx
        try:
            days = min(31, max(1, math.ceil((datetime.now(timezone.utc) - since).total_seconds() / 86400)))
            base = os.getenv("PYTHON_BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
            res = httpx.get(f"{base}/api/v1/ai-usage/period-credits",
                            params={"days": days, "since": since.isoformat()},
                            headers={"Accept": "application/json", "X-Shop-Domain": shop}, timeout=5)
            res.raise_for_status()
            return float(res.json()["credits_used"])
        except Exception:
            logging.getLogger("dashboard").exception("period-credits unavailable, using Mongo fallback")
            pipeline = [
                {"$match": {config.USAGE_SHOP_FIELD: shop, config.USAGE_TIME_FIELD: {"$gte": since}}},
                {"$group": {"_id": None, "total": {"$sum": f"${config.USAGE_CREDITS_FIELD}"}}},
            ]
            rows = list(self.db[config.USAGE_COLLECTION].aggregate(pipeline))
            return float(rows[0]["total"]) if rows else 0.0
    def recent_activity(self, shop, limit):
        rows = self.acts.find({"shop": shop}, {"_id": 0}).sort("ts", -1).limit(limit)
        return [{**r, "ts": r["ts"].astimezone(timezone.utc).isoformat()} for r in rows]

    def add_activity(self, shop, label, kind, count=1):
        self.acts.insert_one({"shop": shop, "label": label, "kind": kind, "count": count, "ts": datetime.now(timezone.utc)})

    def access_token(self, shop):
        # Find which application owns this shop, then reuse the backend's own decrypt function.
        import logging
        from app.repositories import shopify_connections as repo
        try:
            shop_domain = repo.normalize_shop_domain(shop)
            proj = {"_id": 0, "application_id": 1}
            doc = (
                repo.connection_collection.find_one({"shop_domain": shop_domain, "status": "active"}, proj)
                or repo.connection_collection.find_one({"shop_domain": shop_domain}, proj)
            )
            if not doc:
                logging.getLogger("dashboard").warning("No shop connection record for %s", shop_domain)
                return None
            return repo.get_decrypted_access_token(doc["application_id"], shop_domain)
        except Exception:
            logging.getLogger("dashboard").exception("Dashboard token lookup failed for %s", shop)
            return None

class MemoryStore:
    """Same interface, in RAM. Used by the tests."""

    def __init__(self):
        self.snaps: dict[tuple[str, str], dict] = {}
        self.acts: list[dict] = []
        self.usage: list[tuple[str, datetime, float]] = []
        self.tokens: dict[str, str] = {}

    def history(self, shop, since_day):
        rows = [v for (s, d), v in self.snaps.items() if s == shop and d >= since_day]
        return sorted(rows, key=lambda r: r["day"])

    def upsert_day(self, shop, day, doc):
        self.snaps[(shop, day)] = {**doc, "shop": shop, "day": day}

    def benchmark(self, shop, since_day):
        by_day: dict[str, list[float]] = {}
        for (s, d), v in self.snaps.items():
            if s != shop and d >= since_day:
                by_day.setdefault(d, []).append(v["avg_score"])
        return {d: sum(v) / len(v) for d, v in by_day.items()}

    def usage_credits(self, shop, since):
        return sum(c for s, t, c in self.usage if s == shop and t >= since)

    def recent_activity(self, shop, limit):
        return sorted([a for a in self.acts if a["shop"] == shop], key=lambda a: a["ts"], reverse=True)[:limit]

    def add_activity(self, shop, label, kind, count=1):
        self.acts.append({"shop": shop, "label": label, "kind": kind, "count": count, "ts": datetime.now(timezone.utc).isoformat()})

    def access_token(self, shop):
        return self.tokens.get(shop)


def record_activity(store: Store, shop: str, label: str, kind: str, count: int = 1) -> None:
    """Call this from your existing apply/approve flows, e.g.
    record_activity(store, shop, "12 product descriptions improved", "Auto", 12)
    kind: Auto | Agent | SEO | Bulk
    """
    store.add_activity(shop, label, kind, count)
