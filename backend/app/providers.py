"""Truthful AI provider health and error classification.

The /api/ai/status endpoint used to report a provider as healthy when it was
merely configured. This module performs a tiny, cheap request per provider,
classifies failures (missing key, bad key, exhausted quota, rate limit,
network, missing model), and caches the result so page loads stay fast.

Probes are read-only with respect to local data. OpenAI and Gemini probes send
a one-word prompt with a small output cap; Ollama only reads its model list.
"""

import asyncio
import os
import time
from datetime import datetime, timezone

import httpx
from openai import AsyncOpenAI

LABELS = {"openai": "OpenAI", "gemini": "Gemini", "ollama": "Ollama"}
PROVIDERS = ("openai", "gemini", "ollama")
CACHE_TTL_SECONDS = max(30, int(os.getenv("AI_HEALTH_TTL_SECONDS", "300")))
PROBE_TIMEOUT_SECONDS = max(3, int(os.getenv("AI_PROBE_TIMEOUT_SECONDS", "10")))
FALLBACK_ENABLED = os.getenv(
    "AI_FALLBACK_ENABLED", "true"
).strip().lower() not in {"0", "false", "no", "off"}


class ProviderFailure(Exception):
    def __init__(self, provider: str, info: dict):
        self.provider = provider
        self.info = info
        super().__init__(info.get("detail") or info.get("title") or "Provider failed.")


_cache: dict | None = None
_cache_at = 0.0
_lock = asyncio.Lock()
_refresh_task: asyncio.Task | None = None

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
def _config() -> dict:
    return {
        "openai_key": os.getenv("OPENAI_API_KEY", "").strip(),
        "openai_model": os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
        "gemini_key": os.getenv("GEMINI_API_KEY", "").strip(),
        "gemini_model": os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL),
        "gemini_base_url": os.getenv(
            "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
        ).rstrip("/"),
        "ollama_base_url": os.getenv(
            "OLLAMA_BASE_URL", "http://localhost:11434"
        ).rstrip("/"),
        "ollama_model": os.getenv("OLLAMA_MODEL", "llama3.2"),
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _classify_error(exc: Exception) -> dict:
    """Turn a provider exception into a stable kind and a short explanation."""
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    text = f"{type(exc).__name__}: {exc}"
    body = getattr(exc, "body", None)
    code = ""

    if isinstance(body, dict):
        inner = body.get("error") if isinstance(body.get("error"), dict) else body
        code = str(inner.get("code") or inner.get("status") or "")
        text += f" {inner.get('message') or ''}"

    haystack = f"{text} {code}".lower()

    if "key is missing" in haystack or "not configured" in haystack:
        return {"kind": "config", "title": "Not configured",
                "detail": "No API key is set in backend/.env for this engine."}

    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout,
                        httpx.ReadTimeout, httpx.NetworkError, TimeoutError)):
        return {"kind": "network", "title": "Cannot reach provider",
                "detail": "The provider did not respond. Check the connection or local service."}

    if status == 429:
        if any(word in haystack for word in
               ("insufficient_quota", "quota", "billing", "credit")):
            return {"kind": "quota", "title": "Quota exhausted",
                    "detail": "The key is valid but has no remaining quota or billing is inactive."}
        return {"kind": "rate_limit", "title": "Rate limited",
                "detail": "The provider is throttling requests. Try again shortly."}

    if status in (401, 403):
        return {"kind": "auth", "title": "Key rejected",
                "detail": "The provider rejected the API key. Replace it in backend/.env."}

    if status == 404 or (status == 400 and "model" in haystack):
        return {"kind": "model", "title": "Model unavailable",
                "detail": "The configured model is not available to this key."}

    if any(word in type(exc).__name__.lower() for word in ("timeout", "connection")):
        return {"kind": "network", "title": "Cannot reach provider",
                "detail": "The provider did not respond in time."}

    return {"kind": "unknown", "title": "Request failed",
            "detail": text.strip()[:240] or "The provider returned an unexpected error."}


def _result(provider: str, *, ok: bool, status: str, kind: str, detail: str,
            model: str, latency_ms: int | None = None) -> dict:
    return {
        "provider": provider,
        "label": LABELS[provider],
        "ok": ok,
        "status": status,
        "kind": kind,
        "detail": detail,
        "model": model,
        "latency_ms": latency_ms,
        "checked_at": _now(),
    }


async def _probe_openai(config: dict) -> dict:
    model = config["openai_model"]

    if not config["openai_key"]:
        return _result("openai", ok=False, status="unconfigured", kind="config",
                       detail="No API key is set in backend/.env.", model=model)

    started = time.perf_counter()

    try:
        client = AsyncOpenAI(
            api_key=config["openai_key"],
            timeout=PROBE_TIMEOUT_SECONDS,
            max_retries=0,
        )
        await client.responses.create(
            model=model,
            input="ping",
            max_output_tokens=16,
        )
        elapsed = int((time.perf_counter() - started) * 1000)
        return _result("openai", ok=True, status="ready", kind="ok",
                       detail="Key accepted and quota available.",
                       model=model, latency_ms=elapsed)
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        info = _classify_error(exc)
        return _result("openai", ok=False, status="unavailable",
                       kind=info["kind"], detail=info["detail"],
                       model=model, latency_ms=elapsed)


async def _probe_gemini(config: dict) -> dict:
    model = config["gemini_model"]

    if not config["gemini_key"]:
        return _result("gemini", ok=False, status="unconfigured", kind="config",
                       detail="No API key is set in backend/.env.", model=model)

    started = time.perf_counter()

    try:
        client = AsyncOpenAI(
            api_key=config["gemini_key"],
            base_url=f"{config['gemini_base_url']}/openai/",
            timeout=PROBE_TIMEOUT_SECONDS,
            max_retries=0,
        )
        await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=8,
        )
        elapsed = int((time.perf_counter() - started) * 1000)
        return _result("gemini", ok=True, status="ready", kind="ok",
                       detail="Key accepted and model reachable.",
                       model=model, latency_ms=elapsed)
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        info = _classify_error(exc)
        return _result("gemini", ok=False, status="unavailable",
                       kind=info["kind"], detail=info["detail"],
                       model=model, latency_ms=elapsed)


async def _probe_ollama(config: dict) -> dict:
    model = config["ollama_model"]
    started = time.perf_counter()

    try:
        async with httpx.AsyncClient(timeout=min(4.0, PROBE_TIMEOUT_SECONDS)) as client:
            response = await client.get(f"{config['ollama_base_url']}/api/tags")
            response.raise_for_status()
            names = [
                str(item.get("name") or item.get("model") or "")
                for item in (response.json().get("models") or [])
            ]
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        info = _classify_error(exc)
        return _result("ollama", ok=False, status="unavailable",
                       kind=info["kind"], detail=info["detail"],
                       model=model, latency_ms=elapsed)

    elapsed = int((time.perf_counter() - started) * 1000)
    found = any(name == model or name.startswith(f"{model}:") for name in names)

    if not found:
        return _result("ollama", ok=False, status="degraded", kind="model",
                       detail=f"Ollama is running but {model} is not pulled.",
                       model=model, latency_ms=elapsed)

    return _result("ollama", ok=True, status="ready", kind="ok",
                   detail="Local model ready.", model=model, latency_ms=elapsed)


async def _refresh() -> dict:
    global _cache, _cache_at

    async with _lock:
        config = _config()
        results = await asyncio.gather(
            _probe_openai(config),
            _probe_gemini(config),
            _probe_ollama(config),
        )
        payload = {
            "providers": {item["provider"]: item for item in results},
            "checked_at": _now(),
            "stale": False,
            "ttl_seconds": CACHE_TTL_SECONDS,
            "fallback_enabled": FALLBACK_ENABLED,
        }
        _cache = payload
        _cache_at = time.monotonic()
        return payload


def _payload(stale: bool = False) -> dict:
    if _cache is None:
        return {"providers": {}, "checked_at": None, "stale": True,
                "ttl_seconds": CACHE_TTL_SECONDS,
                "fallback_enabled": FALLBACK_ENABLED}
    return {**_cache, "stale": stale}


# Public alias used by main.py when a chat request fails.
classify_error = _classify_error


def _schedule_refresh() -> None:
    global _refresh_task

    if _refresh_task is None or _refresh_task.done():
        _refresh_task = asyncio.create_task(_refresh())


async def health(force: bool = False) -> dict:
    """Cached provider health. Never blocks a page load on a stale refresh."""
    if not force and _cache is not None:
        age = time.monotonic() - _cache_at

        if age < CACHE_TTL_SECONDS:
            return _payload()

        _schedule_refresh()
        return _payload(stale=True)

    if not force:
        # First call: wait for the initial probe so the UI has real data.
        if _cache is None:
            return await _refresh()

        _schedule_refresh()
        return _payload(stale=True)

    return await _refresh()


def prewarm() -> None:
    """Start a background probe at startup without delaying the server."""
    try:
        _schedule_refresh()
    except RuntimeError:
        pass


def cancel() -> None:
    """Stop an in-flight probe at shutdown."""
    global _refresh_task

    if _refresh_task is not None and not _refresh_task.done():
        _refresh_task.cancel()

    _refresh_task = None
