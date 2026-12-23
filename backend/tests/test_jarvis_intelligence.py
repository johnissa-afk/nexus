"""JARVIS intelligence layer: registry, execution memory, and cached context."""

import asyncio

import httpx
import pytest

from app import automations, db, jarvis, main
from app.jarvis import actions, context, execution, memory, registry


def sample_data():
    return {
        "security": {"open_total": 2, "high": 0, "medium": 1, "low": 1},
        "automation": {"automations": 1, "enabled": 1, "runs": 0},
        "trading": {"mode": "sim", "kill_engaged": False},
        "qa": {},
    }


def test_registry_declares_risk_and_module_for_every_action():
    assert set(registry.keys()) == {
        "security_scan", "qa_scan", "backup", "backup_verify", "monitor_report",
    }

    for key, spec in registry.FIXED_ACTIONS.items():
        assert spec["module"]
        assert spec["risk"] in {
            registry.RISK_READ,
            registry.RISK_NETWORK,
            registry.RISK_WRITE,
            registry.RISK_AUTOMATION,
        }
        assert spec["confirm"] == spec["confirm"].upper()
        assert key in registry.FIXED_ACTIONS

    preview = actions.preview("backup")
    assert preview["risk"] == registry.RISK_WRITE
    assert preview["module"] == "system"


def test_confirmed_action_is_recorded_in_decision_memory():
    db.init_db()

    notifications = []

    async def handler(preview):
        return "Backup verified: nexus-test.db (ok, restore test ok)."

    result = asyncio.run(
        execution.execute(
            {
                "action": "backup_verify",
                "title": "Verify the newest backup",
                "module": "system",
                "automation_id": None,
            },
            handlers={"backup_verify": handler},
            notify=lambda *args: notifications.append(args),
        )
    )

    assert result["action"] == "backup_verify"
    assert result["module"] == "system"
    assert notifications == [(
        "JARVIS action: Verify the newest backup",
        "Backup verified: nexus-test.db (ok, restore test ok).",
        "system",
    )]

    recent = memory.recent_decisions(5)
    assert recent[0]["action"] == "backup_verify"
    assert recent[0]["title"] == "Verify the newest backup"
    assert "Backup verified" in recent[0]["output"]


def test_execution_rejects_unknown_actions_and_records_nothing():
    db.init_db()
    before = len(memory.recent_decisions(20))

    with pytest.raises(execution.UnknownActionError):
        asyncio.run(
            execution.execute(
                {"action": "shell", "title": "Shell", "module": "system"},
                handlers={},
            )
        )

    assert len(memory.recent_decisions(20)) == before


def test_execution_survives_unavailable_memory_writer(monkeypatch):
    async def handler(preview):
        return "Scan complete."

    def explode(**kwargs):
        raise RuntimeError("database locked")

    monkeypatch.setattr(memory, "record_decision", explode)
    seen = []
    result = asyncio.run(
        execution.execute(
            {"action": "security_scan", "title": "Scan", "module": "security"},
            handlers={"security_scan": handler},
            notify=lambda *args: seen.append(args),
        )
    )

    assert result["output"] == "Scan complete."
    assert seen


def test_recent_decisions_appear_in_live_context_as_history():
    decisions = [{
        "action": "monitor_report",
        "title": "Generate a system report",
        "module": "system",
        "output": "CPU 12% / memory 44%",
        "created_at": "2026-12-23T10:00:00+00:00",
    }]

    text = context.format_live_context(sample_data(), None, decisions)

    assert "Recent confirmed JARVIS actions" in text
    assert "Generate a system report" in text
    assert "[monitor_report, system]" in text
    assert "CPU 12% / memory 44%" in text
    assert "not a request to repeat them" in text


def test_live_context_cache_builds_once_then_reuses_and_invalidates():
    calls = {"data": 0, "snapshot": 0, "decisions": 0}

    async def load_data():
        calls["data"] += 1
        return sample_data()

    async def load_snapshot():
        calls["snapshot"] += 1
        return None

    async def load_decisions():
        calls["decisions"] += 1
        return []

    cache = context.LiveContextCache(
        load_data=load_data,
        load_snapshot=load_snapshot,
        load_decisions=load_decisions,
        ttl_seconds=60,
    )

    async def scenario():
        first = await cache.text()
        second = await cache.text()
        cache.invalidate()
        third = await cache.text()
        return first, second, third

    first, second, third = asyncio.run(scenario())

    assert first == second == third
    assert calls == {"data": 2, "snapshot": 2, "decisions": 2}
    assert cache.builds == 2
    assert cache.hits == 1


def test_live_context_cache_survives_snapshot_and_memory_failures():
    async def load_data():
        return sample_data()

    async def bad_snapshot():
        raise RuntimeError("psutil unavailable")

    async def bad_decisions():
        raise RuntimeError("database locked")

    cache = context.LiveContextCache(
        load_data=load_data,
        load_snapshot=bad_snapshot,
        load_decisions=bad_decisions,
        ttl_seconds=60,
    )
    text = asyncio.run(cache.text())

    assert "Live NEXUS snapshot" in text
    assert "Security: open findings = 2" in text


def test_chat_returns_timing_breakdown(monkeypatch):
    db.init_db()
    automations.init_db()
    monkeypatch.setattr(main.auth, "ENABLED", False)

    async def prompt():
        return "system prompt", True

    async def reply(provider, messages):
        return "hello", "test-model", "ollama", None

    monkeypatch.setattr(main, "_system_prompt_with_context", prompt)
    monkeypatch.setattr(main, "_reply_with_fallback", reply)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.post(
                "/api/ai/chat",
                json={"provider": "ollama", "message": "status?"},
            )

    response = asyncio.run(scenario())

    assert response.status_code == 200
    timing = response.json()["timings_ms"]
    assert set(timing) == {"context", "reply", "total"}
    assert all(isinstance(value, (int, float)) and value >= 0 for value in timing.values())
    assert timing["total"] >= timing["reply"]


def test_package_exports_the_expected_modules():
    assert jarvis.__all__ == [
        "actions", "context", "execution", "intent", "memory", "registry",
    ]
