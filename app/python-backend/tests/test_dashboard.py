"""Run:  python -m unittest tests.test_dashboard -v   (from app\\python-backend, no FastAPI needed)"""
import asyncio
import base64
import hashlib
import hmac
import json
import time
import unittest
from datetime import datetime, timedelta, timezone

from app.dashboard import auth, config
from app.dashboard.scoring import improvement_areas, score_all, score_product
from app.dashboard.service import DashboardService, plan_limit, to_csv
from app.dashboard.store import MemoryStore

GOOD = {"id": "gid://shopify/Product/1", "title": "Hibiscus Plant Live Potted", "description": "x" * 200,
        "tags": ["a", "b", "c"], "seo_title": "Buy Hibiscus Plant Live Potted Online", "seo_description": "y" * 100,
        "media_count": 4, "image_url": "https://img/1.png", "updated_at": "2026-12-06T10:00:00Z"}
BAD = {"id": "gid://shopify/Product/2", "title": "TEST", "description": "", "tags": [], "seo_title": "",
       "seo_description": "", "media_count": 0, "image_url": None, "updated_at": "2026-12-05T10:00:00Z"}
BILLING = {"shop_name": "GreenRoot", "plan_name": "Pro Plan", "status": "ACTIVE", "renews_at": "2026-12-28T00:00:00Z"}


class Scoring(unittest.TestCase):
    def test_good_and_bad(self):
        self.assertEqual(score_product(GOOD)["score"], 100)
        bad = score_product(BAD)
        self.assertEqual(bad["score"], 8)  # only the short title earns partial credit
        self.assertTrue(all(bad["issues"].values()))

    def test_areas(self):
        areas = {a["key"]: a for a in improvement_areas(score_all([GOOD, BAD]))}
        self.assertEqual(areas["missing_images"]["pct"], 50)
        self.assertEqual(areas["missing_tags"]["count"], 1)


class Service(unittest.TestCase):
    def make(self, products):
        store = MemoryStore()

        async def p(_): return products

        async def b(_): return BILLING

        return store, DashboardService(store, p, b)

    def test_live_snapshot_and_history(self):
        store, svc = self.make([GOOD, BAD, {**GOOD, "id": "3"}])
        yesterday = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%Y-%m-%d")
        store.upsert_day("s.myshopify.com", yesterday, {"total": 3, "improved": 1, "remaining": 2, "avg_score": 50.0,
                                                        "scores": {GOOD["id"]: 90}})
        store.upsert_day("other.myshopify.com", yesterday, {"avg_score": 60.0})
        store.usage.append(("s.myshopify.com", datetime.now(timezone.utc), 12.5))
        store.add_activity("s.myshopify.com", "8 images generated and approved", "Agent", 8)
        snap = asyncio.run(svc.snapshot("s.myshopify.com", 30))
        self.assertEqual(snap["kpis"]["total"]["value"], 3)
        self.assertEqual(snap["kpis"]["improved"]["value"], 2)
        self.assertEqual(snap["kpis"]["improved"]["delta_pct"], 100.0)
        self.assertEqual(snap["banner"]["tone"], "success")
        self.assertEqual(snap["usage"]["limit"], 30000)
        self.assertEqual(snap["usage"]["used"], 12.5)
        self.assertEqual(snap["trend"]["benchmark"][0], 60.0)
        self.assertEqual(snap["activity"][0]["kind"], "Agent")
        self.assertEqual(snap["top_products"][0]["delta"], 10)
        self.assertNotIn("_scores", snap)
        self.assertIn("total_products", to_csv(snap))

    def test_changes_are_picked_up(self):
        products = [GOOD]
        store, svc = self.make(products)
        config.PRODUCT_CACHE_SECONDS = 0
        a = asyncio.run(svc.snapshot("s.myshopify.com"))
        products.append(BAD)
        b = asyncio.run(svc.snapshot("s.myshopify.com"))
        self.assertEqual((a["kpis"]["total"]["value"], b["kpis"]["total"]["value"]), (1, 2))

    def test_no_history_is_honest(self):
        _, svc = self.make([GOOD])
        snap = asyncio.run(svc.snapshot("s.myshopify.com"))
        self.assertIsNone(snap["kpis"]["total"]["delta_pct"])
        self.assertEqual(snap["banner"]["tone"], "info")
        self.assertIsNone(snap["trend"]["benchmark"])

    def test_plan_limits(self):
        self.assertEqual([plan_limit(n) for n in ("Free", "Starter", "Growth Plan", "Pro Plan")], [200, 10000, 18000, 30000])


class Auth(unittest.TestCase):
    def token(self, **over):
        b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
        payload = {"aud": "key", "dest": "https://greenroot-vaezy4pd.myshopify.com", "exp": time.time() + 60, "nbf": time.time() - 5, **over}
        head, body = b({"alg": "HS256", "typ": "JWT"}), b(payload)
        sig = base64.urlsafe_b64encode(hmac.new(b"secret", f"{head}.{body}".encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
        return f"{head}.{body}.{sig}"

    def setUp(self):
        config.SHOPIFY_API_KEY, config.SHOPIFY_API_SECRET = "key", "secret"

    def test_valid_and_invalid(self):
        self.assertEqual(auth.verify_session_token(self.token()), "greenroot-vaezy4pd.myshopify.com")
        with self.assertRaises(auth.AuthError):
            auth.verify_session_token(self.token(exp=time.time() - 100))
        with self.assertRaises(auth.AuthError):
            auth.verify_session_token(self.token(aud="other"))
        with self.assertRaises(auth.AuthError):
            auth.verify_session_token(self.token()[:-3] + "abc")


if __name__ == "__main__":
    unittest.main()
