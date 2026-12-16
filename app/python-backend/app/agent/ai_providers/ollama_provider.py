"""Local Ollama text generation and installed-model discovery."""

import json
import re
import threading
import httpx

_EMBEDDING_MARKERS = ("embed", "bge", "minilm", "rerank")
_PARAM_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*b\b", re.IGNORECASE)
_MODEL_LOCK = threading.Lock()
_LAST_LOADED_MODEL: str | None = None


def is_excluded_ollama_model(name: str) -> bool:
    lowered = str(name or "").lower()
    return any(marker in lowered for marker in _EMBEDDING_MARKERS)


def _model_size_rank(name: str, size_bytes: int | None = None) -> tuple[float, float, str]:
    lowered = str(name or "").lower()
    match = _PARAM_SIZE_RE.search(lowered)
    if match:
        param_b = float(match.group(1))
    elif any(tag in lowered for tag in ("tiny", "mini", "nano")):
        param_b = 1.0
    elif "small" in lowered:
        param_b = 3.0
    else:
        param_b = 999.0
    bytes_val = float(size_bytes) if size_bytes else 1e15
    return (param_b, bytes_val, lowered)


def list_models(*, base_url, timeout_seconds=10):
    response = httpx.get(f"{base_url}/api/tags", timeout=timeout_seconds)
    response.raise_for_status()
    payload = response.json()
    models = payload.get("models", []) if isinstance(payload, dict) else []
    candidates = []
    for item in models:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("model")
        if not name or is_excluded_ollama_model(name):
            continue
        size_bytes = item.get("size")
        candidates.append((name, _model_size_rank(name, size_bytes)))
    candidates.sort(key=lambda pair: pair[1])
    return tuple(dict.fromkeys(name for name, _ in candidates))


def _prompt_expects_json(prompt: str) -> bool:
    lowered = str(prompt or "").lower()
    return any(
        marker in lowered
        for marker in ("json", "return only {", "output format:", "valid json", "json object")
    )


def validate_ollama_json_output(text: str, prompt: str) -> str:
    """Validate JSON output from Ollama against product schema and length rules when applicable."""
    if not _prompt_expects_json(prompt):
        return text
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        data = json.loads(cleaned)
    except Exception as exc:
        raise ValueError(f"Ollama returned invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Ollama JSON output must be an object.")

    seo_obj = data.get("seo") if isinstance(data.get("seo"), dict) else {}
    seo_title = data.get("seo_title") or seo_obj.get("title")
    if seo_title is not None:
        t_len = len(str(seo_title).strip())
        if t_len < 30 or t_len > 60:
            raise ValueError(f"Ollama seo_title length {t_len} outside 30-60 chars.")

    seo_desc = data.get("seo_description") or data.get("meta_description") or seo_obj.get("description")
    if seo_desc is not None:
        d_len = len(str(seo_desc).strip())
        if d_len < 120 or d_len > 155:
            raise ValueError(f"Ollama seo_description length {d_len} outside 120-155 chars.")

    for desc_key in ("description", "description_html", "descriptionHtml"):
        if desc_key in data and data[desc_key] is not None:
            plain = re.sub(r"<[^>]+>", " ", str(data[desc_key])).strip()
            if not plain:
                raise ValueError(f"Ollama {desc_key} must be non-empty.")

    if "tags" in data and data["tags"] is not None:
        tags = data["tags"]
        if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
            raise ValueError("Ollama tags must be a list of non-empty strings.")

    return cleaned


def _unload_other_model_if_needed(base_url: str, model: str, timeout_seconds: float) -> None:
    global _LAST_LOADED_MODEL
    with _MODEL_LOCK:
        prev = _LAST_LOADED_MODEL
        if prev and prev != model:
            try:
                httpx.post(
                    f"{base_url}/api/generate",
                    json={"model": prev, "prompt": "", "keep_alive": 0, "stream": False},
                    timeout=min(5.0, float(timeout_seconds)),
                )
            except Exception:
                pass
        _LAST_LOADED_MODEL = model


def generate(prompt, *, base_url, model, timeout_seconds=120):
    _unload_other_model_if_needed(base_url, model, timeout_seconds)
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "5m",
    }
    if _prompt_expects_json(prompt):
        payload["format"] = "json"
    response = httpx.post(
        f"{base_url}/api/generate",
        json=payload,
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    result = response.json()
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError(str(result["error"]))
    text = result.get("response") if isinstance(result, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise RuntimeError("Ollama returned an empty response.")
    validated = validate_ollama_json_output(text.strip(), prompt)
    try:  # token-capture
        from app.key_usage import token_capture

        token_capture.from_ollama(result)
    except Exception:
        pass
    return validated
