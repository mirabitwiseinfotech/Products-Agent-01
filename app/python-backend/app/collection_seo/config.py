"""Settings for the collection SEO feature.
Reads the project's own settings object first (app.core.config.settings, which loads .env),
then falls back to plain environment variables."""
import os

AUDIT_COLLECTION_NAME = "audit_history"   # existing MongoDB collection - no new collection is created
RECORD_TYPE = "collection_optimization"


def _setting(*names):
    try:
        from app.core.config import settings
    except Exception:
        return ""
    for name in names:
        value = getattr(settings, name, "")
        if hasattr(value, "get_secret_value"):
            value = value.get_secret_value()
        if value:
            return str(value)
    return ""


def _env(*names, default=""):
    for name in names:
        value = os.getenv(name)
        if value:
            return value
    return default


def mongodb_uri():
    return (
        _setting("MONGODB_URI", "MONGO_URI", "MONGODB_URL", "MONGO_URL")
        or _env("MONGODB_URI", "MONGO_URI", "MONGODB_URL", "MONGO_URL", default="mongodb://localhost:27017")
    )


def mongodb_db_name():
    return (
        _setting("MONGODB_DB_NAME", "MONGO_DB_NAME", "MONGODB_DB", "MONGO_DB", "MONGODB_DATABASE")
        or _env("MONGODB_DB_NAME", "MONGO_DB_NAME", "MONGODB_DB", "MONGO_DB", default="product_growth_agent")
    )


def gemini_api_key():
    key = _setting("GEMINI_API_KEY") or _env("GEMINI_API_KEY", "GOOGLE_API_KEY")
    if not key:
        multi = _setting("GEMINI_API_KEYS") or _env("GEMINI_API_KEYS")
        key = multi.split(",")[0].strip() if multi else ""
    return key


def gemini_model():
    return _env("COLLECTION_SEO_GEMINI_MODEL") or _setting("GEMINI_MODEL") or _env("GEMINI_MODEL", default="gemini-2.5-flash")


def service_api_key():
    """Optional shared secret. If set, the Shopify app must send it in the X-Api-Key header."""
    return _env("COLLECTION_SEO_API_KEY")
