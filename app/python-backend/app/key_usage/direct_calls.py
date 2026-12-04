"""Usage tracking for Gemini calls that do not go through ProviderManager."""

import logging
import time

from app.core.byo_gemini_key import current_gemini_key
from app.key_usage import context

logger = logging.getLogger(__name__)


def post_checked(post, url, **kwargs):
    response = post(url, **kwargs)
    response.raise_for_status()
    return response


def _tokens(result):
    try:
        meta = getattr(result, "usage_metadata", None)
        if meta is not None:
            return meta.prompt_token_count, meta.total_token_count
        usage = result.json()["usageMetadata"]
        return usage["promptTokenCount"], usage["totalTokenCount"]
    except Exception:
        return None, None


def _record(agent, model, prompt, started, result=None, error=None):
    """Never raises: tracking must not break the AI feature."""
    try:
        from app.services.ai_usage_service import record_ai_usage

        used_prompt, total = _tokens(result)
        known = used_prompt is not None and total is not None
        token = context.current_agent_name.set(agent)
        try:
            record_ai_usage(
                provider="gemini",
                model=model,
                prompt=prompt,
                prompt_tokens=used_prompt if known else None,
                completion_tokens=max(0, total - used_prompt) if known else None,
                tokens_estimated=not known,
                shop_domain=context.current_shop_domain.get(),
                feature=context.current_feature.get(),
                request_id=context.current_request_id.get(),
                credential_source="merchant" if current_gemini_key.get() else "platform",
                latency_ms=int((time.perf_counter() - started) * 1000),
                success=error is None,
                error_category=error,
            )
        finally:
            context.current_agent_name.reset(token)
    except Exception as exc:
        logger.warning("Could not record direct AI usage: %s", exc)


def tracked_gemini_call(_agent, _model, _prompt, _fn, *args, **kwargs):
    started = time.perf_counter()
    try:
        result = _fn(*args, **kwargs)
    except Exception as exc:
        _record(_agent, _model, _prompt, started, error=type(exc).__name__)
        raise
    _record(_agent, _model, _prompt, started, result=result)
    return result
