"""Shared alert-rule engine: validation, duration, cooldown, and events."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app import alerts, automations, notifications


@pytest.fixture(autouse=True)
def alert_db():
    alerts.init_db()
    alerts._runner = None
    yield
    alerts._runner = None


def test_default_rules_cover_the_examples_once():
    alerts.ensure_defaults()
    rules = alerts.list_rules()

    assert {rule["metric"] for rule in rules} >= {
        "cpu_percent", "new_lan_device", "stop_loss_hit"
    }
    assert alerts.ensure_defaults() == 0


def test_rule_validation_and_round_trip():
    with pytest.raises(ValueError):
        alerts.create_rule("Bad", "unknown_metric")

    with pytest.raises(ValueError):
        alerts.create_rule("Bad", "cpu_percent", operator="!=")

    with pytest.raises(ValueError):
        alerts.create_rule("Bad", "cpu_percent", duration_seconds=-1)

    rule = alerts.create_rule(
        "High CPU", "cpu_percent", ">", 90, 300, cooldown_seconds=600
    )
    assert rule["module"] == "system"
    assert rule["event"] is False

    updated = alerts.update_rule(rule["id"], {"threshold": 95, "enabled": False})
    assert updated["threshold"] == 95
    assert updated["enabled"] is False

    assert alerts.delete_rule(rule["id"]) is True
    assert alerts.get_rule(rule["id"]) is None


def test_threshold_must_hold_for_duration_then_respects_cooldown():
    alerts.create_rule(
        "High CPU", "cpu_percent", ">", 90, 300, cooldown_seconds=120
    )
    start = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)

    assert alerts.evaluate({"cpu_percent": 95}, start) == []
    assert alerts.evaluate({"cpu_percent": 95}, start + timedelta(seconds=120)) == []

    fired = alerts.evaluate({"cpu_percent": 95}, start + timedelta(seconds=301))
    assert len(fired) == 1
    assert fired[0]["rule"]["metric"] == "cpu_percent"

    # Still above the threshold, but the cooldown suppresses a repeat.
    assert alerts.evaluate(
        {"cpu_percent": 99}, start + timedelta(seconds=400)
    ) == []

    # Clearing the condition resets the duration window.
    assert alerts.evaluate(
        {"cpu_percent": 20}, start + timedelta(seconds=500)
    ) == []
    assert alerts.evaluate(
        {"cpu_percent": 99}, start + timedelta(seconds=600)
    ) == []
    assert len(alerts.evaluate(
        {"cpu_percent": 99}, start + timedelta(seconds=901)
    )) == 1


def test_event_rule_dispatches_notification(monkeypatch):
    calls = []
    monkeypatch.setattr(
        notifications, "notify",
        lambda *args, **kwargs: calls.append(args) or True,
    )
    alerts.create_rule(
        "New LAN device", "new_lan_device", "event", action="notify",
        cooldown_seconds=0,
    )

    count = asyncio.run(
        alerts.fire_event("new_lan_device", "printer joined", 1)
    )

    assert count == 1
    assert calls and calls[0][0] == "Alert: New LAN device"
    assert alerts.history(5)[0]["metric"] == "new_lan_device"


def test_event_rule_can_run_an_authorized_automation():
    automations.init_db()
    job = automations.create_automation(
        name="Backup on new device",
        action="backup",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=True,
        enabled=False,
    )
    seen = []

    async def runner(automation_id):
        seen.append(automation_id)
        return "ok"

    alerts.set_automation_runner(runner)
    alerts.create_rule(
        "New device backup", "new_lan_device", "event",
        action="automation", automation_id=job["id"], cooldown_seconds=0,
    )

    count = asyncio.run(alerts.fire_event("new_lan_device", "joined", 1))

    assert count == 1
    assert seen == [job["id"]]


def test_event_rule_rejects_an_unauthorized_automation():
    automations.init_db()
    job = automations.create_automation(
        name="Draft backup",
        action="backup",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=False,
        enabled=False,
    )

    with pytest.raises(ValueError):
        alerts.create_rule(
            "Draft rule", "stop_loss_hit", "event",
            action="automation", automation_id=job["id"],
        )
