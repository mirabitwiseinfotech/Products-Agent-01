
from types import SimpleNamespace
from app.agent.ai_providers.provider_errors import classify_provider_error
from app.agent.ai_providers.provider_health import ProviderHealth
from app.agent.ai_providers.provider_manager import ProviderManager
from app.agent.ai_providers.provider_config import ProviderConfig

def test_daily_quota_classification():
    # 1. Daily quota exhaustion -> retryable must be False
    err1 = Exception("Resource has been exhausted (e.g. check quota). [429]: Quota exceeded for metric: GenerateRequestsPerDayPerProject")
    cls1 = classify_provider_error(err1)
    assert cls1.category == "quota"
    assert cls1.retryable is False

    # 2. Transient rate limit -> retryable is True
    err2 = Exception("429 Too Many Requests: rate limit exceeded. Please retry later.")
    cls2 = classify_provider_error(err2)
    assert cls2.category == "quota"
    assert cls2.retryable is True
    print("[PASS] test_daily_quota_classification (distinguishes transient 429 from daily quota)")

def test_model_cooldown_tracking():
    tracker = ProviderHealth()
    assert tracker.model_available("gemini", "gemini-3.5-flash-lite") is True
    
    tracker.mark_model_unavailable("gemini", "gemini-3.5-flash-lite", cooldown_seconds=60)
    assert tracker.model_available("gemini", "gemini-3.5-flash-lite") is False
    assert tracker.model_available("gemini", "gemini-2.5-flash") is True
    
    tracker.mark_model_healthy("gemini", "gemini-3.5-flash-lite")
    assert tracker.model_available("gemini", "gemini-3.5-flash-lite") is True
    print("[PASS] test_model_cooldown_tracking")

def test_failover_without_sleep():
    sleep_calls = []
    model_calls = []
    
    def mock_gemini(prompt, model=None, **kwargs):
        model_calls.append(model)
        if model == "model-a":
            raise RuntimeError("429 Resource has been exhausted: GenerateRequestsPerDay")
        return SimpleNamespace(text=f"SUCCESS from {model}")

    cfg = ProviderConfig(
        gemini_keys=("k1",),
        gemini_models=("model-a", "model-b"),
        groq_keys=(),
        groq_models=(),
        ollama_base_url="http://localhost:11434",
        ollama_models=(),
        grok_keys=(),
        grok_models=(),
        cooldown_seconds=60,
        retry_delay_seconds=5,
        max_retries_per_request=1,
    )
    
    mgr = ProviderManager(
        config=cfg,
        generators={"gemini": mock_gemini},
        discover_models=False,
        sleep=lambda s: sleep_calls.append(s),
    )
    
    # First call: model-a fails on daily quota, should NOT sleep 5s, should immediately try model-b
    res = mgr.generate_text("test")
    assert res == "SUCCESS from model-b"
    assert sleep_calls == [], f"Expected 0 sleep calls, got {sleep_calls}"
    assert model_calls == ["model-a", "model-b"]
    
    # Second call: model-a is in cooldown, should skip directly to model-b
    model_calls.clear()
    res2 = mgr.generate_text("test 2")
    assert res2 == "SUCCESS from model-b"
    assert model_calls == ["model-b"], f"Expected only model-b, got {model_calls}"
    print("[PASS] test_failover_without_sleep and immediate model cooldown skip")

if __name__ == "__main__":
    test_daily_quota_classification()
    test_model_cooldown_tracking()
    test_failover_without_sleep()
    print("ALL AI FAILOVER AND COOLDOWN TESTS PASSED!")
