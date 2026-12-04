"""Decides whether an existing value is missing, weak or fine. Pure functions, no I/O."""
import re
from typing import Optional

from .text_utils import html_to_text

_PLACEHOLDER_RE = re.compile(
    r"lorem ipsum|coming soon|add (a )?description|your (product|collection) description|"
    r"^(test|testing|sample|demo|description|n/?a|todo|tbd)\b",
    re.I,
)
_FILE_ALT_RE = re.compile(r"(\.(jpe?g|png|gif|webp|avif)\b)|^(img|dsc|image|photo|screenshot)[ _\-]?\d+", re.I)
_GENERIC_ALT = {"image", "photo", "picture", "img", "product", "product image", "untitled"}
_GENERIC_TITLES = {"test", "new collection", "untitled", "collection", "sample", "demo"}


def _words(text):
    return len([w for w in text.split(" ") if w])


def assess(field: str, value, scope: str = "product", title: str = "", include_weak: bool = True) -> Optional[str]:
    """Return None when the value is fine, otherwise a short reason ("Missing", "Too short ...")."""
    if field == "tags":
        tags = [t for t in (value or []) if str(t).strip()]
        if not tags:
            return "Missing"
        if include_weak and len(tags) < 3:
            return "Weak: only %d tag(s), add more" % len(tags)
        return None

    text = html_to_text(value) if field == "descriptionHtml" else str(value or "").strip()
    if not text:
        return "Missing"
    if not include_weak:
        return None

    lowered = text.lower()
    if field == "descriptionHtml":
        minimum = 20 if scope == "collection" else 25
        if _PLACEHOLDER_RE.search(text):
            return "Weak: placeholder text"
        if lowered == (title or "").strip().lower():
            return "Weak: same as the title"
        if _words(text) < minimum:
            return "Weak: too short (%d words)" % _words(text)
    elif field == "seoTitle":
        if len(text) < 20:
            return "Weak: too short (%d chars)" % len(text)
        if len(text) > 60:
            return "Weak: too long (%d chars, cut off in Google)" % len(text)
    elif field == "seoDescription":
        if len(text) < 70:
            return "Weak: too short (%d chars)" % len(text)
        if len(text) > 160:
            return "Weak: too long (%d chars, cut off in Google)" % len(text)
        if _PLACEHOLDER_RE.search(text):
            return "Weak: placeholder text"
    elif field == "altText":
        if lowered in _GENERIC_ALT or _FILE_ALT_RE.search(text):
            return "Weak: generic or file-name alt text"
        if len(text) < 10:
            return "Weak: too short (%d chars)" % len(text)
    elif field == "title":
        if lowered in _GENERIC_TITLES or len(text) < 3:
            return "Weak: generic title"
    elif field == "handle":
        if lowered in {"untitled", "new-collection", "collection", "test"} or re.fullmatch(r"[\d-]+", lowered):
            return "Weak: generic handle"
    return None
