"""Provider error classification and the Ollama fallback path."""

import asyncio
from pathlib import Path

import httpx

from app import main, providers


class ProviderError(Exception):
    def __init__(self, status, message, code=""):
        self.status_code = status
        self.body = {"error": {"message": message, "code": code}}
        super().__init__(message)


def kind(exc):
    return providers.classify_error(exc)["kind"]


def test_gemini_model_default_matches_env_example(monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    default = providers._config()["gemini_model"]

    assert default == main.GEMINI_MODEL

    example = (Path(__file__).resolve().parents[1] / ".env.example").read_text(
        encoding="utf-8"
    )
    assert f"GEMINI_MODEL={default}" in example


def test_quota_is_not_confused_with_rate_limiting():
    quota = ProviderError(
        429,
        "You exceeded your current quota, please check your plan and billing details.",
        "insufficient_quota",
    )
    throttle = ProviderError(429, "Rate limit reached for requests.", "rate_limit_exceeded")

    assert kind(quota) == "quota"
    assert kind(throttle) == "rate_limit"


def test_auth_config_and_model_errors():
    assert kind(ProviderError(401, "Invalid API key")) == "auth"
    assert kind(ProviderError(403, "Forbidden")) == "auth"
    assert kind(ProviderError(404, "The model does not exist")) == "model"
    assert kind(ProviderError(400, "model not found")) == "model"
    assert kind(RuntimeError("OpenAI API key is missing.")) == "config"


def test_network_errors():
    assert kind(httpx.ConnectError("connection refused")) == "network"
    assert kind(TimeoutError("timed out")) == "network"


def test_fallback_uses_ollama_when_a_cloud_provider_fails(monkeypatch):
    async def fake_reply(provider, messages):
        if provider == "openai":
            raise ProviderError(
                429,
                "You exceeded your current quota.",
                "insufficient_quota",
            )
        return "local answer", "llama3.2"

    monkeypatch.setattr(main, "_provider_reply", fake_reply)
    monkeypatch.setattr(providers, "FALLBACK_ENABLED", True)

    text, model, used, notice = asyncio.run(
        main._reply_with_fallback("openai", [{"role": "user", "content": "hi"}])
    )

    assert text == "local answer"
    assert model == "llama3.2"
    assert used == "ollama"
    assert "Quota exhausted" in notice


def test_fallback_can_be_disabled(monkeypatch):
    async def fake_reply(provider, messages):
        raise ProviderError(401, "Invalid API key")

    monkeypatch.setattr(main, "_provider_reply", fake_reply)
    monkeypatch.setattr(providers, "FALLBACK_ENABLED", False)

    try:
        asyncio.run(main._reply_with_fallback("openai", []))
    except main.ProviderFailure as failure:
        assert failure.info["kind"] == "auth"
    else:
        raise AssertionError("Expected ProviderFailure")
