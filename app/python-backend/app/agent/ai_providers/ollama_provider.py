"""Local Ollama text generation and installed-model discovery."""

import httpx


def list_models(*, base_url, timeout_seconds=10):
    response = httpx.get(f"{base_url}/api/tags", timeout=timeout_seconds)
    response.raise_for_status()
    payload = response.json()
    models = payload.get("models", []) if isinstance(payload, dict) else []
    return tuple(
        dict.fromkeys(
            item.get("name") or item.get("model")
            for item in models
            if isinstance(item, dict) and (item.get("name") or item.get("model"))
        )
    )


def generate(prompt, *, base_url, model, timeout_seconds=30):
    response = httpx.post(
        f"{base_url}/api/generate",
        json={"model": model, "prompt": prompt, "stream": False},
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    result = response.json()
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError(str(result["error"]))
    text = result.get("response") if isinstance(result, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("Ollama returned an empty response.")
    try:  # token-capture
        from app.key_usage import token_capture

        token_capture.from_ollama(result)
    except Exception:
        pass
    return text.strip()
