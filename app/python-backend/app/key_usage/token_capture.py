"""Holds provider token counts for the current call. Never raises. (token-capture)"""
from contextvars import ContextVar

_last = ContextVar("last_provider_usage", default=None)


def pop():
    value = _last.get()
    _last.set(None)
    return value


def _set(prompt_tokens, completion_tokens):
    try:
        p, c = int(prompt_tokens or 0), int(completion_tokens or 0)
        _last.set({"prompt_tokens": p, "completion_tokens": c})
    except Exception:
        pass


def from_openai(result):  # Groq and xAI
    try:
        usage = result.get("usage") or {}
        _set(usage.get("prompt_tokens"), usage.get("completion_tokens"))
    except Exception:
        pass


def from_ollama(result):
    try:
        _set(result.get("prompt_eval_count"), result.get("eval_count"))
    except Exception:
        pass
