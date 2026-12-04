"""Natural-language detection for image requests. Pure functions, no side effects."""

from __future__ import annotations

import re

_LEAD = (
    r"(?:please|pls|kindly|now|just|ok|okay|hey|hi|hello|can you|could you|would you|"
    r"will you|i want you to|i want to|i need you to|i need to|lets|let s)"
)
_VERB = r"(?:(?:re)?(?:gen\w*|e?nerat\w*|creat\w*|mak\w*|produc\w*|render\w*|draw\w*)|give me|get me|i want|i need|need|want)"
_IMG = r"(?:imag\w*|imgs?|pics?|pictures?|photos?|photographs?|renders?)"
_ACTUAL_PATTERN = re.compile(
    rf"^(?:{_LEAD}\s+)*{_VERB}\b(?:\s+\w+){{0,7}}?\s+{_IMG}\b"
)
_NOT_ACTUAL = re.compile(
    r"\b(?:prompts?|suggest\w*|ideas?|brief|concept|describe|description|tips?|advice|"
    r"recommend\w*|midjourney|dall-?e|imagen|external|improv\w*|audit|inspect|check|"
    r"analy\w*|review|score|missing|alt|seo|descriptions|without|audited)\b"
)
_PHOTO_CUES = (
    "photograph", "photography", "studio", "lighting", "background", "depth of field",
    "softbox", "tack-sharp", "focus", "composition", "hero listing", "e-commerce",
    "commercial", "watermark", "realistic", "framed",
)
_QUESTION_START = re.compile(
    r"^(?:please\s+|can you\s+|could you\s+)?"
    r"(?:improve|audit|inspect|check|compare|update|fix|rewrite|optimi[sz]e|list|show|what|why|how|who|when|where)\b"
)


def _normalize(message: str | None) -> str:
    text = re.sub(r"[^\w\s]", " ", (message or "").lower())
    return " ".join(text.split())


def is_actual_image_request(message: str | None) -> bool:
    """True for short, natural requests such as 'generate image for X'."""
    raw = (message or "").strip()
    if not raw or len(raw) > 400:
        return False
    text = _normalize(raw)
    if _NOT_ACTUAL.search(text):
        return False
    return bool(_ACTUAL_PATTERN.search(text))


def looks_like_pasted_image_prompt(message: str | None) -> bool:
    """True when the merchant pasted a finished photography prompt."""
    raw = " ".join((message or "").split())
    if len(raw) < 120:
        return False
    low = raw.lower()
    if _QUESTION_START.match(low):
        return False
    return sum(1 for cue in _PHOTO_CUES if cue in low) >= 4


def extract_pasted_prompt(message: str) -> str:
    """Remove a leading 'generate image from this prompt:' wrapper, keep the prompt itself."""
    text = " ".join((message or "").split())
    return re.sub(
        r"^(?:please\s+)?(?:generate|create|make)\s+(?:an?\s+)?(?:actual\s+)?"
        r"(?:image|photo)\s*(?:using|from|with|of)?\s*(?:this\s+)?(?:prompt)?\s*[:\-]?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()