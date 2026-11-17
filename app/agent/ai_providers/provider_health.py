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

    @staticmethod
    def _key_id(key):
        return hashlib.sha256(key.encode("utf-8")).hexdigest()

    def provider_available(self, provider):
        with self._lock:
            return self._provider_cooldowns.get(provider, 0) <= self._clock()

    def key_available(self, provider, key):
        with self._lock:
            return self._key_cooldowns.get(
                (provider, self._key_id(key)), 0
            ) <= self._clock()

    def mark_provider_unavailable(self, provider, cooldown_seconds):
        with self._lock:
            self._provider_cooldowns[provider] = (
                self._clock() + max(0, cooldown_seconds)
            )

    def mark_key_unavailable(self, provider, key, cooldown_seconds):
        with self._lock:
            self._key_cooldowns[(provider, self._key_id(key))] = (
                self._clock() + max(0, cooldown_seconds)
            )

    def mark_provider_healthy(self, provider):
        with self._lock:
            self._provider_cooldowns.pop(provider, None)

    def mark_key_healthy(self, provider, key):
        with self._lock:
            self._key_cooldowns.pop((provider, self._key_id(key)), None)
