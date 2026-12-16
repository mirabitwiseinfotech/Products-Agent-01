"""All dashboard settings in one place. Everything can be overridden with env vars."""
import os
from pathlib import Path

try:  # the app's own settings loader does not export .env to os.environ, so load it here
    from dotenv import load_dotenv
    _here = Path(__file__).resolve()
    load_dotenv(_here.parents[2] / ".env")  # app\python-backend\.env
    load_dotenv(_here.parents[4] / ".env")  # project root .env
except Exception:
    pass


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default)


# --- Shopify -----------------------------------------------------------------
SHOPIFY_API_VERSION = _env("SHOPIFY_API_VERSION", "2026-10")
SHOPIFY_API_KEY = _env("SHOPIFY_API_KEY")        # used as JWT "aud"
SHOPIFY_API_SECRET = _env("SHOPIFY_API_SECRET")  # used to verify App Bridge session tokens

# Where the Python backend finds each shop's Admin API access token.
SHOP_TOKEN_COLLECTION = _env("DASH_SHOP_TOKEN_COLLECTION", "shopify_sessions")
SHOP_TOKEN_SHOP_FIELD = _env("DASH_SHOP_TOKEN_SHOP_FIELD", "shop")
SHOP_TOKEN_FIELD = _env("DASH_SHOP_TOKEN_FIELD", "accessToken")

# Dev only: lets you test from a browser without an App Bridge token.
ALLOW_DEV_AUTH = _env("DASHBOARD_ALLOW_DEV", "0") == "1"
DEV_ADMIN_TOKEN = _env("SHOPIFY_ADMIN_TOKEN")  # fallback token for the dev store

# --- MongoDB -----------------------------------------------------------------
MONGODB_URI = _env("MONGODB_URI", "mongodb://localhost:27017")
MONGODB_DB = os.getenv("MONGODB_DATABASE") or os.getenv("MONGODB_DB") or "product_growth_agent"

USAGE_COLLECTION = _env("DASH_USAGE_COLLECTION", "ai_usage_records")  # existing collection
USAGE_SHOP_FIELD = _env("DASH_USAGE_SHOP_FIELD", "shop_domain")
USAGE_CREDITS_FIELD = _env("DASH_USAGE_CREDITS_FIELD", "credits_charged")
USAGE_TIME_FIELD = _env("DASH_USAGE_TIME_FIELD", "created_at")

SNAPSHOT_COLLECTION = "dashboard_snapshots"   # new: one document per shop per day
ACTIVITY_COLLECTION = "dashboard_activity"    # new: written by record_activity()

# --- Scoring / plans ---------------------------------------------------------
IMPROVED_THRESHOLD = int(_env("DASH_IMPROVED_THRESHOLD", "80"))  # readiness score counted as "improved"
PLAN_CREDITS = {"free": 200, "starter": 10_000, "growth": 18_000, "pro": 30_000}

# --- Live behaviour ----------------------------------------------------------
PRODUCT_CACHE_SECONDS = int(_env("DASH_PRODUCT_CACHE_SECONDS", "15"))
STREAM_INTERVAL_SECONDS = int(_env("DASH_STREAM_INTERVAL_SECONDS", "5"))
STREAM_MAX_SECONDS = 25 * 60  # client reconnects with a fresh session token
SNAPSHOT_WRITE_EVERY_SECONDS = 60
MAX_PRODUCT_PAGES = 40  # 40 x 250 = 10,000 products
