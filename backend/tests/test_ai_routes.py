"""AI status, probe, and chat routes live in their own router and stay mounted."""

import asyncio

import httpx

from app import automations, db, main
from app.routers import ai as ai_routes

AI_PATHS = {
    ("GET", "/api/ai/status"),
    ("POST", "/api/ai/probe"),
    ("POST", "/api/ai/chat"),
}


def _router():
    async def status_payload(force=False):
        return {}

    async def reply_with_fallback(provider, messages):
        return "", "", provider, None

    async def system_prompt_with_context():
        return "", False

    async def execute_action(preview):
        return {}

    return ai_routes.create_router(
        status_payload,
        reply_with_fallback,
        system_prompt_with_context,
        execute_action,
        history_limit=20,
    )


def test_ai_router_owns_ai_endpoints():
    owned = {
        (method, route.path)
        for route in _router().routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == AI_PATHS


def test_app_mounts_ai_routes():
    paths = main.app.openapi()["paths"]

    for method, path in AI_PATHS:
        assert method.lower() in paths[path]


def test_ai_status_and_probe_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    calls = []

    async def fake_health(force=False):
        calls.append(force)
        return {
            "providers": {
                "openai": {"ok": True},
                "gemini": {"ok": False},
                "ollama": {"ok": True},
            },
            "checked_at": "2026-12-17T00:00:00+00:00",
            "stale": False,
            "fallback_enabled": True,
        }

    monkeypatch.setattr(main.providers, "health", fake_health)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            status = await client.get("/api/ai/status")
            probe = await client.post("/api/ai/probe")
            return status, probe

    status, probe = asyncio.run(scenario())

    assert status.status_code == 200
    assert probe.status_code == 200
    assert calls == [False, True]

    for response in (status, probe):
        body = response.json()
        assert body["openai_ready"] is True
        assert body["gemini_ready"] is False
        assert body["ollama_ready"] is True
        assert body["providers"]["openai"] == {"ok": True}
        assert body["checked_at"] == "2026-12-17T00:00:00+00:00"
        assert body["stale"] is False
        assert body["fallback_enabled"] is True
        assert "live_context_enabled" in body


def test_ai_chat_route_persists_exchange_and_returns_reply(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    db.init_db()
    automations.init_db()

    async def prompt():
        return "system prompt", True

    async def reply(provider, messages):
        assert messages[0] == {"role": "system", "content": "system prompt"}
        assert messages[-1] == {"role": "user", "content": "hello there"}
        return "general kenobi", "llama3.2", "ollama", None

    monkeypatch.setattr(main, "_system_prompt_with_context", prompt)
    monkeypatch.setattr(main, "_reply_with_fallback", reply)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            answered = await client.post(
                "/api/ai/chat",
                json={"provider": "ollama", "message": "hello there"},
            )
            blank = await client.post(
                "/api/ai/chat",
                json={"provider": "ollama", "message": "   "},
            )
            missing = await client.post(
                "/api/ai/chat",
                json={
                    "provider": "ollama",
                    "message": "hi",
                    "conversation_id": "missing",
                },
            )
            return answered, blank, missing

    answered, blank, missing = asyncio.run(scenario())

    assert answered.status_code == 200
    body = answered.json()
    assert body["reply"] == "general kenobi"
    assert body["provider"] == "ollama"
    assert body["requested_provider"] == "ollama"
    assert body["model"] == "llama3.2"
    assert body["context"] is True
    assert body["fallback"] is False
    assert body["action_result"] is None
    assert body["suggested_actions"] == []

    saved = db.get_conversation(body["conversation_id"])
    assert saved["title"] == "hello there"
    assert [message["content"] for message in saved["messages"]] == [
        "hello there",
        "general kenobi",
    ]

    assert blank.status_code == 400
    assert blank.json()["detail"] == "Message cannot be empty."
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Conversation not found."
