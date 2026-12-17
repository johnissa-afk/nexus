"""Allowlisted JARVIS actions require preview plus an exact typed phrase."""

import asyncio

import httpx
import pytest

from app import automations, db, jarvis_actions, main


def _authorized_job():
    automations.init_db()
    return automations.create_automation(
        name="Nightly backup",
        action="backup",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=True,
        enabled=False,
    )


def test_actions_list_only_includes_authorized_jobs():
    job = _authorized_job()
    automations.create_automation(
        name="Draft",
        action="backup",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=False,
        enabled=False,
    )

    listing = jarvis_actions.list_actions()
    automation_ids = {
        item.get("automation_id") for item in listing["actions"]
        if item["action"] == "automation"
    }

    assert automation_ids == {job["id"]}
    assert {"security_scan", "qa_scan", "backup_verify", "monitor_report"} <= {
        item["action"] for item in listing["actions"]
    }


def test_preview_exposes_the_confirmation_phrase():
    job = _authorized_job()

    preview = jarvis_actions.preview("automation", job["id"])
    assert preview["confirm"] == "RUN"
    assert preview["title"] == "Nightly backup"

    assert jarvis_actions.confirmed(preview, "run") is True
    assert jarvis_actions.confirmed(preview, "RUN NOW") is False
    assert jarvis_actions.confirmed(preview, "") is False

    with pytest.raises(ValueError):
        jarvis_actions.preview("qa_scan", target="")
    with pytest.raises(ValueError):
        jarvis_actions.preview("shell")


def test_chat_suggestions_are_explicit_and_conservative():
    job = _authorized_job()

    suggestions = jarvis_actions.suggestions("Please run Nightly backup now")
    assert any(
        item["action"] == "automation" and item["automation_id"] == job["id"]
        for item in suggestions
    )

    assert any(
        item["action"] == "security_scan"
        for item in jarvis_actions.suggestions("scan the network for new devices")
    )
    assert jarvis_actions.suggestions("what is a network?") == []


def test_execute_requires_the_exact_confirmation(monkeypatch):
    job = _authorized_job()
    monkeypatch.setattr(main.auth, "ENABLED", False)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.post(
                "/api/jarvis/execute",
                json={
                    "action": "automation",
                    "automation_id": job["id"],
                    "confirm": "yes",
                },
            )

    response = asyncio.run(scenario())

    assert response.status_code == 400
    assert "RUN" in response.json()["detail"]


def test_confirmed_backup_action_runs_and_returns_output(monkeypatch):
    _authorized_job()
    db.init_db()
    db.backup_database(db.BACKUP_DIR / "nexus-jarvis-0001.db")
    monkeypatch.setattr(main.notifications, "notify", lambda *a, **k: True)
    preview = jarvis_actions.preview("backup_verify")

    result = asyncio.run(main._execute_jarvis_action(preview))

    assert result["action"] == "backup_verify"
    assert "Backup verified" in result["output"]


def test_chat_shows_confirmed_action_result_when_the_model_is_down(monkeypatch):
    _authorized_job()
    db.init_db()
    db.backup_database(db.BACKUP_DIR / "nexus-jarvis-0002.db")
    monkeypatch.setattr(main.auth, "ENABLED", False)
    monkeypatch.setattr(main.notifications, "notify", lambda *a, **k: True)

    async def prompt():
        return "system prompt", False

    async def offline(provider, messages):
        raise main.ProviderFailure(
            "openai", {"kind": "network", "detail": "provider offline"}
        )

    monkeypatch.setattr(main, "_system_prompt_with_context", prompt)
    monkeypatch.setattr(main, "_reply_with_fallback", offline)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.post(
                "/api/ai/chat",
                json={
                    "provider": "openai",
                    "message": "please verify the newest backup",
                    "action": "backup_verify",
                    "confirm": "VERIFY",
                },
            )

    response = asyncio.run(scenario())

    assert response.status_code == 200
    result = response.json()
    assert result["action_result"]["action"] == "backup_verify"
    assert "Backup verified" in result["reply"]
    assert result["model"] == "nexus-action"
    assert result["suggested_actions"] == []

