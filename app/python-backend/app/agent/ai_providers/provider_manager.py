
"""Automatic Gemini → Groq → Ollama → optional xAI failover."""

import itertools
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


PROVIDER_ORDER = ("gemini", "groq", "ollama", "grok")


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

        for item in (*configured, *discovered):
            if item not in configured and any(
                word in str(item.get("model", "")).lower()
                for word in ("image", "deep-research", "antigravity", "banana", "tts", "embedding", "live", "whisper", "guard")
            ):
                continue
            identity = (item.get("api_key"), item["model"])

            if identity not in seen:
                seen.add(identity)
                result.append(item)

        return tuple(result)

    def _speed_order(self, provider, combinations):
        """Fast Gemini models first; slow ones (pro, gemma) last. Configured models keep priority."""
        if provider != "gemini":
            return combinations
        configured = {
            (c.get("api_key"), c.get("model"))
            for c in self._configured_combinations(provider)
        }

        def rank(item):
            if (item.get("api_key"), item.get("model")) in configured:
                return 0
            name = str(item.get("model", "")).lower()
            if "gemma" in name:
                return 5
            if "-pro" in name:
                return 4
            if "flash-lite" in name:
                return 1
            if "flash" in name:
                return 2
            return 3

        return tuple(sorted(combinations, key=rank))

    def generate_text(self, prompt):
        deadline = time.monotonic() + 60  # stop trying more models after 60s in total
        failures = []

        for provider in PROVIDER_ORDER:
            if not self.health.provider_available(provider):
                failures.append(
                    {"provider": provider, "category": "cooldown"}
                )
                continue

            # Normal text generation supports configured and discovered models.
            combinations = self._speed_order(provider, self._combinations(provider))
            provider_deadline = time.monotonic() + (25 if provider == "gemini" else 60)

            if not combinations:
                failures.append(
                    {"provider": provider, "category": "unconfigured"}
                )
                continue

            attempted = False

            for combination in combinations:
                key = combination.get("api_key")
                model_name = combination.get("model")

                if key and not self.health.key_available(provider, key):
                    continue

                if model_name and hasattr(self.health, "model_available") and not self.health.model_available(provider, model_name):
                    continue

                attempted = True

                if time.monotonic() > min(deadline, provider_deadline):
                    failures.append({"provider": provider, "category": "timeout"})
                    break
                result, failure = self._try_combination(
                    provider,
                    prompt,
                    combination,
                )

                if failure is None:
                    self.health.mark_provider_healthy(provider)

                    if key:
                        self.health.mark_key_healthy(provider, key)

                    if model_name and hasattr(self.health, "mark_model_healthy"):
                        self.health.mark_model_healthy(provider, model_name)

                    return (
                        result.text.strip()
                        if provider == "gemini"
                        else result
                    )

                failures.append(failure)

                if key and failure["category"] == "invalid_key":
                    self.health.mark_key_unavailable(
                        provider,
                        key,
                        self.config.cooldown_seconds,
                    )

                if model_name and failure["category"] in ("quota", "model_not_found") and hasattr(self.health, "mark_model_unavailable"):
                    self.health.mark_model_unavailable(
                        provider,
                        model_name,
                        self.config.cooldown_seconds,
                    )

            if attempted:
                self.health.mark_provider_unavailable(
                    provider,
                    self.config.cooldown_seconds,
                )

        raise ProviderGenerationError(failures)

    def generate_gemini_research(self, prompt, *, use_google_search):
        """
        Grounded research stays Gemini-only.

        Only explicitly configured Gemini models are used.
        Discovered models are not attempted for grounded research.
        """

        provider = "gemini"

        if not self.health.provider_available(provider):
            raise ProviderGenerationError(
                [{"provider": provider, "category": "cooldown"}]
            )

        # Grounded research uses configured Gemini combinations only.
        combinations = self._configured_combinations(provider)

        if not combinations:
            raise ProviderGenerationError(
                [{"provider": provider, "category": "unconfigured"}]
            )

        failures = []
        attempted = False

        for combination in combinations:
            key = combination.get("api_key")
            model_name = combination.get("model")

            if key and not self.health.key_available(provider, key):
                continue

            if model_name and hasattr(self.health, "model_available") and not self.health.model_available(provider, model_name):
                continue

            attempted = True

            result, failure = self._try_combination(
                provider,
                prompt,
                combination,
                use_google_search=use_google_search,
            )

            if failure is None:
                self.health.mark_provider_healthy(provider)

                if key:
                    self.health.mark_key_healthy(provider, key)

                if model_name and hasattr(self.health, "mark_model_healthy"):
                    self.health.mark_model_healthy(provider, model_name)

                return result

            failures.append(failure)

            if key and failure["category"] == "invalid_key":
                self.health.mark_key_unavailable(
                    provider,
                    key,
                    self.config.cooldown_seconds,
                )

            if model_name and failure["category"] in ("quota", "model_not_found") and hasattr(self.health, "mark_model_unavailable"):
                self.health.mark_model_unavailable(
                    provider,
                    model_name,
                    self.config.cooldown_seconds,
                )

        if not attempted and not failures:
            failures.append(
                {"provider": provider, "category": "cooldown"}
            )

        error = ProviderGenerationError(failures)

        if not error.quota_exhausted:
            self.health.mark_provider_unavailable(
                provider,
                self.config.cooldown_seconds,
            )

        raise error

    def _try_combination(
        self,
        provider,
        prompt,
        combination,
        *,
        use_google_search=False,
    ):
        kwargs = dict(combination)
        kwargs["timeout_seconds"] = self.config.request_timeout_seconds

        if provider == "ollama":
            kwargs["base_url"] = self.config.ollama_base_url

        if provider == "gemini":
            kwargs["use_google_search"] = use_google_search

        retries = self.config.max_retries_per_request

        while True:
            t0 = time.perf_counter()
            try:
                res = self.generators[provider](prompt, **kwargs)
                latency_ms = int((time.perf_counter() - t0) * 1000)
                print(f"[ai-call] {time.strftime('%H:%M:%S')} {provider} {combination.get('model')} {latency_ms}ms", flush=True)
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
                latency_ms = int((time.perf_counter() - t0) * 1000)
                print(f"[ai-call] {time.strftime('%H:%M:%S')} {provider} {combination.get('model')} {latency_ms}ms", flush=True)
                classified = classify_provider_error(exc)

                if not classified.retryable or retries <= 0 or latency_ms > 10000:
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
                    return (
                        None,
                        {
                            "provider": provider,
                            "category": classified.category,
                        },
                    )

                retries -= 1

                if self.config.retry_delay_seconds:
                    self.sleep(self.config.retry_delay_seconds)


_default_manager = None


def get_provider_manager():
    global _default_manager

    if _default_manager is None:
        _default_manager = ProviderManager()

    return _default_manager


def reset_provider_manager():
    global _default_manager
    _default_manager = None


# --- merchant-key-isolation (added) ---
from app.core.byo_gemini_key import current_gemini_key


class _MerchantKeyManager(ProviderManager):
    """One merchant-key call: Gemini only, with its own cooldowns."""

    def _configured_combinations(self, provider):
        if provider != "gemini":
            return ()
        by_model = {}
        for item in super()._configured_combinations(provider):
            by_model.setdefault(item["model"], item)
        return tuple(by_model.values())


def _isolate_merchant_calls(name):
    shared = getattr(ProviderManager, name)

    def method(self, *args, **kwargs):
        if current_gemini_key.get() and not isinstance(self, _MerchantKeyManager):
            self = _MerchantKeyManager(
                self.config,
                sleep=self.sleep,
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
