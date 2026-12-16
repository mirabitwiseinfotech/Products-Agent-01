"""Official xAI Chat Completions API integration."""

import logging

import httpx

from app.agent.ai_providers.provider_errors import redact_provider_message

logger = logging.getLogger(__name__)

API_URL = "https://api.x.ai/v1/chat/completions"


def generate(prompt, *, api_key, model, timeout_seconds=30):
    response = httpx.post(
        API_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=timeout_seconds,
    )
    if not response.is_success:
        safe_body = redact_provider_message(response.text, max_len=1000)
        logger.warning(
            "xAI Grok API error HTTP %s (model=%s): %s",
            response.status_code,
            model,
            safe_body,
        )
        raise httpx.HTTPStatusError(
            f"xAI Grok HTTP {response.status_code}: {safe_body}",
            request=response.request,
            response=response,
        )
    result = response.json()
    try:
        text = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("xAI returned a malformed completion response.") from exc
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("xAI returned an empty response.")
    try:  # token-capture
        from app.key_usage import token_capture

        token_capture.from_openai(result)
    except Exception:
        pass
    return text.strip()
