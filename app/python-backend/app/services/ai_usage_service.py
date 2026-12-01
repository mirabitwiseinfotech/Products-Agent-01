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
        "application_id": application_id or settings.DEFAULT_APPLICATION_ID,
        "shop_domain": normalized_store or getattr(settings, "SHOPIFY_STORE_DOMAIN", "global"),
        "provider": p_lower,
        "model": model,
        "is_local": is_local,
        "credential_source": credential_source,
        "prompt_tokens": p_tokens,
        "completion_tokens": c_tokens,
        "total_tokens": total_tokens,
        "estimated_cost_usd": round(estimated_cost, 6),
        "latency_ms": latency_ms,
        "success": success,
        "error_category": error_category,
        "created_at": datetime.now(timezone.utc),
    }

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
