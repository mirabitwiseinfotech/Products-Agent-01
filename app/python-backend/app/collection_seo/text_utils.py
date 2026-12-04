"""Small text helpers (no external dependencies)."""
import html
import re

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def html_to_text(value):
    if not value:
        return ""
    return _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", str(value)))).strip()


def escape_html(value):
    return html.escape(str(value or ""), quote=True)


def slugify(value):
    text = re.sub(r"[^a-z0-9]+", "-", html_to_text(value).lower()).strip("-")
    return text or "collection"


def clip(value, limit):
    """Trim to `limit` characters on a word boundary."""
    value = _WS_RE.sub(" ", value or "").strip()
    if len(value) <= limit:
        return value
    cut = value[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-|")
    return cut or value[:limit]


def same_text(a, b):
    return html_to_text(a).strip().lower() == html_to_text(b).strip().lower()
