"""Typed errors and safe provider failure classification."""

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import re


_RECOVERABLE_CATEGORIES = frozenset({"quota", "temporarily_unavailable", "timeout", "cooldown"})

_REDACT_PATTERNS = (
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"([?&](?:key|api_key|apikey|token|access_token)=)[^&\s'\"]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\b(AIza[0-9A-Za-z_-]{10,}|gsk_[0-9A-Za-z_-]{10,}|xai-[0-9A-Za-z_-]{10,}|sk-[0-9A-Za-z_-]{10,})\b"), "[REDACTED]"),
)

_RETRY_IN_RE = re.compile(
    r"(?:retry\s+(?:in|after)|try\s+again\s+in)\s+(\d+(?:\.\d+)?)\s*(ms|milliseconds?|s|sec|secs|seconds)?\b",
    re.IGNORECASE,
)
_RETRY_DELAY_RE = re.compile(
    r"retry_?delay[\"':\s{]+(?:seconds[\"':\s]+)?(\d+(?:\.\d+)?)\s*s?\b",
    re.IGNORECASE,
)


def redact_provider_message(text: str, max_len: int = 200) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    for pattern, repl in _REDACT_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3] + "..."
    return cleaned


def _parse_retry_after_seconds(response, raw_text: str) -> float | None:
    headers = getattr(response, "headers", None)
    if headers is not None:
        raw_header = headers.get("retry-after") or headers.get("Retry-After")
        if raw_header is not None:
            val = str(raw_header).strip()
            try:
                sec = float(val)
                if sec >= 0:
                    return sec
            except ValueError:
                try:
                    dt = parsedate_to_datetime(val)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    delta = (dt - datetime.now(timezone.utc)).total_seconds()
                    if delta >= 0:
                        return delta
                except Exception:
                    pass

    for pattern in (_RETRY_IN_RE, _RETRY_DELAY_RE):
        match = pattern.search(raw_text)
        if match:
            try:
                sec = float(match.group(1))
                unit = (match.group(2) or "").lower() if match.lastindex and match.lastindex >= 2 else ""
                if unit.startswith("ms") or unit.startswith("millisecond"):
                    sec = sec / 1000.0
                if sec >= 0:
                    return sec
            except ValueError:
                pass
    return None


def _extract_error_text(error) -> str:
    base = str(error or "")
    response = getattr(error, "response", None)
    if response is None:
        return base
    body = ""
    try:
        body = getattr(response, "text", "") or ""
    except Exception:
        body = ""
    if not body:
        try:
            raw = getattr(response, "content", None)
            if isinstance(raw, (bytes, bytearray)):
                body = raw.decode("utf-8", errors="replace")
        except Exception:
            body = ""
    if body:
        return f"HTTP {getattr(response, 'status_code', '')} | body={body}".strip()
    return base


@dataclass(frozen=True)
class ClassifiedProviderError:
    category: str
    retryable: bool
    status_code: int | None = None
    message: str = ""
    retry_after_seconds: float | None = None
    is_daily_quota: bool = False
    is_connection_error: bool = False
    is_credential_quota: bool = False


class ProviderGenerationError(RuntimeError):
    def __init__(self, failures, *, retry_after_seconds=None, recoverable=None):
        self.failures = tuple(failures)
        self.quota_exhausted = bool(self.failures) and all(
            failure.get("category") == "quota"
            for failure in self.failures
        )
        if recoverable is None:
            self.recoverable = any(
                failure.get("category") in _RECOVERABLE_CATEGORIES
                for failure in self.failures
            )
        else:
            self.recoverable = bool(recoverable)

        if retry_after_seconds is None:
            delays = [
                float(f["retry_after_seconds"])
                for f in self.failures
                if f.get("retry_after_seconds") is not None
                and f.get("category") in _RECOVERABLE_CATEGORIES
            ]
            self.retry_after_seconds = min(delays) if delays else None
        else:
            self.retry_after_seconds = float(retry_after_seconds)

        summary = "; ".join(
            f"{failure['provider']}: {failure['category']}"
            for failure in self.failures
        )
        super().__init__(
            "AI generation failed for all configured providers"
            + (f" ({summary})." if summary else ".")
        )


def classify_provider_error(error):
    response = getattr(error, "response", None)
    status_code = (
        getattr(response, "status_code", None)
        or getattr(error, "code", None)
        or getattr(error, "status_code", None)
    )
    if status_code is not None:
        try:
            status_code = int(status_code)
        except (TypeError, ValueError):
            status_code = None

    raw_text = _extract_error_text(error)
    text = raw_text.lower()
    safe_msg = redact_provider_message(raw_text, max_len=500)
    retry_after = _parse_retry_after_seconds(response, raw_text)

    err_type = type(error).__name__.lower()
    is_timeout = (
        any(marker in text for marker in ("timeout", "timed out", "deadline exceeded"))
        or isinstance(error, TimeoutError)
        or "timeout" in err_type
    )
    if status_code in (408, 504) or is_timeout:
        return ClassifiedProviderError(
            "timeout",
            True,
            status_code=status_code,
            message=safe_msg,
            retry_after_seconds=retry_after,
            is_connection_error=False,
        )

    # Confirmed daily / per-day quota exhaustion should fail over immediately without sleeping/retrying the same model
    # Per-minute limits are NOT daily quota (they clear in seconds).
    _explicit_day = any(m in text for m in ("per day", "per_day", "perday", "requestsperday", "daily"))
    _per_minute = any(m in text for m in ("per minute", "per_minute", "perminute"))
    is_daily_quota = _explicit_day or (
        not _per_minute
        and any(m in text for m in ("free_tier_requests", "quota metric", "quota_metric", "quota failure"))
    )
    is_explicit_model_metric = any(
        marker in text
        for marker in (
            "generate_content_free_tier_requests",
            "per_model",
            "model_requests",
            "model_tokens",
            "rate limit reached for model",
            "for model `",
        )
    )
    is_strong_cred_marker = any(
        marker in text
        for marker in ("organization", "org_", "org ", "account", "api key", "api_key", "billing")
    )
    is_project_cred_marker = ("project quota" in text or "project_quota" in text) or (
        "project" in text and not is_explicit_model_metric
    )
    is_cred_quota = (is_strong_cred_marker and not is_explicit_model_metric) or is_project_cred_marker

    if is_daily_quota:
        return ClassifiedProviderError(
            "quota",
            False,
            status_code=status_code,
            message=safe_msg,
            retry_after_seconds=retry_after,
            is_daily_quota=True,
            is_credential_quota=is_cred_quota,
        )

    if status_code == 429 or any(
        marker in text
        for marker in ("quota exceeded", "rate limit", "too many requests", "resource_exhausted")
    ):
        if _per_minute and retry_after is None:
            retry_after = 30.0
        return ClassifiedProviderError(
            "quota",
            not _per_minute,
            status_code=status_code,
            message=safe_msg,
            retry_after_seconds=retry_after,
            is_credential_quota=is_cred_quota,
        )
    if status_code in (401, 403) or any(
        marker in text
        for marker in (
            "invalid api key",
            "incorrect api key",
            "api_key_invalid",
            "api key not valid",
            "unauthorized",
            "authentication",
        )
    ):
        return ClassifiedProviderError(
            "invalid_key",
            False,
            status_code=status_code,
            message=safe_msg,
        )
    if (
        (status_code == 404 and any(marker in text for marker in ("model", "not found", "unsupported", "unavailable", "no longer available")))
        or (status_code == 400 and any(marker in text for marker in ("decommissioned", "unsupported_model", "model not found", "unknown model", "no longer available")))
    ) or any(
        marker in text
        for marker in (
            "model not found",
            "unknown model",
            "model was not found",
            "no longer available",
        )
    ):
        return ClassifiedProviderError(
            "model_not_found",
            False,
            status_code=status_code,
            message=safe_msg,
        )

    is_connection_err = (
        (isinstance(status_code, int) and status_code >= 500)
        or isinstance(error, ConnectionError)
        or "connecterror" in err_type
        or any(
            marker in text
            for marker in (
                "connection refused",
                "connection error",
                "unavailable",
                "temporarily unavailable",
                "high demand",
                "503",
                "504",
            )
        )
    )
    if status_code == 425 or is_connection_err:
        return ClassifiedProviderError(
            "temporarily_unavailable",
            True,
            status_code=status_code,
            message=safe_msg,
            retry_after_seconds=retry_after,
            is_connection_error=is_connection_err,
        )
    return ClassifiedProviderError(
        "request_failed",
        False,
        status_code=status_code,
        message=safe_msg,
    )
