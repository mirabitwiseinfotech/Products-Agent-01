"""
AI Credentials and Usage Management Service.

Responsibilities:
- Per-store and per-merchant token and request usage tracking.
- Separate local Ollama tracking from cloud API usage.
- Cost estimation based on provider pricing tiers.
- Provider health, connection status, and error history reporting.
- Secure merchant-owned credential storage and masked key presentation.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any

from app.agent.ai_providers.provider_manager import get_provider_manager
from app.core.config import settings
from app.db.mongodb import ai_credentials_collection, ai_usage_collection
from app.schemas.shopify_connection import normalize_shop_domain

logger = logging.getLogger(__name__)

# Standard public API pricing estimates (USD per 1M tokens)
PROVIDER_COST_PER_1M = {
    "gemini": 0.20,
    "groq": 0.15,
    "grok": 2.00,
    "ollama": 0.00,  # Local Ollama is always free
}


def mask_key(key: str | None) -> str:
    """Mask API keys for safe UI display (e.g. AIza...4a2b)."""
    if not key or not isinstance(key, str):
        return ""
    stripped = key.strip()
    if len(stripped) <= 8:
        return "••••••••"
    return f"{stripped[:4]}...{stripped[-4:]}"


def estimate_tokens(text: str | None) -> int:
    """Rough estimation of tokens based on character count (~4 chars per token)."""
    if not text:
        return 0
    return max(1, len(str(text)) // 4)


def record_ai_usage(
    *,
    application_id: str | None = None,
    shop_domain: str | None = None,
    provider: str,
    model: str = "default",
    prompt: str | None = None,
    completion: str | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    latency_ms: int = 0,
    success: bool = True,
    error_category: str | None = None,
    credential_source: str = "platform",
    feature: str | None = None,
    request_id: str | None = None,  # token-capture
    tokens_estimated: bool = False,  # token-capture
) -> dict[str, Any]:
    """Record an AI provider interaction in MongoDB."""
    p_lower = str(provider).lower()
    is_local = p_lower == "ollama"

    p_tokens = prompt_tokens if prompt_tokens is not None else estimate_tokens(prompt)
    c_tokens = completion_tokens if completion_tokens is not None else estimate_tokens(completion)
    total_tokens = p_tokens + c_tokens

    cost_rate = PROVIDER_COST_PER_1M.get(p_lower, 0.20)
    estimated_cost = 0.0 if is_local else (total_tokens / 1_000_000.0) * cost_rate

    normalized_store = None
    if shop_domain:
        try:
            normalized_store = normalize_shop_domain(shop_domain)
        except Exception:
            normalized_store = str(shop_domain).strip().lower()

    record = {
        "application_id": application_id or getattr(settings, "DEFAULT_APPLICATION_ID", "default"),
        "shop_domain": normalized_store or "unknown",
        "provider": p_lower,
        "model": model,
        "is_local": is_local,
        "credential_source": credential_source,
        "feature": feature,
        "plan_key": _current_plan_key(),
        "request_id": request_id,  # token-capture
        "tokens_estimated": tokens_estimated,  # token-capture
        "prompt_tokens": p_tokens,
        "completion_tokens": c_tokens,
        "total_tokens": total_tokens,
        "estimated_cost_usd": round(estimated_cost, 6),
        "latency_ms": latency_ms,
        "success": success,
        "error_category": error_category,
        "created_at": datetime.now(timezone.utc),
    }

    record.update(_credit_fields(record))  # credits-at-write
    record.update(_link_fields(record))
    if not normalized_store:
        logger.warning(
            "record_ai_usage called without shop_domain; defaulting to 'unknown' (feature=%s, agent=%s)",
            feature or "unknown",
            record.get("agent_name") or "unknown",
        )

    try:
        ai_usage_collection.insert_one(record)
    except Exception as exc:
        logger.warning(f"Could not record AI usage: {exc}")

    return record


def get_ai_usage_summary(
    application_id: str | None = None,
    shop_domain: str | None = None,
) -> dict[str, Any]:
    """Compute aggregate AI usage metrics broken down by provider, store, and cloud vs local."""
    query = {}
    if application_id:
        query["application_id"] = application_id
    if shop_domain:
        try:
            query["shop_domain"] = normalize_shop_domain(shop_domain)
        except Exception:
            query["shop_domain"] = str(shop_domain).strip().lower()

    total_requests = 0
    cloud_requests = 0
    local_requests = 0
    total_tokens = 0
    cloud_tokens = 0
    local_tokens = 0
    total_cost = 0.0

    by_provider: dict[str, dict[str, Any]] = {}
    by_store: dict[str, dict[str, Any]] = {}

    try:
        records = list(ai_usage_collection.find(query).sort("created_at", -1).limit(5000))
    except Exception as exc:
        logger.warning(f"Could not read AI usage records: {exc}")
        records = []

    for r in records:
        total_requests += 1
        t_tokens = r.get("total_tokens", 0)
        total_tokens += t_tokens
        cost = r.get("estimated_cost_usd", 0.0)
        total_cost += cost

        p = r.get("provider", "unknown")
        store = r.get("shop_domain", "unknown")
        is_local = r.get("is_local", False)

        if is_local:
            local_requests += 1
            local_tokens += t_tokens
        else:
            cloud_requests += 1
            cloud_tokens += t_tokens

        # By provider aggregation
        if p not in by_provider:
            by_provider[p] = {
                "requests": 0,
                "tokens": 0,
                "cost_usd": 0.0,
                "is_local": is_local,
            }
        by_provider[p]["requests"] += 1
        by_provider[p]["tokens"] += t_tokens
        by_provider[p]["cost_usd"] += cost

        # By store aggregation
        if store not in by_store:
            by_store[store] = {
                "requests": 0,
                "tokens": 0,
                "cost_usd": 0.0,
            }
        by_store[store]["requests"] += 1
        by_store[store]["tokens"] += t_tokens
        by_store[store]["cost_usd"] += cost

    # Round costs
    total_cost = round(total_cost, 4)
    for p_info in by_provider.values():
        p_info["cost_usd"] = round(p_info["cost_usd"], 4)
    for s_info in by_store.values():
        s_info["cost_usd"] = round(s_info["cost_usd"], 4)

    return {
        "total_requests": total_requests,
        "cloud_requests": cloud_requests,
        "local_requests": local_requests,
        "total_tokens": total_tokens,
        "cloud_tokens": cloud_tokens,
        "local_tokens": local_tokens,
        "estimated_cost_usd": total_cost,
        "by_provider": by_provider,
        "by_store": by_store,
    }


def get_provider_status(application_id: str | None = None) -> list[dict[str, Any]]:
    """Return health, configuration, and credentials status for all supported AI providers."""
    manager = get_provider_manager()
    health = manager.health
    config = manager.config

    # Read merchant-owned credentials if configured
    merchant_creds = {}
    if application_id:
        try:
            record = ai_credentials_collection.find_one({"application_id": application_id})
            if record:
                merchant_creds = record.get("credentials") or {}
        except Exception:
            merchant_creds = {}

    providers_info = []

    # 1. Gemini (Cloud)
    has_merchant_gemini = bool(merchant_creds.get("gemini_key"))
    has_platform_gemini = bool(config.gemini_keys)
    gemini_healthy = health.provider_available("gemini")
    providers_info.append({
        "id": "gemini",
        "name": "Google Gemini",
        "type": "cloud",
        "status": "healthy" if (has_merchant_gemini or has_platform_gemini) and gemini_healthy else ("cooldown" if not gemini_healthy else "unconfigured"),
        "is_configured": has_merchant_gemini or has_platform_gemini,
        "credential_source": "merchant" if has_merchant_gemini else ("platform" if has_platform_gemini else "none"),
        "masked_key": mask_key(merchant_creds.get("gemini_key")) if has_merchant_gemini else (mask_key(config.gemini_keys[0]) if has_platform_gemini else ""),
        "models": list(config.gemini_models) or ["gemini-2.5-flash"],
        "supports_grounded_research": True,
    })

    # 2. Groq (Cloud Fast Fallback)
    has_merchant_groq = bool(merchant_creds.get("groq_key"))
    has_platform_groq = bool(config.groq_keys)
    groq_healthy = health.provider_available("groq")
    providers_info.append({
        "id": "groq",
        "name": "Groq LPU",
        "type": "cloud",
        "status": "healthy" if (has_merchant_groq or has_platform_groq) and groq_healthy else ("cooldown" if not groq_healthy else "unconfigured"),
        "is_configured": has_merchant_groq or has_platform_groq,
        "credential_source": "merchant" if has_merchant_groq else ("platform" if has_platform_groq else "none"),
        "masked_key": mask_key(merchant_creds.get("groq_key")) if has_merchant_groq else (mask_key(config.groq_keys[0]) if has_platform_groq else ""),
        "models": list(config.groq_models) or ["llama-3.3-70b-versatile"],
        "supports_grounded_research": False,
    })

    # 3. Ollama (Local LLM)
    ollama_healthy = health.provider_available("ollama")
    has_ollama_models = bool(config.ollama_models)
    providers_info.append({
        "id": "ollama",
        "name": "Ollama (Local)",
        "type": "local",
        "status": "healthy" if ollama_healthy and has_ollama_models else "standby",
        "is_configured": True,
        "credential_source": "local",
        "base_url": config.ollama_base_url,
        "models": list(config.ollama_models) or ["llama3.2:latest"],
        "cost": "Free (Local hardware)",
        "supports_grounded_research": False,
    })

    # 4. Grok / xAI (Cloud Fallback)
    has_merchant_grok = bool(merchant_creds.get("grok_key"))
    has_platform_grok = bool(config.grok_keys)
    grok_healthy = health.provider_available("grok")
    providers_info.append({
        "id": "grok",
        "name": "Grok (xAI)",
        "type": "cloud",
        "status": "healthy" if (has_merchant_grok or has_platform_grok) and grok_healthy else ("cooldown" if not grok_healthy else "unconfigured"),
        "is_configured": has_merchant_grok or has_platform_grok,
        "credential_source": "merchant" if has_merchant_grok else ("platform" if has_platform_grok else "none"),
        "masked_key": mask_key(merchant_creds.get("grok_key")) if has_merchant_grok else (mask_key(config.grok_keys[0]) if has_platform_grok else ""),
        "models": list(config.grok_models) or ["grok-2-latest"],
        "supports_grounded_research": False,
    })

    return providers_info


def save_merchant_credentials(application_id: str, credentials: dict[str, Any]) -> dict[str, Any]:
    """Securely store merchant-owned API credentials isolated by application_id."""
    clean_creds = {}
    for key, val in credentials.items():
        if val and isinstance(val, str) and not val.startswith("••"):
            clean_creds[key] = val.strip()

    ai_credentials_collection.update_one(
        {"application_id": application_id},
        {
            "$set": {
                "application_id": application_id,
                "credentials": clean_creds,
                "updated_at": datetime.now(timezone.utc),
            }
        },
        upsert=True,
    )
    return {"message": "Credentials saved securely.", "success": True}


# --- token-usage-table (added) ---
def _period_start(days: int, tz_offset_minutes: int = 0) -> datetime:
    from datetime import timedelta

    now_utc = datetime.now(timezone.utc)
    if days == 1:
        offset = timedelta(minutes=int(tz_offset_minutes or 0))
        local_now = now_utc - offset
        local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        return local_midnight + offset
    return now_utc - timedelta(days=days)


def get_token_usage_table(
    shop_domain: str | None = None,
    days: int = 30,
    feature: str | None = None,
    include_own_key: bool = False,
    tz_offset_minutes: int = 0,
) -> dict[str, Any]:
    """Tokens per provider/model for the billing page, plus answers and average tokens per answer."""
    since = _period_start(days, tz_offset_minutes)
    match: dict[str, Any] = {"created_at": {"$gte": since}}
    if feature is not None:
        match["feature"] = feature
    if shop_domain:
        try:
            match["shop_domain"] = normalize_shop_domain(shop_domain)
        except Exception:
            match["shop_domain"] = str(shop_domain).strip().lower()

    if not include_own_key:
        match["credential_source"] = {"$ne": "merchant"}

    rows: list[dict[str, Any]] = []
    answers = 0
    app_key_answers = 0
    answer_tokens = 0
    try:
        for r in ai_usage_collection.aggregate([
            {"$match": match},
            {"$group": {
                "_id": {
                    "provider": "$provider",
                    "model": "$model",
                    "credential_source": "$credential_source",
                },
                "requests": {"$sum": 1},
                "failed": {"$sum": {"$cond": [{"$eq": ["$success", False]}, 1, 0]}},
                "prompt_tokens": {"$sum": "$prompt_tokens"},
                "completion_tokens": {"$sum": "$completion_tokens"},
                "total_tokens": {"$sum": "$total_tokens"},
                "estimated_cost_usd": {"$sum": "$estimated_cost_usd"},
                "last_used": {"$max": "$created_at"},
            }},
            {"$sort": {"total_tokens": -1}},
        ]):
            key = r["_id"]
            rows.append({
                "provider": key.get("provider"),
                "model": key.get("model"),
                "key_source": key.get("credential_source"),
                "requests": r["requests"],
                "failed": r["failed"],
                "prompt_tokens": r["prompt_tokens"],
                "completion_tokens": r["completion_tokens"],
                "total_tokens": r["total_tokens"],
                "estimated_cost_usd": round(r["estimated_cost_usd"], 4),
                "last_used": (r["last_used"].replace(tzinfo=timezone.utc) if r["last_used"].tzinfo is None else r["last_used"]).isoformat() if r.get("last_used") else None,
            })
        id_match = {**match, "success": True, "request_id": {"$nin": [None, ""]}}
        answers = len(ai_usage_collection.distinct("request_id", id_match))
        app_key_answers = len(
            ai_usage_collection.distinct("request_id", {**id_match, "credential_source": {"$ne": "merchant"}})
        )
        tok = list(ai_usage_collection.aggregate([
            {"$match": {**match, "request_id": {"$nin": [None, ""]}}},
            {"$group": {"_id": None, "t": {"$sum": "$total_tokens"}}},
        ]))
        answer_tokens = tok[0]["t"] if tok else 0
    except Exception as exc:
        logger.warning(f"Could not build token usage table: {exc}")

    total_tokens = sum(x["total_tokens"] for x in rows)
    return {
        "days": days,
        "rows": rows,
        "by_feature": by_feature,
        "total_tokens": total_tokens,
        "total_requests": sum(x["requests"] for x in rows),
        "answers": answers,
        "app_key_answers": app_key_answers,
        "avg_tokens_per_answer": int(answer_tokens / answers) if answers else 0,
    }

# --- token-usage-table-fast (added) ---
def get_token_usage_table_fast(
    shop_domain: str | None = None,
    days: int = 30,
    feature: str | None = None,
    include_own_key: bool = False,
    tz_offset_minutes: int = 0,
) -> dict[str, Any]:
    """Same result as get_token_usage_table, using one database round trip."""
    since = _period_start(days, tz_offset_minutes)
    match: dict[str, Any] = {"created_at": {"$gte": since}}
    if feature is not None:
        match["feature"] = feature
    if shop_domain:
        try:
            match["shop_domain"] = normalize_shop_domain(shop_domain)
        except Exception:
            match["shop_domain"] = str(shop_domain).strip().lower()
    if not include_own_key:
        match["credential_source"] = {"$ne": "merchant"}

    has_id = {"request_id": {"$nin": [None, ""]}}
    rows: list[dict[str, Any]] = []
    by_feature: list[dict[str, Any]] = []
    answers = 0
    app_key_answers = 0
    answer_tokens = 0
    try:
        out = list(ai_usage_collection.aggregate([
            {"$match": match},
            {"$facet": {
                "rows": [
                    {"$group": {
                        "_id": {
                            "provider": "$provider",
                            "model": "$model",
                            "credential_source": "$credential_source",
                        },
                        "requests": {"$sum": 1},
                        "failed": {"$sum": {"$cond": [{"$eq": ["$success", False]}, 1, 0]}},
                        "prompt_tokens": {"$sum": "$prompt_tokens"},
                        "completion_tokens": {"$sum": "$completion_tokens"},
                        "total_tokens": {"$sum": "$total_tokens"},
                        "estimated_cost_usd": {"$sum": "$estimated_cost_usd"},
                        "last_used": {"$max": "$created_at"},
                    }},
                    {"$sort": {"total_tokens": -1}},
                ],
                "by_feature": [
                    {"$group": {
                        "_id": {"$ifNull": ["$feature", "general"]},
                        "requests": {"$sum": 1},
                        "tokens": {"$sum": "$total_tokens"},
                        "credits": {"$sum": {"$cond": [
                            {"$eq": ["$credential_source", "merchant"]},
                            0,
                            {"$ifNull": ["$credits_charged", 0]},
                        ]}},
                        "request_ids": {"$addToSet": {"$cond": [
                            {"$and": [
                                {"$eq": ["$success", True]},
                                {"$ne": ["$request_id", None]},
                                {"$ne": ["$request_id", ""]},
                            ]},
                            "$request_id",
                            "$$REMOVE",
                        ]}},
                    }},
                    {"$project": {
                        "_id": 0,
                        "feature": "$_id",
                        "requests": 1,
                        "answers": {"$size": "$request_ids"},
                        "tokens": 1,
                        "credits": {"$round": ["$credits", 2]},
                    }},
                    {"$sort": {"tokens": -1}},
                ],
                "answers": [
                    {"$match": {"success": True, **has_id}},
                    {"$group": {
                        "_id": {"feature": {"$ifNull": ["$feature", "general"]}, "request_id": "$request_id"},
                        "app": {"$max": {"$cond": [{"$eq": ["$credential_source", "merchant"]}, 0, 1]}},
                    }},
                    {"$group": {"_id": None, "n": {"$sum": 1}, "app": {"$sum": "$app"}}},
                ],
                "tokens": [
                    {"$match": has_id},
                    {"$group": {"_id": None, "t": {"$sum": "$total_tokens"}}},
                ],
            }},
        ]))
        facet = out[0] if out else {}
        by_feature = facet.get("by_feature") or []
        for r in facet.get("rows", []):
            key = r["_id"]
            last = r.get("last_used")
            if last is not None and last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            rows.append({
                "provider": key.get("provider"),
                "model": key.get("model"),
                "key_source": key.get("credential_source"),
                "requests": r["requests"],
                "failed": r["failed"],
                "prompt_tokens": r["prompt_tokens"],
                "completion_tokens": r["completion_tokens"],
                "total_tokens": r["total_tokens"],
                "estimated_cost_usd": round(r["estimated_cost_usd"], 4),
                "last_used": last.isoformat() if last else None,
            })
        a = facet.get("answers") or []
        if a:
            answers = a[0]["n"]
            app_key_answers = a[0]["app"]
        tk = facet.get("tokens") or []
        if tk:
            answer_tokens = tk[0]["t"]
    except Exception as exc:
        logger.warning(f"Could not build token usage table: {exc}")

    total_tokens = sum(x["total_tokens"] for x in rows)
    return {
        "days": days,
        "rows": rows,
        "by_feature": by_feature,
        "total_tokens": total_tokens,
        "total_requests": sum(x["requests"] for x in rows),
        "answers": answers,
        "app_key_answers": app_key_answers,
        "avg_tokens_per_answer": int(answer_tokens / answers) if answers else 0,
    }

# --- plan-key-capture (added) ---
def _current_plan_key():
    """Billing plan of the request being handled, or None when unknown."""
    try:
        from app.key_usage.plan_context import get_current_plan_key
        return get_current_plan_key()
    except Exception:
        return None


# --- credits-at-write (added) ---
CREDIT_USD = 0.001
# (input, output) USD per 1M tokens, used only for credits saved on new records.
NEW_RECORD_PRICES = {"gemini-3.5-flash-lite": (0.30, 2.50)}


def _credit_fields(record):
    """Credits for one call, fixed when it is recorded. Never raises."""
    try:
        cost = record["estimated_cost_usd"]
        if record["provider"] == "gemini":
            from app.key_usage.pricing import price_for
            price_in, price_out = NEW_RECORD_PRICES.get(record["model"]) or price_for(record["model"])
            cost = (record["prompt_tokens"] * price_in + record["completion_tokens"] * price_out) / 1_000_000.0
        free = not record["success"] or record["credential_source"] == "merchant"
        return {
            "billed_cost_usd": round(cost, 8),
            "credits_charged": 0.0 if free else round(cost / CREDIT_USD, 4),
        }
    except Exception as exc:
        logger.warning(f"Could not calculate credits: {exc}")
        return {}


# --- agent-link (added) ---
def _link_fields(record):
    """Which agent made the call, and which merchant request it belongs to."""
    try:
        from app.key_usage.context import current_agent_name, current_parent_request_id
        return {
            "agent_name": current_agent_name.get() or "unknown",
            "parent_request_id": current_parent_request_id.get() or record.get("request_id"),
        }
    except Exception as exc:
        logger.warning(f"Could not link AI usage: {exc}")
        return {}


# --- image-tracking (added) ---
FLUX_USD_PER_TILE = 0.0000528  # per 512x512 tile, Cloudflare list price
FLUX_USD_PER_STEP = 0.0001056
FLUX_STEPS = 4

_credit_fields_text_only = _credit_fields


def _credit_fields(record):
    if record["provider"] != "cloudflare":
        return _credit_fields_text_only(record)
    try:
        from app.key_usage.context import current_image_size

        width, height = current_image_size.get() or (1024, 1024)
        ok = record["success"]
        tiles = -(-width // 512) * -(-height // 512)
        cost = tiles * FLUX_USD_PER_TILE + FLUX_STEPS * FLUX_USD_PER_STEP if ok else 0.0
        return {
            "usage_type": "image",
            "image_count": 1 if ok else 0,
            "estimated_cost_usd": round(cost, 8),
            "billed_cost_usd": round(cost, 8),
            "credits_charged": round(cost / CREDIT_USD, 4),
        }
    except Exception as exc:
        logger.warning(f"Could not calculate image credits: {exc}")
        return {}
