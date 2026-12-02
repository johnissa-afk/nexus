"""Schedule parsing and automation validation."""

from datetime import datetime, timezone

import pytest

from app import automations


def test_time_schedule_normalizes_days():
    kind, time_of_day, days, run_at = automations.normalize_schedule(
        "time", "08:30", [5, 1, 1, 3]
    )

    assert kind == "time"
    assert time_of_day == "08:30"
    assert days == "1,3,5"
    assert run_at is None


def test_time_schedule_rejects_bad_values():
    with pytest.raises(ValueError):
        automations.normalize_schedule("time", "8:30", "1")

    with pytest.raises(ValueError):
        automations.normalize_schedule("time", "24:00", "1")

    with pytest.raises(ValueError):
        automations.normalize_schedule("time", "09:00", "")

    with pytest.raises(ValueError):
        automations.normalize_schedule("time", "09:00", "7")


def test_once_schedule_requires_a_future_time():
    with pytest.raises(ValueError):
        automations.normalize_schedule("once", None, None, None)

    with pytest.raises(ValueError):
        automations.normalize_schedule(
            "once", None, None, "2020-01-01T00:00"
        )

    kind, _, _, run_at = automations.normalize_schedule(
        "once", None, None, "2999-01-01T00:00"
    )

    assert kind == "once"
    assert run_at is not None


def test_compute_next_run_honours_weekday_and_time():
    after = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)  # Wednesday
    item = {
        "schedule_type": "time",
        "time_of_day": "09:15",
        "days_of_week": "0",  # Monday
    }

    next_run = datetime.fromisoformat(automations.compute_next_run(item, after))
    local = next_run.astimezone()

    assert local.weekday() == 0
    assert (local.hour, local.minute) == (9, 15)
    assert next_run > after


def test_compute_next_run_interval():
    after = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    item = {"schedule_type": "interval", "interval_minutes": 90}

    next_run = datetime.fromisoformat(automations.compute_next_run(item, after))

    assert next_run == datetime(2026, 12, 2, 13, 30, tzinfo=timezone.utc)


def test_action_specific_fields_are_required():
    with pytest.raises(ValueError):
        automations._validate_action_fields("chat", "   ", "")

    with pytest.raises(ValueError):
        automations._validate_action_fields("qa_scan", "", "  ")

    automations._validate_action_fields("qa_scan", "", "https://example.com")
    automations._validate_action_fields("backup", "", "")


def test_only_allowlisted_actions_are_accepted():
    assert "security_scan" in automations.ALLOWED_ACTIONS
    assert "backup" in automations.ALLOWED_ACTIONS
    assert "shell" not in automations.ALLOWED_ACTIONS

    with pytest.raises(ValueError):
        automations.create_automation(
            name="Bad job",
            action="shell",
            prompt="rm -rf /",
            provider="ollama",
            interval_minutes=60,
            authorized=True,
            enabled=True,
        )
