"""Thread-safe provider and key cooldown tracking."""

import hashlib
import threading
import time


class ProviderHealth:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._provider_cooldowns = {}
        self._key_cooldowns = {}
        self._model_cooldowns = {}
        self._combo_cooldowns = {}
        self._combo_failure_counts = {}
        self._last_model_failures = {}
        self._last_key_failures = {}
        self._last_provider_failures = {}
        self._request_failed_counts = {}
        self._model_failure_counts = {}

    @staticmethod
    def _key_id(key):
        return hashlib.sha256(key.encode("utf-8")).hexdigest()

    def provider_available(self, provider):
        with self._lock:
            now = self._clock()
            expiry = self._provider_cooldowns.get(provider, 0)
            if expiry <= now:
                if provider in self._provider_cooldowns:
                    self._provider_cooldowns.pop(provider, None)
                    self._last_provider_failures.pop(provider, None)
                return True
            return False

    def key_available(self, provider, key):
        with self._lock:
            now = self._clock()
            k = (provider, self._key_id(key))
            expiry = self._key_cooldowns.get(k, 0)
            if expiry <= now:
                if k in self._key_cooldowns:
                    self._key_cooldowns.pop(k, None)
                    self._last_key_failures.pop(k, None)
                return True
            return False

    def model_available(self, provider, model):
        with self._lock:
            now = self._clock()
            k = (provider, model)
            expiry = self._model_cooldowns.get(k, 0)
            if expiry <= now:
                if k in self._model_cooldowns:
                    self._model_cooldowns.pop(k, None)
                    self._model_failure_counts.pop(k, None)
                return True
            return False

    def combo_available(self, provider, key, model):
        if not key:
            return self.model_available(provider, model) if model else True
        with self._lock:
            now = self._clock()
            k = (provider, self._key_id(key), model or "")
            expiry = self._combo_cooldowns.get(k, 0)
            if expiry <= now:
                if k in self._combo_cooldowns:
                    self._combo_cooldowns.pop(k, None)
                    self._combo_failure_counts.pop(k, None)
                return True
            return False

    def combo_cooldown_expiry(self, provider, key, model):
        if not key:
            return self.model_cooldown_expiry(provider, model) if model else 0
        with self._lock:
            return self._combo_cooldowns.get((provider, self._key_id(key), model or ""), 0)

    def mark_combo_unavailable(self, provider, key, model, cooldown_seconds):
        if not key:
            if model:
                self.mark_model_unavailable(provider, model, cooldown_seconds)
            return
        with self._lock:
            k = (provider, self._key_id(key), model or "")
            expiry = self._clock() + max(0, cooldown_seconds)
            self._combo_cooldowns[k] = max(self._combo_cooldowns.get(k, 0), expiry)

    def mark_combo_backoff(self, provider, key, model, base_cooldown_seconds, max_cooldown_seconds=900.0):
        if not key:
            return self.mark_model_backoff(provider, model, base_cooldown_seconds, max_cooldown_seconds)
        with self._lock:
            k = (provider, self._key_id(key), model or "")
            count = self._combo_failure_counts.get(k, 0) + 1
            self._combo_failure_counts[k] = count
            base = max(0.0, float(base_cooldown_seconds))
            cap = max(base, float(max_cooldown_seconds))
            cooldown = min(cap, base * (2 ** (count - 1)))
            expiry = self._clock() + cooldown
            self._combo_cooldowns[k] = max(self._combo_cooldowns.get(k, 0), expiry)
            return cooldown

    def mark_combo_healthy(self, provider, key, model):
        if not key:
            return
        with self._lock:
            k = (provider, self._key_id(key), model or "")
            self._combo_cooldowns.pop(k, None)
            self._combo_failure_counts.pop(k, None)

    def model_cooldown_expiry(self, provider, model):
        with self._lock:
            return self._model_cooldowns.get((provider, model), 0)

    def provider_cooldown_expiry(self, provider):
        with self._lock:
            return self._provider_cooldowns.get(provider, 0)

    def last_provider_failure(self, provider):
        with self._lock:
            return self._last_provider_failures.get(provider)

    def mark_provider_unavailable(self, provider, cooldown_seconds):
        with self._lock:
            expiry = self._clock() + max(0, cooldown_seconds)
            self._provider_cooldowns[provider] = max(
                self._provider_cooldowns.get(provider, 0),
                expiry,
            )

    def mark_key_unavailable(self, provider, key, cooldown_seconds):
        with self._lock:
            k = (provider, self._key_id(key))
            expiry = self._clock() + max(0, cooldown_seconds)
            self._key_cooldowns[k] = max(self._key_cooldowns.get(k, 0), expiry)

    def key_cooldown_expiry(self, provider, key):
        with self._lock:
            return self._key_cooldowns.get((provider, self._key_id(key)), 0)

    def mark_model_unavailable(self, provider, model, cooldown_seconds):
        with self._lock:
            k = (provider, model)
            expiry = self._clock() + max(0, cooldown_seconds)
            self._model_cooldowns[k] = max(self._model_cooldowns.get(k, 0), expiry)

    def mark_model_backoff(self, provider, model, base_cooldown_seconds, max_cooldown_seconds=900.0):
        """Cool down (provider, model) with exponential backoff; return applied cooldown seconds."""
        with self._lock:
            k = (provider, model)
            count = self._model_failure_counts.get(k, 0) + 1
            self._model_failure_counts[k] = count
            base = max(0.0, float(base_cooldown_seconds))
            cap = max(base, float(max_cooldown_seconds))
            cooldown = min(cap, base * (2 ** (count - 1)))
            expiry = self._clock() + cooldown
            self._model_cooldowns[k] = max(self._model_cooldowns.get(k, 0), expiry)
            return cooldown

    def mark_provider_healthy(self, provider):
        with self._lock:
            self._provider_cooldowns.pop(provider, None)
            self._last_provider_failures.pop(provider, None)

    def mark_key_healthy(self, provider, key):
        with self._lock:
            k = (provider, self._key_id(key))
            self._key_cooldowns.pop(k, None)
            self._last_key_failures.pop(k, None)

    def record_key_failure(self, provider, key, category):
        with self._lock:
            self._last_key_failures[(provider, self._key_id(key))] = category

    def last_key_failure(self, provider, key):
        with self._lock:
            return self._last_key_failures.get((provider, self._key_id(key)))

    def mark_model_healthy(self, provider, model):
        with self._lock:
            self._model_cooldowns.pop((provider, model), None)
            self._last_model_failures.pop((provider, model), None)
            self._request_failed_counts.pop((provider, model), None)
            self._model_failure_counts.pop((provider, model), None)

    def record_model_failure(self, provider, model, category, long_cooldown_seconds=600):
        with self._lock:
            k = (provider, model)
            self._last_model_failures[k] = category
            self._last_provider_failures[provider] = category
            if category == "request_failed":
                count = self._request_failed_counts.get(k, 0) + 1
                self._request_failed_counts[k] = count
                if count >= 3:
                    expiry = self._clock() + max(0, long_cooldown_seconds)
                    self._model_cooldowns[k] = max(self._model_cooldowns.get(k, 0), expiry)
            else:
                self._request_failed_counts.pop(k, None)

    def record_model_success(self, provider, model):
        with self._lock:
            k = (provider, model)
            self._model_cooldowns.pop(k, None)
            self._last_model_failures.pop(k, None)
            self._request_failed_counts.pop(k, None)
            self._model_failure_counts.pop(k, None)
            self._provider_cooldowns.pop(provider, None)
            self._last_provider_failures.pop(provider, None)

    def last_model_failure(self, provider, model):
        with self._lock:
            return self._last_model_failures.get((provider, model))

    def last_provider_failure(self, provider):
        with self._lock:
            return self._last_provider_failures.get(provider)

    def model_cooldown_expiry(self, provider, model):
        with self._lock:
            return self._model_cooldowns.get((provider, model), 0)

    def provider_cooldown_expiry(self, provider):
        with self._lock:
            return self._provider_cooldowns.get(provider, 0)
