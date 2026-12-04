"""Official xAI Chat Completions API integration."""

import httpx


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
    response.raise_for_status()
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
