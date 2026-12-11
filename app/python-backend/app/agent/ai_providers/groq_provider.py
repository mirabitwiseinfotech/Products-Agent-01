"""Groq Cloud API text generation and model discovery.

Groq is separate from xAI Grok. Uses Groq's OpenAI-compatible API.
"""

import httpx

API_BASE_URL = "https://api.groq.com/openai/v1"


def list_models(*, api_key, timeout_seconds=15):
    response = httpx.get(
        f"{API_BASE_URL}/models",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    payload = response.json()
    models = payload.get("data", []) if isinstance(payload, dict) else []
    discovered = []
    for item in models:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not model_id or item.get("active") is False:
            continue
        lowered = model_id.lower()
        # Exclude non-text, TTS, audio, guard, and unsuitable models.
        if any(
            part in lowered
            for part in ("orpheus", "allam", "playai", "tts", "whisper", "guard", "embedding", "image", "audio", "speech")
        ):
            continue
        discovered.append(model_id)
    return tuple(dict.fromkeys(discovered))


def generate(prompt, *, api_key, model, timeout_seconds=30):
    response = httpx.post(
        f"{API_BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
        },
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    result = response.json()
    try:
        text = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("Groq returned a malformed completion response.") from exc
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("Groq returned an empty response.")
    try:  # token-capture
        from app.key_usage import token_capture

        token_capture.from_openai(result)
    except Exception:
        pass
    return text.strip()
