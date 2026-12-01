"""Typed errors and safe provider failure classification."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ClassifiedProviderError:
    category: str
    retryable: bool


class ProviderGenerationError(RuntimeError):
    def __init__(self, failures):
        self.failures = tuple(failures)
        self.quota_exhausted = bool(self.failures) and all(
            failure.get("category") == "quota"
            for failure in self.failures
        )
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
    text = str(error).lower()

    # Confirmed daily / per-day quota exhaustion should fail over immediately without sleeping/retrying the same model
    is_daily_quota = any(
        marker in text
        for marker in (
            "per day",
            "per_day",
            "daily",
            "free_tier_requests",
            "requestsperday",
            "quota metric",
            "quota_metric",
            "quota failure",
            "resource_exhausted",
        )
    )
    if is_daily_quota:
        return ClassifiedProviderError("quota", False)

    if status_code == 429 or any(
        marker in text
        for marker in ("quota exceeded", "rate limit", "too many requests")
    ):
        return ClassifiedProviderError("quota", True)
    if status_code in (401, 403) or any(
        marker in text
        for marker in (
            "invalid api key",
            "api_key_invalid",
            "api key not valid",
            "unauthorized",
            "authentication",
        )
    ):
        return ClassifiedProviderError("invalid_key", False)
    if status_code in (400, 404) and any(
        marker in text for marker in ("model", "decommissioned", "unsupported_model")
    ) or status_code == 404 or any(
        marker in text
        for marker in (
            "model not found",
            "unknown model",
            "not_found",
            "model was not found",
        )
    ):
        return ClassifiedProviderError("model_not_found", False)
    if (
        status_code in (408, 425)
        or (isinstance(status_code, int) and status_code >= 500)
        or any(
            marker in text
            for marker in (
                "timeout",
                "timed out",
                "connection refused",
                "connection error",
                "unavailable",
                "temporarily unavailable",
                "503",
            )
        )
    ):
        return ClassifiedProviderError("temporarily_unavailable", True)
    return ClassifiedProviderError("request_failed", False)
