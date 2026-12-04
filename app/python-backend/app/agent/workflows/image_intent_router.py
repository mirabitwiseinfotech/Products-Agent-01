"""Image intent router (add-only).

Separates what was being mixed:
  generate     -> create the REAL image (FLUX -> GridFS -> pending merchant approval)
  prompt_only  -> return prompt text only, no image
  pasted_prompt-> merchant pasted a finished photography prompt
  analyze      -> read-only report of products that need images
Pure functions, no side effects.
"""
from __future__ import annotations

import re
from difflib import get_close_matches

from app.agent.workflows.image_request_intent import looks_like_pasted_image_prompt

_IMG = re.compile(r"\b(?:imag\w*|imgs?|pics?|pictures?|photos?|photographs?|renders?)\b")
_PROMPT = re.compile(r"\b(?:prompts?|midjourney|dall\s*e|imagen|externally)\b")
_OTHER_FIELD = re.compile(r"\b(?:alt|seo|descriptions?|tags?|titles?|catalog fields)\b")
_ANALYZE_START = re.compile(
    r"^(?:please\s+|can you\s+|could you\s+)?"
    r"(?:find|show|list|which|what|how many|audit|inspect|check|report|count)\b"
)
_STRONG = re.compile(r"\b(?:improv\w*|fix\w*|generat\w*|creat\w*|mak\w*|replac\w*|redo|regenerat\w*)\b")
_ACTION = re.compile(
    r"\b(?:improv\w*|fix\w*|add\w*|generat\w*|creat\w*|mak\w*|produc\w*|render\w*|"
    r"regenerat\w*|replac\w*|upgrad\w*|enhanc\w*|redo|need|want)\b"
)

_FILLER = set("""
please pls kindly can you could would will i we want need needs needed to a an the and or of for in on at
with without my our your me us now just also then so it this that these those is are be have has having
do does did lets let s improve improved improving improvement fix fixed add added generate generated
generating create created make made produce render regenerate replace upgrade enhance redo missing missed
weak bad poor low quality better best good new actual actually real proper professional ecommerce
image images img imgs photo photos picture pictures pic pics photograph photographs product products
item items store shop shopify catalog inventory all every each only affected incomplete listing listings
""".split())
_TYPO_TARGETS = ["actual", "actually", "missing", "images", "improve", "generate", "weak", "photos"]


def _leftover_tokens(message: str | None) -> list[str]:
    tokens = re.sub(r"[^a-z0-9\s]", " ", (message or "").lower()).split()
    left = []
    for t in tokens:
        if t in _FILLER or t.isdigit():
            continue
        if len(t) >= 6 and get_close_matches(t, _TYPO_TARGETS, n=1, cutoff=0.8):
            continue  # typo of a filler word, e.g. "acutal", "mising"
        left.append(t)
    return left


def classify_image_intent(message: str | None) -> str | None:
    """Return generate | prompt_only | pasted_prompt | analyze | None (None = not an image request / ambiguous)."""
    raw = (message or "").strip()
    if not raw:
        return None
    if looks_like_pasted_image_prompt(raw):
        return "pasted_prompt"
    text = " ".join(re.sub(r"[^\w\s]", " ", raw.lower()).split())
    if not _IMG.search(text):
        return None
    if _PROMPT.search(text):
        return "prompt_only"
    if _OTHER_FIELD.search(text):
        return None
    if _ANALYZE_START.match(text) and not _STRONG.search(text):
        return "analyze"
    if _ACTION.search(text):
        return "generate"
    return None


def is_bulk_image_scope(message: str | None) -> bool:
    """True when no product name is left after removing scope/filler words ("my store", "all", typos)."""
    return not _leftover_tokens(message)


def wants_real_image_for_product(message: str | None) -> bool:
    return classify_image_intent(message) == "generate" and not is_bulk_image_scope(message)


def wants_real_images_for_catalog(message: str | None) -> bool:
    return classify_image_intent(message) == "generate" and is_bulk_image_scope(message)