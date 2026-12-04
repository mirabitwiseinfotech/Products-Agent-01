"""Minimal Gemini REST client. Returns None on any problem so the caller can use rule-based fallbacks."""
import json
import re
from typing import Any, Dict, Optional

from . import config


def generate_json(prompt: str) -> Optional[Dict[str, Any]]:
    key = config.gemini_api_key()
    if not key:
        return None
    try:
        import httpx
    except ImportError:
        return None

    url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % config.gemini_model()
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4, "responseMimeType": "application/json"},
    }
    try:
        response = httpx.post(url, json=body, headers={"x-goog-api-key": key}, timeout=60.0)
        response.raise_for_status()
        parts = response.json()["candidates"][0]["content"]["parts"]
        text = "".join(part.get("text", "") for part in parts).strip()
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except Exception:
        return None
