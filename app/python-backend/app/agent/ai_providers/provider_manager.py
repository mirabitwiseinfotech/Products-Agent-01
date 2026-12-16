
"""Automatic Gemini → Groq → Ollama → optional xAI failover."""

from datetime import datetime, timedelta, timezone
import itertools
import os
import random
import threading
import time

from app.agent.ai_providers import (
    gemini_provider,
    grok_provider,
    groq_provider,
    ollama_provider,
)
from app.agent.ai_providers.provider_config import ProviderConfig
from app.agent.ai_providers.provider_errors import (
    ProviderGenerationError,
    classify_provider_error,
)
from app.agent.ai_providers.provider_health import ProviderHealth
from app.core.config import settings


PROVIDER_ORDER = ("gemini", "groq", "grok", "ollama")

_DISABLED_MODELS: set[tuple[str, str]] = set()
_DISABLED_MODELS_LOCK = threading.Lock()

_GLOBAL_SEMAPHORE_LOCK = threading.Lock()
_GLOBAL_SEMAPHORE = None
_GLOBAL_SEMAPHORE_LIMIT = None


def _configured_call_limit() -> int:
    return max(1, int(os.getenv("AI_MAX_CONCURRENT_CALLS", "4") or "4"))


def _global_semaphore() -> threading.BoundedSemaphore:
    global _GLOBAL_SEMAPHORE, _GLOBAL_SEMAPHORE_LIMIT
    limit = _configured_call_limit()
    with _GLOBAL_SEMAPHORE_LOCK:
        if _GLOBAL_SEMAPHORE is None or _GLOBAL_SEMAPHORE_LIMIT != limit:
            _GLOBAL_SEMAPHORE = threading.BoundedSemaphore(limit)
            _GLOBAL_SEMAPHORE_LIMIT = limit
        return _GLOBAL_SEMAPHORE

import os, time, threading


class _SlidingWindowLimiter:
    """Thread-safe limiter: at most max_calls per period seconds."""

    def __init__(self, max_calls, period=60.0):
        self.max_calls = max(1, int(max_calls))
        self.period = float(period)
        self._lock = threading.Lock()
        self._stamps = []

    def acquire(self, max_wait=90.0):
        start = time.monotonic()
        while True:
            with self._lock:
                now = time.monotonic()
                self._stamps = [s for s in self._stamps if now - s < self.period]
                if len(self._stamps) < self.max_calls:
                    self._stamps.append(now)
                    return now - start
                wait = self.period - (now - self._stamps[0])
            if (time.monotonic() - start) + wait > max_wait:
                return time.monotonic() - start
            time.sleep(min(max(wait, 0.05), 2.0))


_GEMINI_RPM = int(os.getenv("AI_GEMINI_RPM", "12") or "12")
_GEMINI_LIMITERS: dict[str, _SlidingWindowLimiter] = {}
_GEMINI_LIMITERS_LOCK = threading.Lock()


def _gemini_limiter_for(api_key: str | None) -> _SlidingWindowLimiter | None:
    if _GEMINI_RPM <= 0 or not api_key:
        return None
    key_id = ProviderHealth._key_id(api_key)
    with _GEMINI_LIMITERS_LOCK:
        limiter = _GEMINI_LIMITERS.get(key_id)
        if limiter is None:
            limiter = _SlidingWindowLimiter(_GEMINI_RPM)
            _GEMINI_LIMITERS[key_id] = limiter
        return limiter



def _seconds_until_pacific_midnight() -> tuple[float, str]:
    """Return (seconds_until_next_midnight_PT, formatted_reset_time_PT)."""
    try:
        from zoneinfo import ZoneInfo
        pt_tz = ZoneInfo("America/Los_Angeles")
    except Exception:
        pt_tz = timezone(timedelta(hours=-8))
    now_pt = datetime.now(pt_tz)
    next_midnight = (now_pt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    secs = max(60.0, (next_midnight - now_pt).total_seconds())
    return secs, next_midnight.strftime("%Y-%m-%d %H:%M %Z")


def _is_high_quality_seo_prompt(prompt: str) -> bool:
    """True for SEO title, meta description, product description, or keyword research (must stay on cloud)."""
    lowered = str(prompt or "").lower()
    if any(m in lowered for m in ("seo", "meta description", "descriptionhtml", "product description", "keyword")):
        return True
    return False
def _disable_model(provider: str, model_name: str) -> None:
    with _DISABLED_MODELS_LOCK:
        is_new = (provider, model_name) not in _DISABLED_MODELS
        _DISABLED_MODELS.add((provider, model_name))
    if is_new:
        print(f"[ai-skip] model {model_name} not found, disabled until restart", flush=True)


def _is_model_disabled(provider: str, model_name: str | None) -> bool:
    if not model_name:
        return False
def _disable_model(provider: str, model_name: str) -> None:
        return (provider, model_name) in _DISABLED_MODELS


class ProviderManager:
    def __init__(
        self,
        config=None,
        *,
        health=None,
        sleep=time.sleep,
        clock=time.monotonic,
        generators=None,
        discover_models=True,
    ):
        self.config = config or ProviderConfig.from_settings(settings)
        self._clock = clock
        self.health = health or ProviderHealth(clock=clock)
        self.sleep = sleep
        self.discover_models = discover_models

        self.generators = generators or {
            "gemini": gemini_provider.generate,
            "groq": groq_provider.generate,
            "ollama": ollama_provider.generate,
            "grok": grok_provider.generate,
        }

        self._model_cache = {}
        self._model_cache_ttl_seconds = 300
        self._call_limit = _configured_call_limit()
        self._provider_semaphores = {
            p: threading.BoundedSemaphore(1 if p == "ollama" else self._call_limit)
            for p in PROVIDER_ORDER
        }
        self._semaphores_lock = threading.Lock()
        self._skip_log_lock = threading.Lock()
        self._logged_skips = {}
        self._model_cooldown_seconds = max(5, int(os.getenv("AI_MODEL_COOLDOWN_SECONDS", "60") or "60"))
        self._daily_quota_cooldown_seconds = max(60, int(os.getenv("AI_DAILY_QUOTA_COOLDOWN_SECONDS", "900") or "900"))
        self._request_failed_cooldown_seconds = max(60, int(os.getenv("AI_REQUEST_FAILED_COOLDOWN_SECONDS", "600") or "600"))

    def _semaphore_for(self, provider):
        sem = self._provider_semaphores.get(provider)
        if sem is None:
            with self._semaphores_lock:
                sem = self._provider_semaphores.get(provider)
                if sem is None:
                    sem = threading.BoundedSemaphore(self._call_limit)
                    self._provider_semaphores[provider] = sem
        return sem

    def _log_skip_once(self, key, message, token=None):
        with self._skip_log_lock:
            if key in self._logged_skips and self._logged_skips[key] == token:
                return
            self._logged_skips[key] = token
        print(message, flush=True)

    def _clear_skip_log(self, *keys):
        with self._skip_log_lock:
            for key in keys:
                self._logged_skips.pop(key, None)

    def _configured_combinations(self, provider):
        if provider == "gemini":
            return tuple(
                {"api_key": key, "model": model}
                for key, model in itertools.product(
                    self.config.gemini_keys,
                    self.config.gemini_models,
                )
            )

        if provider == "groq":
            return tuple(
                {"api_key": key, "model": model}
                for key, model in itertools.product(
                    self.config.groq_keys,
                    self.config.groq_models,
                )
            )

        if provider == "ollama":
            if not getattr(self.config, "ollama_enabled", False):
                return ()
            return tuple(
                {"model": model}
                for model in self.config.ollama_models
            )

        return tuple(
            {"api_key": key, "model": model}
            for key, model in itertools.product(
                self.config.grok_keys,
                self.config.grok_models,
            )
        )

    def _discover_combinations(self, provider):
        if not self.discover_models:
            return ()

        cached = self._model_cache.get(provider)
        now = time.monotonic()

        if cached and now - cached[0] < self._model_cache_ttl_seconds:
            return cached[1]

        try:
            if provider == "gemini":
                found = []

                for key in self.config.gemini_keys:
                    if not self.health.key_available(provider, key):
                        continue

                    try:
                        models = gemini_provider.list_models(
                            api_key=key,
                            timeout_seconds=self.config.discovery_timeout_seconds,
                        )

                        found.extend(
                            {"api_key": key, "model": model}
                            for model in models
                        )
                    except Exception:
                        continue

                result = tuple(found)
                self._model_cache[provider] = (now, result)
                return result

            if provider == "groq":
                found = []

                for key in self.config.groq_keys:
                    if not self.health.key_available(provider, key):
                        continue

                    try:
                        models = groq_provider.list_models(
                            api_key=key,
                            timeout_seconds=self.config.discovery_timeout_seconds,
                        )

                        found.extend(
                            {"api_key": key, "model": model}
                            for model in models
                        )
                    except Exception:
                        continue

                result = tuple(found)
                self._model_cache[provider] = (now, result)
                return result

            if provider == "ollama":
                if not getattr(self.config, "ollama_enabled", False):
                    return ()
                result = tuple(
                    {"model": model}
                    for model in ollama_provider.list_models(
                        base_url=self.config.ollama_base_url,
                        timeout_seconds=self.config.discovery_timeout_seconds,
                    )
                )

                self._model_cache[provider] = (now, result)
                return result

        except Exception:
            # Discovery is best-effort.
            # Configured model IDs remain usable.
            self._model_cache[provider] = (now, ())
            return ()

        return ()

    def _combinations(self, provider):
        configured = self._configured_combinations(provider)
        discovered = self._discover_combinations(provider)

        # Prefer configured ordering, then append discovered models.
        seen = set()
        result = []
        blocklist = tuple(
            b.lower()
            for b in getattr(self.config, "ai_model_blocklist", ())
            if b
        )

        for item in (*configured, *discovered):
            model_lower = str(item.get("model", "")).lower()
            if _is_model_disabled(provider, item.get("model")):
                continue
            if provider == "ollama" and ollama_provider.is_excluded_ollama_model(model_lower):
                continue
            if item not in configured and (
                any(
                    word in model_lower
                    for word in (
                        "orpheus", "allam", "playai", "tts", "whisper", "guard", "embedding",
                        "image", "audio", "speech", "deep-research", "antigravity", "banana", "live",
                    )
                )
                or any(blocked in model_lower for blocked in blocklist)
            ):
                continue
            identity = (item.get("api_key"), item["model"])

            if identity not in seen:
                seen.add(identity)
                result.append(item)

        return tuple(result)

    def _is_discovered(self, provider, combination):
        identity = (combination.get("api_key"), combination.get("model"))
        configured = {
            (c.get("api_key"), c.get("model"))
            for c in self._configured_combinations(provider)
        }
        return identity not in configured

    def _speed_order(self, provider, combinations, *, short_call=False):
        """Configured models always first; discovered models only after configured models."""
        configured = {
            (c.get("api_key"), c.get("model"))
            for c in self._configured_combinations(provider)
        }

        def is_conf(item):
            return (item.get("api_key"), item.get("model")) in configured

        if provider == "ollama":
            return tuple(
                sorted(
                    combinations,
                    key=lambda item: (
                        0 if is_conf(item) else 1,
                        ollama_provider._model_size_rank(item.get("model", "")),
                    ),
                )
            )
        if provider != "gemini":
            return tuple(sorted(combinations, key=lambda item: 0 if is_conf(item) else 1))

        def rank(item):
            name = str(item.get("model", "")).lower()
            tier = 0 if is_conf(item) else 1
            if "flash-lite" in name:
                return (tier, 0)
            if "flash" in name:
                return (tier, 1)
            if "-pro" in name:
                return (tier, 3)
            if "gemma" in name:
                return (tier, 4)
            return (tier, 2)

        return tuple(sorted(combinations, key=rank))

    def _provider_skip_info(self, provider, combinations):
        """Return (category, retry_after_seconds, log_token) if provider has no usable combination, else None."""
        if not self.health.provider_available(provider):
            prov_exp = self.health.provider_cooldown_expiry(provider) if hasattr(self.health, "provider_cooldown_expiry") else 0
            rem = max(0.0, prov_exp - self._clock()) if prov_exp else None
            return ("cooldown", rem, prov_exp)

        if not combinations:
            return ("unconfigured", None, "unconfigured")

        has_keyed = any(c.get("api_key") for c in combinations)
        any_key_ok = not has_keyed
        any_invalid_key = False
        now = self._clock()
        min_exp = None

        for c in combinations:
            key = c.get("api_key")
            model_name = c.get("model")
            key_ok = (not key) or self.health.key_available(provider, key)
            if key_ok:
                any_key_ok = True
            elif key and hasattr(self.health, "last_key_failure") and self.health.last_key_failure(provider, key) == "invalid_key":
                any_invalid_key = True
            if not key_ok or _is_model_disabled(provider, model_name):
                continue
            if not model_name or not hasattr(self.health, "combo_available") or self.health.combo_available(provider, key, model_name):
                return None
            exp = self.health.combo_cooldown_expiry(provider, key, model_name) if hasattr(self.health, "combo_cooldown_expiry") else 0
            if exp > now and (min_exp is None or exp < min_exp):
                min_exp = exp

        if not any_key_ok:
            last_fail = self.health.last_provider_failure(provider) if hasattr(self.health, "last_provider_failure") else None
            category = "invalid_key" if (any_invalid_key or last_fail == "invalid_key") else "cooldown"
            return (category, None, category)

        rem = max(0.0, min_exp - now) if min_exp is not None else None
        return ("cooldown", rem, min_exp if min_exp is not None else "unavailable")

    def _record_combination_success(self, provider, combination):
        key = combination.get("api_key")
        model_name = combination.get("model")
        if hasattr(self.health, "record_model_success"):
            self.health.record_model_success(provider, model_name or "")
        self.health.mark_provider_healthy(provider)
        if key and hasattr(self.health, "mark_combo_healthy"):
            self.health.mark_combo_healthy(provider, key, model_name)
        if key:
            self.health.mark_key_healthy(provider, key)
        if model_name and hasattr(self.health, "mark_model_healthy"):
            self.health.mark_model_healthy(provider, model_name)
        self._clear_skip_log(("provider", provider), ("model", provider, model_name))

    def _handle_combination_failure(self, provider, combination, failure):
        key = combination.get("api_key")
        model_name = combination.get("model")
        category = failure["category"]

        if key and (category == "invalid_key" or (category == "quota" and failure.get("is_credential_quota"))):
            if hasattr(self.health, "record_key_failure"):
                self.health.record_key_failure(provider, key, category)
            if category == "invalid_key":
                key_cooldown = self.config.cooldown_seconds
            elif failure.get("is_daily_quota"):
                key_cooldown, reset_str = _seconds_until_pacific_midnight()
                print(f"[ai-quota] daily quota hit for {provider}/{model_name} (credential); cooling down until {reset_str} ({key_cooldown:.0f}s)", flush=True)
            elif failure.get("retry_after_seconds") is not None:
                key_cooldown = min(120.0, float(failure["retry_after_seconds"]) + random.uniform(0.0, 0.4))
            else:
                key_cooldown = min(60.0, float(getattr(self, "_model_cooldown_seconds", 60)))
            self.health.mark_key_unavailable(
                provider,
                key,
                key_cooldown,
            )
            if category == "quota":
                print(f"[ai-failover] {provider}/{model_name} -> next (credential {category}, {key_cooldown:.0f}s)", flush=True)
                return
        elif hasattr(self.health, "record_model_failure"):
            self.health.record_model_failure(
                provider,
                model_name or "",
                category,
                self._request_failed_cooldown_seconds,
            )

        if provider == "ollama" and failure.get("is_connection_error"):
            self.health.mark_provider_unavailable("ollama", 60.0)
            self._log_skip_once(
                ("ollama_unreachable",),
                f"[ai-skip] ollama unreachable at {self.config.ollama_base_url}, skipping",
            )
            return

        if model_name and failure["category"] == "model_not_found":
            _disable_model(provider, model_name)
            cached = self._model_cache.get(provider)
            if cached:
                self._model_cache[provider] = (
                    cached[0],
                    tuple(c for c in cached[1] if c.get("model") != model_name),
                )
            print(f"[ai-failover] {provider}/{model_name} -> next (404 model_not_found, removed)", flush=True)
        elif model_name and failure["category"] == "quota":
            if failure.get("is_daily_quota"):
                cooldown, reset_str = _seconds_until_pacific_midnight()
                if hasattr(self.health, "mark_combo_unavailable"):
                    self.health.mark_combo_unavailable(provider, key, model_name, cooldown)
                print(f"[ai-quota] daily quota hit for {provider}/{model_name}; cooling down until {reset_str} ({cooldown:.0f}s)", flush=True)
            elif failure.get("retry_after_seconds") is not None:
                cooldown = min(120.0, float(failure["retry_after_seconds"]) + random.uniform(0.0, 0.4))
                if hasattr(self.health, "mark_combo_unavailable"):
                    self.health.mark_combo_unavailable(provider, key, model_name, cooldown)
                print(f"[ai-failover] {provider}/{model_name} -> next (429 per-minute, {cooldown:.0f}s)", flush=True)
            else:
                base = getattr(self, "_model_cooldown_seconds", 60)
                if hasattr(self.health, "mark_combo_backoff"):
                    cooldown = self.health.mark_combo_backoff(provider, key, model_name, base, max_cooldown_seconds=900.0)
                elif hasattr(self.health, "mark_model_unavailable"):
                    cooldown = base
                    self.health.mark_model_unavailable(provider, model_name, cooldown)
                else:
                    cooldown = base
                print(f"[ai-failover] {provider}/{model_name} -> next (quota, {cooldown:.0f}s)", flush=True)
        else:
            print(f"[ai-failover] {provider}/{model_name} -> next ({category})", flush=True)

    def generate_text(self, prompt, *, max_attempts=None, timeout_seconds=None, allow_local=None):
        raw_timeout = float(timeout_seconds) if timeout_seconds is not None else float(self.config.request_timeout_seconds)
        effective_timeout = max(45.0, raw_timeout) if (timeout_seconds is None or raw_timeout >= 20.0) else raw_timeout
        short_call = timeout_seconds is not None and raw_timeout <= 20.0
        attempt_cap = max_attempts if max_attempts is not None else getattr(self.config, "max_total_attempts", 5)
        if allow_local is None:
            allow_local = not _is_high_quality_seo_prompt(prompt)

        for wait_round in range(2):
            deadline = self._clock() + max(120.0, float(effective_timeout) * 2.5 + 25.0)
            attempts = 0
            failures = []

            for provider in PROVIDER_ORDER:
                if provider == "ollama" and not allow_local:
                    continue
                if provider != "ollama" and self._clock() > deadline:
                    continue

                # Normal text generation supports configured and discovered models.
                combinations = self._speed_order(provider, self._combinations(provider), short_call=short_call)
                skip_info = self._provider_skip_info(provider, combinations)
                if skip_info is not None:
                    skip_cat, rem, token = skip_info
                    rem_part = f", {rem:.0f}s left" if rem is not None else ""
                    self._log_skip_once(
                        ("provider", provider),
                        f"[ai-skip] provider {provider} skipped ({skip_cat}{rem_part})",
                        token=token,
                    )
                    failures.append(
                        {"provider": provider, "category": skip_cat, **({"retry_after_seconds": rem} if rem is not None else {})}
                    )
                    continue

                if provider == "ollama":
                    ollama_budget = max(float(getattr(self.config, "ollama_timeout_seconds", 120.0)), 120.0)
                    provider_deadline = self._clock() + ollama_budget * 2.0
                    provider_cap = 2
                else:
                    provider_deadline = min(deadline, self._clock() + max(95.0, float(effective_timeout) * 2.0 + 10.0))
                    provider_cap = attempt_cap
                provider_attempts = 0

                for combination in combinations:
                    if provider_attempts >= provider_cap:
                        break
                    key = combination.get("api_key")
                    model_name = combination.get("model")

                    if key and not self.health.key_available(provider, key):
                        continue

                    if _is_model_disabled(provider, model_name):
                        continue

                    if model_name and hasattr(self.health, "combo_available") and not self.health.combo_available(provider, key, model_name):
                        exp = self.health.combo_cooldown_expiry(provider, key, model_name) if hasattr(self.health, "combo_cooldown_expiry") else 0
                        rem = max(0.0, exp - self._clock()) if exp else 0.0
                        self._log_skip_once(
                            ("model", provider, model_name),
                            f"[ai-skip] {provider} model {model_name} skipped (cooldown, {rem:.0f}s left)",
                            token=exp,
                        )
                        continue

                    if self._clock() > provider_deadline:
                        timeout_failure = {"provider": provider, "category": "timeout"}
                        failures.append(timeout_failure)
                        break

                    if provider == "gemini" and key:
                        limiter = _gemini_limiter_for(key)
                        if limiter is not None:
                            limiter.acquire()

                    attempts += 1
                    provider_attempts += 1

                    timing = {}
                    result, failure = self._try_combination(
                        provider,
                        prompt,
                        combination,
                        timeout_seconds=timeout_seconds,
                        timing=timing,
                        is_discovered=self._is_discovered(provider, combination),
                        deadline=provider_deadline,
                    )

                    if failure is None:
                        self._record_combination_success(provider, combination)
                        return (
                            result.text.strip()
                            if provider == "gemini"
                            else result
                        )

                    failures.append(failure)
                    self._handle_combination_failure(provider, combination, failure)

            if attempts == 0 and not failures:
                failures.append({"provider": "all", "category": "temporarily_unavailable"})

            if wait_round == 0:
                cooldown_waits = [
                    float(f["retry_after_seconds"])
                    for f in failures
                    if f.get("retry_after_seconds") is not None and float(f["retry_after_seconds"]) > 0
                ]
                if cooldown_waits:
                    wait_s = min(60.0, min(cooldown_waits))
                    if wait_s <= 10.0:
                        print(f"[ai-wait] all providers cooling down; waiting {wait_s:.1f}s before retry", flush=True)
                        self.sleep(wait_s)
                        continue
                    print(f"[ai-wait] all providers cooling down ({wait_s:.0f}s); returning recoverable wait state", flush=True)
                    break
            break

        if not failures and attempts >= attempt_cap:
            failures.append({"provider": "all", "category": "max_attempts_reached"})

        raise ProviderGenerationError(failures)

    def generate_gemini_research(self, prompt, *, use_google_search):
        """
        Grounded research stays Gemini-only.

        Only explicitly configured Gemini models are used.
        Discovered models are not attempted for grounded research.
        """

        provider = "gemini"

        # Grounded research uses configured Gemini combinations only.
        combinations = self._configured_combinations(provider)
        skip_info = self._provider_skip_info(provider, combinations)
        if skip_info is not None:
            skip_cat, rem, token = skip_info
            rem_part = f", {rem:.0f}s left" if rem is not None else ""
            self._log_skip_once(
                ("provider", provider),
                f"[ai-skip] provider {provider} skipped ({skip_cat}{rem_part})",
                token=token,
            )
            raise ProviderGenerationError(
                [{"provider": provider, "category": skip_cat, **({"retry_after_seconds": rem} if rem is not None else {})}]
            )

        failures = []

        for combination in combinations:
            key = combination.get("api_key")
            model_name = combination.get("model")

            if key and not self.health.key_available(provider, key):
                continue

            if _is_model_disabled(provider, model_name):
                continue

            if model_name and hasattr(self.health, "model_available") and not self.health.model_available(provider, model_name):
                exp = self.health.model_cooldown_expiry(provider, model_name) if hasattr(self.health, "model_cooldown_expiry") else 0
                rem = max(0.0, exp - self._clock()) if exp else 0.0
                self._log_skip_once(
                    ("model", provider, model_name),
                    f"[ai-skip] {provider} model {model_name} skipped (cooldown, {rem:.0f}s left)",
                    token=exp,
                )
                continue

            result, failure = self._try_combination(
                provider,
                prompt,
                combination,
                use_google_search=use_google_search,
            )

            if failure is None:
                self._record_combination_success(provider, combination)
                return result

            failures.append(failure)
            self._handle_combination_failure(provider, combination, failure)

        if not failures:
            failures.append(
                {"provider": provider, "category": "cooldown"}
            )

        raise ProviderGenerationError(failures)

    def _try_combination(
        self,
        provider,
        prompt,
        combination,
        *,
        use_google_search=False,
        timeout_seconds=None,
        timing=None,
        is_discovered=False,
        deadline=None,
    ):
        kwargs = dict(combination)
        base_timeout = timeout_seconds if timeout_seconds is not None else self.config.request_timeout_seconds
        if provider == "ollama":
            effective_base_timeout = float(getattr(self.config, "ollama_timeout_seconds", 120.0))
            kwargs["base_url"] = self.config.ollama_base_url
        else:
            effective_base_timeout = max(45.0, float(base_timeout)) if (timeout_seconds is None or float(base_timeout) >= 20.0) else float(base_timeout)
        kwargs["timeout_seconds"] = effective_base_timeout

        if provider == "gemini":
            kwargs["use_google_search"] = use_google_search

        retries = self.config.max_retries_per_request
        attempt_idx = 0
        timeout_retried = False

        while True:
            if deadline is not None:
                rem = deadline - self._clock()
                if rem <= 0.2:
                    return (None, {"provider": provider, "category": "timeout"})
                kwargs["timeout_seconds"] = max(10.0, min(effective_base_timeout, rem)) if provider == "gemini" else min(effective_base_timeout, rem)
            wait_t0 = self._clock()
            t0 = wait_t0
            try:
                # Limit concurrent AI calls per provider and globally; release before backoff sleep.
                with self._semaphore_for(provider):
                    with _global_semaphore():
                        t0 = self._clock()
                        wait_s = max(0.0, t0 - wait_t0)
                        if timing is not None:
                            timing["wait_seconds"] = timing.get("wait_seconds", 0.0) + wait_s
                        if deadline is not None:
                            rem_after_wait = deadline - t0
                            if rem_after_wait <= 0.2:
                                raise TimeoutError("Provider call deadline exceeded while waiting for concurrency slot.")
                            kwargs["timeout_seconds"] = max(10.0, min(effective_base_timeout, rem_after_wait)) if provider == "gemini" else min(effective_base_timeout, rem_after_wait)
                        res = self.generators[provider](prompt, **kwargs)
                latency_ms = max(0, int((self._clock() - t0) * 1000))
                print(f"[ai-call] {time.strftime('%H:%M:%S')} OK {provider} {combination.get('model')} {latency_ms}ms", flush=True)
                try:
                    from app.services.ai_usage_service import record_ai_usage
                    from app.key_usage.context import usage_extra
                    record_ai_usage(
                        provider=provider,
                        model=combination.get("model", "default"),
                        prompt=prompt,
                        completion=str(res) if res else "",
                        latency_ms=latency_ms,
                        success=True,
                        **usage_extra(provider, res),
                    )
                except Exception:
                    pass
                return (
                    res,
                    None,
                )

            except Exception as exc:
                latency_ms = max(0, int((self._clock() - t0) * 1000))
                classified = classify_provider_error(exc)
                base_delay = float(self.config.retry_delay_seconds or 0)
                next_delay = (
                    min(8.0, base_delay * (2 ** attempt_idx)) + random.uniform(0.0, 0.4)
                    if base_delay > 0
                    else 0.0
                )
                out_of_budget = deadline is not None and (deadline - self._clock() - next_delay) <= 0.5
                if classified.category == "timeout" and not timeout_retried:
                    timeout_retried = True
                    effective_base_timeout = float(kwargs["timeout_seconds"]) * 2.0
                    kwargs["timeout_seconds"] = effective_base_timeout
                    if deadline is not None:
                        deadline = max(deadline, self._clock() + effective_base_timeout + 5.0)
                    will_retry = True
                else:
                    will_retry = bool(classified.retryable and retries > 0 and latency_ms <= 10000 and not out_of_budget)
                if will_retry:
                    decision = "retry"
                elif classified.category == "model_not_found":
                    decision = "disable_model_and_fallback"
                else:
                    decision = "fallback"

                req_id = None
                try:
                    from app.key_usage.context import current_request_id
                    req_id = current_request_id.get()
                except Exception:
                    req_id = None

                status_part = f" status={classified.status_code}" if classified.status_code is not None else ""
                req_part = f" request_id={req_id}" if req_id else ""
                msg_part = f" msg={classified.message}" if classified.message else ""
                print(
                    f"[ai-call] {time.strftime('%H:%M:%S')} FAIL provider={provider} model={combination.get('model')} "
                    f"duration_ms={latency_ms} category={classified.category}{status_part} decision={decision}{req_part}{msg_part}",
                    flush=True,
                )

                try:
                    from app.services.ai_usage_service import record_ai_usage
                    from app.key_usage.context import usage_extra
                    record_ai_usage(
                        provider=provider,
                        model=combination.get("model", "default"),
                        prompt=prompt,
                        latency_ms=latency_ms,
                        success=False,
                        error_category=classified.category,
                        **usage_extra(provider),
                    )
                except Exception:
                    pass

                if not will_retry:
                    failure_info = {
                        "provider": provider,
                        "category": classified.category,
                    }
                    if classified.status_code is not None:
                        failure_info["status_code"] = classified.status_code
                    if classified.message:
                        failure_info["message"] = classified.message
                    if classified.retry_after_seconds is not None:
                        failure_info["retry_after_seconds"] = classified.retry_after_seconds
                    if classified.is_daily_quota:
                        failure_info["is_daily_quota"] = True
                    if classified.is_credential_quota:
                        failure_info["is_credential_quota"] = True
                    if classified.is_connection_error:
                        failure_info["is_connection_error"] = True
                    return (None, failure_info)

                retries -= 1
                attempt_idx += 1

                if next_delay > 0:
                    # Exponential backoff + small jitter on retryable errors (e.g. 429)
                    self.sleep(next_delay)


_default_manager = None


def get_provider_manager():
    global _default_manager

    if _default_manager is None:
        _default_manager = ProviderManager()

    return _default_manager


def reset_provider_manager():
    global _default_manager
    _default_manager = None


def log_provider_startup_summary():
    """Log one concise startup line with providers, key counts, model names, and Ollama reachability (never keys)."""
    try:
        mgr = get_provider_manager()
        cfg = mgr.config
        ollama_reachable = False
        ollama_models = list(cfg.ollama_models)
        try:
            discovered = ollama_provider.list_models(base_url=cfg.ollama_base_url, timeout_seconds=2.0)
            ollama_reachable = True
            ollama_models = list(dict.fromkeys([*ollama_models, *discovered]))
        except Exception:
            ollama_reachable = False
        parts = [
            f"gemini(keys={len(cfg.gemini_keys)}, models={list(cfg.gemini_models)})",
            f"groq(keys={len(cfg.groq_keys)}, models={list(cfg.groq_models)})",
            f"grok(keys={len(cfg.grok_keys)}, models={list(cfg.grok_models)})",
            f"ollama(reachable={ollama_reachable}, models={ollama_models})",
        ]
        print(f"[ai-startup] providers: {' | '.join(parts)}", flush=True)
        print(
            f"[ai-config] AI_GEMINI_RPM={_GEMINI_RPM} request_timeout_s={cfg.request_timeout_seconds} ollama_timeout_s={cfg.ollama_timeout_seconds}",
            flush=True,
        )
    except Exception as exc:
        print(f"[ai-startup] provider summary unavailable: {exc}", flush=True)


# --- merchant-key-isolation (added) ---
from app.core.byo_gemini_key import current_gemini_key

_MERCHANT_HEALTH_LOCK = threading.Lock()
_MERCHANT_HEALTH: dict[str, ProviderHealth] = {}


def _merchant_health_for(key: str, clock=time.monotonic) -> ProviderHealth:
    key_id = ProviderHealth._key_id(key)
    with _MERCHANT_HEALTH_LOCK:
        health = _MERCHANT_HEALTH.get(key_id)
        if health is None:
            health = ProviderHealth(clock=clock)
            _MERCHANT_HEALTH[key_id] = health
        return health


class _MerchantKeyManager(ProviderManager):
    """One merchant-key call: Gemini only, with its own isolated cooldowns per key."""

    def __init__(self, *args, merchant_key: str, **kwargs):
        self._merchant_key = merchant_key
        super().__init__(*args, **kwargs)

    def _configured_combinations(self, provider):
        if provider != "gemini":
            return ()
        return tuple(
            {"api_key": self._merchant_key, "model": model}
            for model in self.config.gemini_models
        )


def _isolate_merchant_calls(name):
    shared = getattr(ProviderManager, name)

    def method(self, *args, **kwargs):
        merchant_key = current_gemini_key.get()
        if merchant_key and not isinstance(self, _MerchantKeyManager):
            self = _MerchantKeyManager(
                self.config,
                merchant_key=merchant_key,
                health=_merchant_health_for(merchant_key, clock=self._clock),
                sleep=self.sleep,
                clock=self._clock,
                generators=self.generators,
                discover_models=False,
            )
        return shared(self, *args, **kwargs)

    setattr(ProviderManager, name, method)


_isolate_merchant_calls("generate_text")
_isolate_merchant_calls("generate_gemini_research")


# --- agent-link (added) ---
_research_without_name = ProviderManager.generate_gemini_research


def _research_with_name(self, *args, **kwargs):
    from app.key_usage.context import current_agent_name

    token = current_agent_name.set("researcher")
    try:
        return _research_without_name(self, *args, **kwargs)
    finally:
        current_agent_name.reset(token)


ProviderManager.generate_gemini_research = _research_with_name
