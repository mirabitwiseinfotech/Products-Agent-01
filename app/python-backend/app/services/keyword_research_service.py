"""
Google Trends & Autocomplete Keyword Research Service.

Integrates three independent evidence providers:
- Provider A: Google Trends (public Trends explore/relatedsearches/multiline endpoints,
  plus optional official Google Trends API when enabled and authorized).
- Provider B: Google Autocomplete (suggestqueries.google.com).
- Provider C: Live Shopify product facts (title, description, productType, tags, collections).

Safeguards:
- Never fabricates trend interest, search volumes, CPC, or competition metrics.
- Never logs or exposes API access tokens.
- Uses country/language targeting, TTL caching (memory + MongoDB), timeouts,
  and honest research status reporting.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import re
from typing import Any
import unicodedata

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

_TRENDS_HOME_URL = "https://trends.google.com/trends/"
_TRENDS_EXPLORE_URL = "https://trends.google.com/trends/api/explore"
_TRENDS_RELATED_URL = "https://trends.google.com/trends/api/widgetdata/relatedsearches"
_TRENDS_MULTILINE_URL = "https://trends.google.com/trends/api/widgetdata/multiline"
_OFFICIAL_TRENDS_API_URL = "https://trends.googleapis.com/v1alpha/trends:getRelatedQueries"
_AUTOCOMPLETE_URL = "https://suggestqueries.google.com/complete/search"

_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_MEMORY_CACHE: dict[str, tuple[datetime, dict[str, Any]]] = {}
_TRENDS_COOLDOWN_UNTIL: datetime | None = None
_TRENDS_COOLDOWN_SECONDS = 300

_LANGUAGE_SCRIPTS: dict[str, frozenset[str]] = {
    # Latin-script languages
    **{
        code: frozenset({"LATIN"})
        for code in (
            "af", "ca", "cs", "da", "de", "en", "es", "et", "eu", "fi", "fr",
            "gl", "hr", "hu", "id", "it", "lt", "lv", "ms", "nb", "nl", "nn",
            "no", "pl", "pt", "ro", "sk", "sl", "sv", "sw", "tl", "tr", "vi",
        )
    },
    # Non-Latin-script languages
    **{code: frozenset({"CYRILLIC"}) for code in ("be", "bg", "kk", "ky", "mk", "mn", "ru", "sr", "tg", "uk")},
    **{code: frozenset({"ARABIC"}) for code in ("ar", "fa", "ps", "ur")},
    **{code: frozenset({"DEVANAGARI"}) for code in ("hi", "mr", "ne", "sa")},
    "as": frozenset({"BENGALI"}),
    "bn": frozenset({"BENGALI"}),
    "el": frozenset({"GREEK"}),
    "gu": frozenset({"GUJARATI"}),
    "he": frozenset({"HEBREW"}),
    "hy": frozenset({"ARMENIAN"}),
    "iw": frozenset({"HEBREW"}),
    "ja": frozenset({"HIRAGANA", "KATAKANA", "CJK"}),
    "ka": frozenset({"GEORGIAN"}),
    "kn": frozenset({"KANNADA"}),
    "ko": frozenset({"HANGUL"}),
    "ml": frozenset({"MALAYALAM"}),
    "pa": frozenset({"GURMUKHI"}),
    "ta": frozenset({"TAMIL"}),
    "te": frozenset({"TELUGU"}),
    "th": frozenset({"THAI"}),
    "zh": frozenset({"CJK"}),
}


def extract_latin_tokens(*texts: Any) -> set[str]:
    """Extract lowercased Latin-script alphanumeric tokens from product/brand metadata."""
    tokens: set[str] = set()
    for text in texts:
        if isinstance(text, (list, tuple, set)):
            for item in text:
                tokens.update(extract_latin_tokens(item))
        elif text:
            for tok in re.findall(r"[A-Za-z0-9]+", str(text).casefold()):
                if len(tok) >= 2:
                    tokens.add(tok)
    return tokens


def is_keyword_language_valid(
    keyword: str,
    *,
    language: str = "en",
    allowed_latin_tokens: set[str] | None = None,
) -> bool:
    """
    Validate that a keyword's Unicode scripts match the target language.

    - For Latin-script languages (e.g. 'en'), all alphabetic characters must be LATIN.
    - For non-Latin languages (e.g. 'ru', 'ja', 'ar'), characters must belong to the
      language's script or LATIN (for brand/product names). Purely Latin keywords in
      a non-Latin language are preserved when they match allowed_latin_tokens (or when
      no product token filter is supplied).
    """
    kw = str(keyword or "").strip()
    if not kw:
        return False

    lang = str(language or "en").strip().lower().replace("_", "-").split("-")[0]
    expected_scripts = _LANGUAGE_SCRIPTS.get(lang)
    if not expected_scripts:
        return True

    alpha_scripts: set[str] = set()
    for ch in kw:
        if ch.isalpha():
            uname = unicodedata.name(ch, "")
            script = uname.split(" ", 1)[0] if uname else ""
            if script:
                alpha_scripts.add(script)

    if not alpha_scripts:
        return bool(re.search(r"[0-9]", kw))

    if expected_scripts == frozenset({"LATIN"}):
        return alpha_scripts.issubset({"LATIN"})

    allowed_scripts = expected_scripts | {"LATIN"}
    if not alpha_scripts.issubset(allowed_scripts):
        return False

    if alpha_scripts & expected_scripts:
        return True

    # Purely Latin keyword in a non-Latin target language: preserve legitimate
    # brand/product tokens when known, or allow at raw provider level if None.
    if allowed_latin_tokens is None:
        return True
    kw_latin = extract_latin_tokens(kw)
    return bool(kw_latin) and kw_latin.issubset(allowed_latin_tokens)
_FAILURE_CACHE_TTL_SECONDS = 60

STATUS_TRENDS_COMPLETED = "Trends Research Completed"
STATUS_AUTOCOMPLETE_COMPLETED = "Autocomplete Research Completed"
STATUS_PARTIAL = "Partial Research"
STATUS_SHOPIFY_ONLY = "Shopify Facts Only"
STATUS_UNAVAILABLE = "Research Unavailable"


def _secret_value(val: Any) -> str:
    if val is None:
        return ""
    if hasattr(val, "get_secret_value"):
        return str(val.get_secret_value() or "").strip()
    return str(val).strip()


_TRANSACTIONAL_INTENT_WORDS = {
    "buy", "order", "purchase", "shop", "for sale", "where to buy", "online shopping",
}
_COMMERCIAL_INTENT_WORDS = {
    "price", "cost", "online", "sale", "delivery", "store", "nursery", "pack",
    "gift", "gifts", "best", "deals", "discount",
}
_LOCAL_INTENT_WORDS = {"india", "near", "mumbai", "delhi", "bangalore", "bengaluru", "chennai", "hyderabad", "pune", "kolkata"}
_SEASONAL_INTENT_WORDS = {"diwali", "new year", "holi", "christmas", "valentine", "monsoon", "summer", "winter", "festive", "festival"}
_INFORMATIONAL_QUESTION_PREFIXES = (
    "how ", "what ", "why ", "when ", "where ", "can ", "are ", "is ", "do ", "does ",
)
_INFORMATIONAL_WORDS = {"care", "grow", "growing", "benefits", "uses", "tips", "guide", "meaning", "sunlight", "watering"}


def classify_keyword_intents(keyword: str, *, country: str = "IN") -> list[str]:
    """Classify all applicable search intents for a keyword without fabricating metrics."""
    kw_l = (keyword or "").casefold().strip()
    tokens = set(re.findall(r"[a-z0-9]+", kw_l))
    intents: list[str] = []

    if (
        tokens & {"buy", "order", "purchase", "shop"}
        or any(phrase in kw_l for phrase in ("for sale", "where to buy", "online shopping"))
    ):
        intents.append("transactional")
    if tokens & _COMMERCIAL_INTENT_WORDS:
        intents.append("commercial")
    if tokens & _LOCAL_INTENT_WORDS or "near me" in kw_l:
        intents.append("local")
    if tokens & _SEASONAL_INTENT_WORDS or "new year" in kw_l:
        intents.append("seasonal")
    if (
        not intents
        or kw_l.startswith(_INFORMATIONAL_QUESTION_PREFIXES)
        or bool(tokens & _INFORMATIONAL_WORDS)
    ):
        intents.append("informational")
    return intents


def classify_keyword_intent(keyword: str, *, country: str = "IN") -> str:
    """Return the primary search intent for a keyword."""
    return classify_keyword_intents(keyword, country=country)[0]


def _strip_trends_prefix(raw_text: str) -> str:
    text = (raw_text or "").lstrip()
    if text.startswith(")]}'"):
        newline_idx = text.find("\n")
        if newline_idx != -1:
            return text[newline_idx + 1 :]
        return text[4:].lstrip(", ")
    return text


def _extract_collections(product: dict[str, Any]) -> list[str]:
    collections_raw = product.get("collections")
    names: list[str] = []
    if isinstance(collections_raw, dict):
        nodes = collections_raw.get("nodes") or []
        if not nodes and isinstance(collections_raw.get("edges"), list):
            nodes = [e.get("node") for e in collections_raw["edges"] if isinstance(e, dict)]
        for node in nodes:
            if isinstance(node, dict) and node.get("title"):
                names.append(str(node["title"]).strip())
            elif isinstance(node, str) and node.strip():
                names.append(node.strip())
    elif isinstance(collections_raw, list):
        for item in collections_raw:
            if isinstance(item, dict) and item.get("title"):
                names.append(str(item["title"]).strip())
            elif isinstance(item, str) and item.strip():
                names.append(item.strip())
    return [n for n in dict.fromkeys(names) if n]


def build_product_keyword_seeds(
    product: dict[str, Any],
    *,
    store_domain: str | None = None,
) -> dict[str, Any]:
    """Provider C: Extract keyword seeds & storefront URL from live Shopify product facts."""
    title = str(product.get("title") or "").strip()
    product_type = str(product.get("productType") or "").strip()
    vendor = str(product.get("vendor") or "").strip()
    category = str(((product.get("category") or {}).get("fullName") or "")).strip()
    tags = [str(t).strip() for t in (product.get("tags") or []) if str(t).strip()]
    collections = _extract_collections(product)

    raw_seeds: list[str] = []
    if title:
        raw_seeds.append(title)
    if title and product_type and product_type.lower() not in title.lower():
        raw_seeds.append(f"{title} {product_type}")
    if product_type:
        raw_seeds.append(product_type)
    if category:
        leaf = category.split(">")[-1].strip()
        if leaf:
            raw_seeds.append(leaf)
    for col in collections[:3]:
        raw_seeds.append(col)
    for tag in tags[:4]:
        if len(tag) >= 2:
            raw_seeds.append(tag)
    if vendor and vendor.lower() not in {"unknown", "default", "vendor"} and title:
        if vendor.lower() not in title.lower():
            raw_seeds.append(f"{vendor} {title}")

    seen: set[str] = set()
    keywords: list[str] = []
    for s in raw_seeds:
        cleaned = re.sub(r"\s+", " ", s).strip()[:80]
        if cleaned and cleaned.casefold() not in seen:
            seen.add(cleaned.casefold())
            keywords.append(cleaned)
        if len(keywords) >= 10:
            break

    product_url = str(product.get("onlineStoreUrl") or "").strip()
    if not product_url:
        handle = str(product.get("handle") or "").strip()
        domain = str(store_domain or "").strip().lower()
        if handle and domain:
            if not domain.startswith("http"):
                domain = f"https://{domain}"
            product_url = f"{domain.rstrip('/')}/products/{handle}"

    return {
        "keywords": keywords,
        "collections": collections,
        "product_url": product_url or None,
    }


def _cache_key(
    *,
    product_id: str,
    seeds: list[str],
    country: str,
    language: str,
    store_domain: str | None,
) -> str:
    payload = "|".join([
        str(store_domain or ""),
        str(product_id or ""),
        ",".join(sorted(s.casefold() for s in seeds)),
        country.upper(),
        language.lower(),
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _get_cached_research(key: str, ttl_seconds: int) -> dict[str, Any] | None:
    now = datetime.now(timezone.utc)
    if key in _MEMORY_CACHE:
        expires_at, cached = _MEMORY_CACHE[key]
        if expires_at is None or expires_at > now:
            return {**cached, "cache_hit": True}
        _MEMORY_CACHE.pop(key, None)

    try:
        from app.db.mongodb import database
        coll = database["keyword_research_cache"]
        doc = coll.find_one({"cache_key": key})
        if doc and isinstance(doc.get("payload"), dict):
            expires_at = doc.get("expires_at")
            if isinstance(expires_at, datetime):
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                if expires_at > now:
                    payload = {**doc["payload"], "cache_hit": True}
                    _MEMORY_CACHE[key] = (expires_at, doc["payload"])
                    return payload
    except Exception:
        pass
    return None


def _save_cached_research(key: str, payload: dict[str, Any], ttl_seconds: int) -> None:
    if ttl_seconds <= 0:
        return
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=ttl_seconds)
    _MEMORY_CACHE[key] = (expires_at, payload)
    try:
        from app.db.mongodb import database
        coll = database["keyword_research_cache"]
        coll.update_one(
            {"cache_key": key},
            {"$set": {"cache_key": key, "payload": payload, "expires_at": expires_at, "updated_at": now}},
            upsert=True,
        )
    except Exception:
        pass


async def fetch_google_trends_keywords(
    seed_keywords: list[str],
    *,
    country: str = "IN",
    language: str = "en",
    cfg: Any = settings,
    http_client: httpx.AsyncClient | None = None,
    warm_up_session: bool | None = None,
    allowed_latin_tokens: set[str] | None = None,
) -> dict[str, Any]:
    """
    Provider A: Retrieve Google Trends interest & top/rising related queries.
    Uses official Google Trends API only when explicitly enabled and authorized;
    otherwise queries public Google Trends JSON endpoints. Never fabricates data.
    """
    global _TRENDS_COOLDOWN_UNTIL

    if not seed_keywords:
        return {
            "provider": "Google Trends",
            "source": "google_trends",
            "status": "no_seeds",
            "available": False,
            "partial": False,
            "keywords": [],
            "interest_summary": None,
            "reason": "No product seed keywords available for Google Trends.",
        }

    now = datetime.now(timezone.utc)
    if _TRENDS_COOLDOWN_UNTIL is not None and _TRENDS_COOLDOWN_UNTIL > now:
        return {
            "provider": "Google Trends",
            "source": "google_trends",
            "status": "rate_limited",
            "available": False,
            "partial": False,
            "keywords": [],
            "interest_summary": None,
            "reason": "Google Trends rate limit (HTTP 429) cooldown active.",
        }

    timeout_s = float(getattr(cfg, "KEYWORD_RESEARCH_TIMEOUT_SECONDS", 10.0) or 10.0)
    official_enabled = bool(getattr(cfg, "GOOGLE_TRENDS_API_ENABLED", False))
    official_token = _secret_value(getattr(cfg, "GOOGLE_TRENDS_API_ACCESS_TOKEN", ""))

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=timeout_s,
        follow_redirects=True,
        headers={
            "User-Agent": _BROWSER_USER_AGENT,
            "Accept-Language": f"{language.lower()}-{country.upper()},{language.lower()};q=0.9",
        },
    )
    do_warm_up = owns_client if warm_up_session is None else bool(warm_up_session)

    try:
        # Optional official Google Trends API path (alpha-restricted)
        if official_enabled and official_token:
            resp = await client.post(
                _OFFICIAL_TRENDS_API_URL,
                headers={"Authorization": f"Bearer {official_token}"},
                json={
                    "terms": seed_keywords[:5],
                    "geo": country.upper(),
                    "language": language.lower(),
                },
            )
            if resp.status_code in {401, 403}:
                return {
                    "provider": "Google Trends",
                    "source": "google_trends",
                    "status": "auth_error",
                    "available": False,
                    "partial": False,
                    "keywords": [],
                    "interest_summary": None,
                    "reason": "Official Google Trends API access is not authorized.",
                }
            if resp.status_code == 429:
                _TRENDS_COOLDOWN_UNTIL = datetime.now(timezone.utc) + timedelta(seconds=_TRENDS_COOLDOWN_SECONDS)
                return {
                    "provider": "Google Trends",
                    "source": "google_trends",
                    "status": "rate_limited",
                    "available": False,
                    "partial": False,
                    "keywords": [],
                    "interest_summary": None,
                    "reason": "Google Trends API rate limit reached.",
                }
            resp.raise_for_status()
            data = resp.json() or {}
            items = []
            for entry in data.get("relatedQueries") or []:
                kw = str(entry.get("query") or "").strip()
                if not kw or not is_keyword_language_valid(kw, language=language, allowed_latin_tokens=allowed_latin_tokens):
                    continue
                is_rising = bool(entry.get("isRising"))
                items.append({
                    "keyword": kw,
                    "source": "google_trends",
                    "provider": "Google Trends",
                    "trend_type": "rising" if is_rising else "top",
                    "is_rising": is_rising,
                    "trend_interest": entry.get("value"),
                    "rising_value": entry.get("formattedValue"),
                    "country": country.upper(),
                    "language": language.lower(),
                })
            return {
                "provider": "Google Trends",
                "source": "google_trends",
                "status": "ok" if items else "no_results",
                "available": bool(items),
                "partial": False,
                "keywords": items,
                "interest_summary": data.get("interestSummary"),
                "reason": None if items else "Google Trends returned no related queries.",
            }

        # Optional session/cookie warm-up for live requests
        if do_warm_up:
            try:
                warm_resp = await client.get(
                    _TRENDS_HOME_URL,
                    params={"geo": country.upper()},
                )
                if warm_resp.status_code == 429:
                    _TRENDS_COOLDOWN_UNTIL = datetime.now(timezone.utc) + timedelta(seconds=_TRENDS_COOLDOWN_SECONDS)
                    return {
                        "provider": "Google Trends",
                        "source": "google_trends",
                        "status": "rate_limited",
                        "available": False,
                        "partial": False,
                        "keywords": [],
                        "interest_summary": None,
                        "reason": "Google Trends rate limit (HTTP 429) reached.",
                    }
            except httpx.TimeoutException:
                pass

        # Public Google Trends JSON endpoint path
        primary_seed = seed_keywords[0]
        explore_req = {
            "comparisonItem": [
                {"keyword": primary_seed, "geo": country.upper(), "time": "today 12-m"}
            ],
            "category": 0,
            "property": "",
        }
        explore_resp = await client.get(
            _TRENDS_EXPLORE_URL,
            params={
                "hl": language.lower(),
                "tz": "-330",
                "req": json.dumps(explore_req),
            },
        )
        if explore_resp.status_code == 429:
            _TRENDS_COOLDOWN_UNTIL = datetime.now(timezone.utc) + timedelta(seconds=_TRENDS_COOLDOWN_SECONDS)
            return {
                "provider": "Google Trends",
                "source": "google_trends",
                "status": "rate_limited",
                "available": False,
                "partial": False,
                "keywords": [],
                "interest_summary": None,
                "reason": "Google Trends rate limit (HTTP 429) reached.",
            }
        if explore_resp.status_code >= 400:
            return {
                "provider": "Google Trends",
                "source": "google_trends",
                "status": "unavailable",
                "available": False,
                "partial": False,
                "keywords": [],
                "interest_summary": None,
                "reason": f"Google Trends returned HTTP {explore_resp.status_code}.",
            }

        explore_data = json.loads(_strip_trends_prefix(explore_resp.text))
        widgets = explore_data.get("widgets") or []
        related_widget = next((w for w in widgets if w.get("id") == "RELATED_QUERIES"), None)
        timeseries_widget = next((w for w in widgets if w.get("id") == "TIMESERIES"), None)

        keywords_out: list[dict[str, Any]] = []
        seen_kw: set[str] = set()
        interest_summary: dict[str, Any] | None = None
        partial = False

        # Fetch recent/seasonal interest over time when widget is present
        if timeseries_widget and timeseries_widget.get("token"):
            try:
                ts_resp = await client.get(
                    _TRENDS_MULTILINE_URL,
                    params={
                        "hl": language.lower(),
                        "tz": "-330",
                        "req": json.dumps(timeseries_widget.get("request") or {}),
                        "token": timeseries_widget["token"],
                    },
                )
                if ts_resp.status_code == 200:
                    ts_json = json.loads(_strip_trends_prefix(ts_resp.text))
                    timeline = ((ts_json.get("default") or {}).get("timelineData")) or []
                    values = [
                        int(pt["value"][0])
                        for pt in timeline
                        if isinstance(pt, dict) and isinstance(pt.get("value"), list) and pt["value"]
                    ]
                    if values:
                        recent_slice = values[-4:]
                        earlier_slice = values[:-4] or values
                        recent_avg = round(sum(recent_slice) / len(recent_slice), 1)
                        earlier_avg = round(sum(earlier_slice) / len(earlier_slice), 1)
                        peak_val = max(values)
                        interest_summary = {
                            "seed": primary_seed,
                            "country": country.upper(),
                            "recent_interest": recent_avg,
                            "earlier_interest": earlier_avg,
                            "peak_interest": peak_val,
                            "is_seasonal_uptrend": recent_avg > earlier_avg * 1.15 if earlier_avg > 0 else recent_avg > 0,
                        }
                        # Include the seed itself with real interest if interest > 0
                        if recent_avg > 0 or peak_val > 0:
                            seen_kw.add(primary_seed.casefold())
                            keywords_out.append({
                                "keyword": primary_seed,
                                "source": "google_trends",
                                "provider": "Google Trends",
                                "trend_type": "seed",
                                "is_rising": bool(interest_summary["is_seasonal_uptrend"]),
                                "trend_interest": int(round(recent_avg)),
                                "rising_value": None,
                                "country": country.upper(),
                                "language": language.lower(),
                            })
            except Exception:
                partial = True

        # Fetch top and rising related queries
        if related_widget and related_widget.get("token"):
            rel_resp = await client.get(
                _TRENDS_RELATED_URL,
                params={
                    "hl": language.lower(),
                    "tz": "-330",
                    "req": json.dumps(related_widget.get("request") or {}),
                    "token": related_widget["token"],
                },
            )
            if rel_resp.status_code == 200:
                rel_json = json.loads(_strip_trends_prefix(rel_resp.text))
                ranked_lists = ((rel_json.get("default") or {}).get("rankedList")) or []
                for idx, ranked in enumerate(ranked_lists[:2]):
                    is_rising_list = idx == 1
                    for item in ranked.get("rankedKeyword") or []:
                        kw = str(item.get("query") or "").strip()
                        if (
                            not kw
                            or kw.casefold() in seen_kw
                            or not is_keyword_language_valid(kw, language=language, allowed_latin_tokens=allowed_latin_tokens)
                        ):
                            continue
                        seen_kw.add(kw.casefold())
                        raw_val = item.get("value")
                        formatted_val = item.get("formattedValue")
                        keywords_out.append({
                            "keyword": kw,
                            "source": "google_trends",
                            "provider": "Google Trends",
                            "trend_type": "rising" if is_rising_list else "top",
                            "is_rising": is_rising_list,
                            "trend_interest": int(raw_val) if (not is_rising_list and isinstance(raw_val, (int, float))) else None,
                            "rising_value": str(formatted_val) if is_rising_list and formatted_val else (raw_val if is_rising_list else None),
                            "country": country.upper(),
                            "language": language.lower(),
                        })
            elif rel_resp.status_code == 429:
                partial = True

        if not keywords_out:
            return {
                "provider": "Google Trends",
                "source": "google_trends",
                "status": "no_results",
                "available": False,
                "partial": partial,
                "keywords": [],
                "interest_summary": interest_summary,
                "reason": "Google Trends returned no related search data for this product.",
            }

        return {
            "provider": "Google Trends",
            "source": "google_trends",
            "status": "ok",
            "available": True,
            "partial": partial,
            "keywords": keywords_out,
            "interest_summary": interest_summary,
            "reason": None,
        }

    except httpx.TimeoutException:
        return {
            "provider": "Google Trends",
            "source": "google_trends",
            "status": "timeout",
            "available": False,
            "partial": False,
            "keywords": [],
            "interest_summary": None,
            "reason": "Google Trends request timed out.",
        }
    except Exception as exc:
        logger.warning("Google Trends lookup failed: %s", type(exc).__name__)
        return {
            "provider": "Google Trends",
            "source": "google_trends",
            "status": "error",
            "available": False,
            "partial": False,
            "keywords": [],
            "interest_summary": None,
            "reason": f"Google Trends lookup unavailable ({type(exc).__name__}).",
        }
    finally:
        if owns_client:
            await client.aclose()


def _build_autocomplete_queries(seed_keywords: list[str]) -> tuple[list[str], list[str]]:
    """Build primary product queries and shorter/broader fallback queries for Autocomplete."""
    primary_seed = seed_keywords[0].strip()
    primary_queries = list(
        dict.fromkeys([
            primary_seed,
            f"buy {primary_seed}",
            f"{primary_seed} online",
        ])
    )

    fallback_raw: list[str] = []
    words = primary_seed.split()
    if len(words) >= 3:
        last_two = " ".join(words[-2:])
        short_tail = f"{words[0]} {words[-1]}" if words[0].casefold() != words[-1].casefold() else last_two
        first_three = " ".join(words[:3])
        for phrase in (last_two, short_tail):
            fallback_raw.extend([phrase, f"buy {phrase}", f"{phrase} online", f"{phrase} price"])
        fallback_raw.append(first_three)
    elif len(words) == 2:
        fallback_raw.append(f"{primary_seed} price")

    for extra_seed in seed_keywords[2:]:
        cleaned = extra_seed.strip()
        if cleaned and cleaned.casefold() != "uncategorized" and len(cleaned.split()) >= 2:
            fallback_raw.append(cleaned)
    for extra_seed in seed_keywords[2:]:
        cleaned = extra_seed.strip()
        if cleaned and cleaned.casefold() != "uncategorized" and cleaned not in fallback_raw:
            fallback_raw.append(cleaned)

    primary_set = {q.casefold() for q in primary_queries}
    fallback_queries: list[str] = []
    seen_fb: set[str] = set()
    for q in fallback_raw:
        qf = q.casefold()
        if q and qf not in primary_set and qf not in seen_fb:
            seen_fb.add(qf)
            fallback_queries.append(q)
        if len(fallback_queries) >= 10:
            break

    return primary_queries, fallback_queries


async def fetch_google_autocomplete_keywords(
    seed_keywords: list[str],
    *,
    country: str = "IN",
    language: str = "en",
    cfg: Any = settings,
    http_client: httpx.AsyncClient | None = None,
    allowed_latin_tokens: set[str] | None = None,
) -> dict[str, Any]:
    """
    Provider B: Retrieve Google Autocomplete search suggestions using product seeds
    and commercial/informational variations. Falls back to shorter product phrases,
    product type, and collections when long titles return no completions.
    """
    if not seed_keywords:
        return {
            "provider": "Google Autocomplete",
            "source": "google_autocomplete",
            "status": "no_seeds",
            "available": False,
            "keywords": [],
            "reason": "No product seed keywords available for Google Autocomplete.",
        }

    timeout_s = float(getattr(cfg, "KEYWORD_RESEARCH_TIMEOUT_SECONDS", 10.0) or 10.0)
    primary_queries, fallback_queries = _build_autocomplete_queries(seed_keywords)

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(
        timeout=timeout_s,
        headers={"User-Agent": _BROWSER_USER_AGENT},
    )

    try:
        suggestions: list[dict[str, Any]] = []
        seen: set[str] = set()
        had_timeout = False

        async def _query_batch(batch: list[str]) -> None:
            nonlocal had_timeout
            for q in batch:
                try:
                    resp = await client.get(
                        _AUTOCOMPLETE_URL,
                        params={
                            "client": "firefox",
                            "hl": language.lower(),
                            "gl": country.upper(),
                            "q": q,
                        },
                    )
                    if resp.status_code == 429:
                        continue
                    resp.raise_for_status()
                    payload = resp.json()
                    raw_list = payload[1] if isinstance(payload, list) and len(payload) > 1 and isinstance(payload[1], list) else []
                    for item in raw_list:
                        kw = str(item or "").strip()
                        if (
                            not kw
                            or kw.casefold() in seen
                            or not is_keyword_language_valid(kw, language=language, allowed_latin_tokens=allowed_latin_tokens)
                        ):
                            continue
                        seen.add(kw.casefold())
                        suggestions.append({
                            "keyword": kw,
                            "source": "google_autocomplete",
                            "provider": "Google Autocomplete",
                            "trend_type": "autocomplete",
                            "is_rising": False,
                            "trend_interest": None,
                            "rising_value": None,
                            "country": country.upper(),
                            "language": language.lower(),
                        })
                except httpx.TimeoutException:
                    had_timeout = True
                    continue

        await _query_batch(primary_queries)
        has_commercial = any(
            set(classify_keyword_intents(item["keyword"], country=country)) & {"commercial", "transactional"}
            for item in suggestions
        )
        if (not suggestions or not has_commercial) and fallback_queries:
            await _query_batch(fallback_queries)

        if not suggestions and had_timeout:
            return {
                "provider": "Google Autocomplete",
                "source": "google_autocomplete",
                "status": "timeout",
                "available": False,
                "keywords": [],
                "reason": "Google Autocomplete request timed out.",
            }

        return {
            "provider": "Google Autocomplete",
            "source": "google_autocomplete",
            "status": "ok" if suggestions else "no_results",
            "available": bool(suggestions),
            "keywords": suggestions,
            "reason": None if suggestions else "Google Autocomplete returned no suggestions.",
        }
    except httpx.TimeoutException:
        return {
            "provider": "Google Autocomplete",
            "source": "google_autocomplete",
            "status": "timeout",
            "available": False,
            "keywords": [],
            "reason": "Google Autocomplete request timed out.",
        }
    except Exception as exc:
        logger.warning("Google Autocomplete lookup failed: %s", type(exc).__name__)
        return {
            "provider": "Google Autocomplete",
            "source": "google_autocomplete",
            "status": "error",
            "available": False,
            "keywords": [],
            "reason": f"Google Autocomplete lookup failed ({type(exc).__name__}).",
        }
    finally:
        if owns_client:
            await client.aclose()


async def research_product_keywords(
    product: dict[str, Any],
    *,
    store_domain: str | None = None,
    country: str | None = None,
    language: str | None = None,
    force_refresh: bool = False,
    cfg: Any = settings,
    http_client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """
    Research live product keywords using Google Trends, Google Autocomplete, and
    Shopify product facts. Deduplicates results, caches with TTL, and reports
    honest research statuses without fabricating metrics.
    """
    retrieved_at = datetime.now(timezone.utc).isoformat()
    eff_country = str(country or getattr(cfg, "KEYWORD_COUNTRY", "IN") or "IN").strip().upper()
    eff_lang = str(language or getattr(cfg, "KEYWORD_LANGUAGE", "en") or "en").strip().lower()
    enabled = bool(getattr(cfg, "KEYWORD_RESEARCH_ENABLED", True))

    seeds_info = build_product_keyword_seeds(product, store_domain=store_domain)
    seed_keywords = seeds_info["keywords"]
    product_url = seeds_info["product_url"]
    product_id = str(product.get("id") or product.get("product_id") or "")

    base_meta = {
        "product_id": product_id,
        "product_title": product.get("title") or "",
        "country": eff_country,
        "language": eff_lang,
        "retrieved_at": retrieved_at,
        "seed_keywords": seed_keywords,
        "collections": seeds_info["collections"],
        "seed_url": product_url,
        "cache_hit": False,
        "is_cached": False,
        "research_freshness": "Live",
    }

    if not enabled:
        return {
            **base_meta,
            "status": STATUS_UNAVAILABLE,
            "research_status": STATUS_UNAVAILABLE,
            "available": False,
            "providers_used": ["Shopify Product Record"] if seed_keywords else [],
            "provider_statuses": {},
            "source": "Shopify Product Record",
            "keyword_ideas": [],
            "interest_summary": None,
            "reason": "Keyword research is disabled in configuration.",
        }

    if not seed_keywords:
        return {
            **base_meta,
            "status": STATUS_UNAVAILABLE,
            "research_status": STATUS_UNAVAILABLE,
            "available": False,
            "providers_used": [],
            "provider_statuses": {},
            "source": "none",
            "keyword_ideas": [],
            "interest_summary": None,
            "reason": "Product has no usable title, tags, type, or collections for keyword research.",
        }

    ttl_seconds = int(getattr(cfg, "KEYWORD_RESEARCH_CACHE_TTL_SECONDS", 21600) or 21600)
    allowed_latin_tokens = extract_latin_tokens(
        product.get("title"),
        product.get("vendor"),
        product.get("productType"),
        (product.get("category") or {}).get("fullName"),
        product.get("tags"),
        seeds_info["collections"],
    )
    key = _cache_key(
        product_id=product_id,
        seeds=seed_keywords,
        country=eff_country,
        language=eff_lang,
        store_domain=store_domain,
    )
    if not force_refresh:
        cached = _get_cached_research(key, ttl_seconds)
        if cached:
            cached["is_cached"] = True
            cached["cache_hit"] = True
            valid_cached_ideas = []
            for item in cached.get("keyword_ideas") or []:
                if not isinstance(item, dict) or not item.get("keyword"):
                    continue
                if not is_keyword_language_valid(
                    item["keyword"],
                    language=eff_lang,
                    allowed_latin_tokens=allowed_latin_tokens,
                ):
                    continue
                if not item.get("intents"):
                    item["intents"] = classify_keyword_intents(item["keyword"], country=eff_country)
                if not item.get("intent"):
                    item["intent"] = item["intents"][0]
                valid_cached_ideas.append(item)
            cached["keyword_ideas"] = valid_cached_ideas
            cached["available"] = bool(valid_cached_ideas)
            cached["research_freshness"] = "Cached" if cached.get("available") else "Fallback"
            return cached

    trends_res, auto_res = await asyncio.gather(
        fetch_google_trends_keywords(
            seed_keywords,
            country=eff_country,
            language=eff_lang,
            cfg=cfg,
            http_client=http_client,
            allowed_latin_tokens=allowed_latin_tokens,
        ),
        fetch_google_autocomplete_keywords(
            seed_keywords,
            country=eff_country,
            language=eff_lang,
            cfg=cfg,
            http_client=http_client,
            allowed_latin_tokens=allowed_latin_tokens,
        ),
    )

    # Merge & deduplicate case-insensitively (Trends takes priority; record corroborating providers)
    merged_map: dict[str, dict[str, Any]] = {}
    for item in (trends_res.get("keywords") or []) + (auto_res.get("keywords") or []):
        kw = str(item.get("keyword") or "").strip()
        if not kw or not is_keyword_language_valid(kw, language=eff_lang, allowed_latin_tokens=allowed_latin_tokens):
            continue
        norm = re.sub(r"\s+", " ", kw.casefold()).strip()
        if norm not in merged_map:
            intents = item.get("intents") or classify_keyword_intents(kw, country=eff_country)
            merged_map[norm] = {
                **item,
                "keyword": kw,
                "intents": intents,
                "intent": item.get("intent") or intents[0],
                "providers": [item["provider"]],
            }
        else:
            existing = merged_map[norm]
            if item["provider"] not in existing["providers"]:
                existing["providers"].append(item["provider"])

    merged_ideas = list(merged_map.values())
    providers_used: list[str] = []
    if trends_res.get("available"):
        providers_used.append("Google Trends")
    if auto_res.get("available"):
        providers_used.append("Google Autocomplete")
    providers_used.append("Shopify Product Record")

    trends_ok = bool(trends_res.get("available"))
    auto_ok = bool(auto_res.get("available"))
    trends_failed = trends_res.get("status") in {"timeout", "error", "rate_limited", "auth_error", "unavailable"}
    auto_failed = auto_res.get("status") in {"timeout", "error"}

    if trends_ok and not trends_res.get("partial") and not auto_failed:
        honest_status = STATUS_TRENDS_COMPLETED
    elif trends_ok and (trends_res.get("partial") or auto_failed):
        honest_status = STATUS_PARTIAL
    elif not trends_ok and auto_ok:
        honest_status = STATUS_AUTOCOMPLETE_COMPLETED
    elif trends_failed and auto_failed:
        honest_status = STATUS_UNAVAILABLE
    else:
        honest_status = STATUS_SHOPIFY_ONLY

    available = bool(merged_ideas)
    reason = None
    if not available:
        reasons = [r for r in (trends_res.get("reason"), auto_res.get("reason")) if r]
        reason = "; ".join(reasons) if reasons else "External keyword providers returned no results; using Shopify product facts."

    result = {
        **base_meta,
        "status": honest_status,
        "research_status": honest_status,
        "available": available,
        "is_cached": False,
        "research_freshness": "Live" if available else "Fallback",
        "providers_used": providers_used,
        "source": ", ".join(providers_used),
        "provider_statuses": {
            "google_trends": trends_res.get("status"),
            "google_autocomplete": auto_res.get("status"),
            "shopify_facts": "ok",
        },
        "keyword_ideas": merged_ideas,
        "interest_summary": trends_res.get("interest_summary"),
        "reason": reason,
    }
    if available:
        _save_cached_research(key, result, ttl_seconds)
    elif trends_res.get("status") == "rate_limited":
        _save_cached_research(key, result, min(ttl_seconds, _FAILURE_CACHE_TTL_SECONDS))
    return result
