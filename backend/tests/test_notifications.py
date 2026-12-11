"""Notification settings, quiet hours, suppression, and history."""

import subprocess
from datetime import datetime

import pytest

from app import notifications


@pytest.fixture(autouse=True)
def notification_db():
    notifications.init_db()
    # Keep tests away from the real Windows toast shell.
    notifications._powershell = lambda: "powershell.exe"
    notifications._recent.clear()
    yield
    notifications._recent.clear()


def test_settings_round_trip_and_validation():
    updated = notifications.update_settings({
        "master": True,
        "trading": False,
        "quiet_enabled": True,
        "quiet_start": "21:30",
        "quiet_end": "06:15",
    })

    assert updated["trading"] is False
    assert updated["quiet_enabled"] is True
    assert updated["quiet_start"] == "21:30"
    assert updated["quiet_end"] == "06:15"

    with pytest.raises(ValueError):
        notifications.update_settings({"quiet_start": "9pm"})


def test_quiet_hours_overnight_and_daytime():
    config = {
        "quiet_enabled": True,
        "quiet_start": "22:00",
        "quiet_end": "07:00",
    }

    assert notifications.in_quiet_hours(config, datetime(2026, 12, 2, 23, 0))
    assert notifications.in_quiet_hours(config, datetime(2026, 12, 2, 3, 0))
    assert not notifications.in_quiet_hours(config, datetime(2026, 12, 2, 12, 0))

    daytime = {**config, "quiet_start": "09:00", "quiet_end": "17:00"}
    assert notifications.in_quiet_hours(daytime, datetime(2026, 12, 2, 12, 0))
    assert not notifications.in_quiet_hours(daytime, datetime(2026, 12, 2, 18, 0))
    assert not notifications.in_quiet_hours(
        {**config, "quiet_enabled": False}, datetime(2026, 12, 2, 23, 0)
    )


def test_disabled_module_is_logged_not_delivered(monkeypatch):
    notifications.update_settings({"master": True, "trading": False})

    def fail_run(*args, **kwargs):
        raise AssertionError("PowerShell should not run")

    monkeypatch.setattr(subprocess, "run", fail_run)

    assert notifications.notify("Order filled", "AAPL buy", "trading") is False

    entries = notifications.history()
    assert entries[0]["reason"] == "disabled"
    assert entries[0]["delivered"] is False
    assert entries[0]["module"] == "trading"


def test_quiet_hours_suppress_and_log(monkeypatch):
    notifications.update_settings({
        "master": True,
        "system": True,
        "quiet_enabled": True,
        "quiet_start": "00:00",
        "quiet_end": "23:59",
    })

    def fail_run(*args, **kwargs):
        raise AssertionError("PowerShell should not run")

    monkeypatch.setattr(subprocess, "run", fail_run)

    assert notifications.notify("Security scan", "review needed", "security") is False
    assert notifications.history()[0]["reason"] == "quiet_hours"


def test_force_bypasses_switches_and_duplicates(monkeypatch):
    notifications.update_settings({"master": False, "system": False})
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert notifications.notify("Test", "hello", "system", force=True)
    assert notifications.notify("Test", "hello", "system", force=True)
    assert len(calls) == 2
    assert notifications.history()[0]["reason"] == "delivered"


def test_duplicate_toasts_are_not_recorded_twice(monkeypatch):
    notifications.update_settings({"master": True, "security": True})
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert notifications.notify("Scan", "same body", "security")
    assert notifications.notify("Scan", "same body", "security") is False
    assert len(calls) == 1
    assert len(notifications.history()) == 1


def test_first_toast_just_after_boot_is_not_a_duplicate(monkeypatch):
    notifications.update_settings({"master": True, "security": True})
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    # time.monotonic() is a few seconds past zero on a freshly booted machine.
    # The first toast must still be delivered, not treated as a repeat.
    monkeypatch.setattr(notifications.time, "monotonic", lambda: 5.0)

    assert notifications.notify("Boot", "first alert", "security")
    assert len(calls) == 1
    assert notifications.history()[0]["reason"] == "delivered"


def test_telegram_settings_round_trip_and_ready():
    updated = notifications.update_settings({
        "telegram_enabled": True,
        "telegram_token": " 123456:ABC-DEF ",
        "telegram_chat_id": " 987654321 ",
    })

    assert updated["telegram_enabled"] is True
    assert updated["telegram_token"] == "123456:ABC-DEF"
    assert updated["telegram_chat_id"] == "987654321"
    assert updated["telegram_ready"] is True


class _TelegramResponse:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload
        self.content = b"{}"

    def json(self):
        return self._payload


def test_send_telegram_success_and_failure(monkeypatch):
    monkeypatch.setattr(
        notifications.httpx,
        "post",
        lambda *args, **kwargs: _TelegramResponse(200, {"ok": True}),
    )
    assert notifications._send_telegram("1:a", "42", "Title", "Body") is True

    monkeypatch.setattr(
        notifications.httpx,
        "post",
        lambda *args, **kwargs: _TelegramResponse(
            400, {"ok": False, "description": "Bad Request"}
        ),
    )
    assert notifications._send_telegram("1:a", "42", "Title", "Body") is False
    assert notifications._send_telegram("", "42", "Title", "Body") is False


def test_telegram_delivers_when_desktop_is_unavailable(monkeypatch):
    notifications.update_settings({
        "master": True,
        "system": True,
        "telegram_enabled": True,
        "telegram_token": "1:a",
        "telegram_chat_id": "42",
    })
    monkeypatch.setattr(notifications, "_powershell", lambda: None)

    sent = []
    monkeypatch.setattr(
        notifications,
        "_send_telegram",
        lambda *args: sent.append(args) or True,
    )

    assert notifications.notify("Telegram", "delivered", "system") is True
    assert len(sent) == 1
    assert notifications.history()[0]["reason"] == "delivered"
    assert notifications.history()[0]["channels"] == "telegram"


def test_telegram_test_channel_skips_desktop(monkeypatch):
    notifications.update_settings({
        "master": True,
        "system": True,
        "telegram_enabled": True,
        "telegram_token": "1:a",
        "telegram_chat_id": "42",
    })

    def fail_run(*args, **kwargs):
        raise AssertionError("PowerShell should not run for a Telegram-only test")

    monkeypatch.setattr(subprocess, "run", fail_run)
    monkeypatch.setattr(notifications, "_send_telegram", lambda *args: True)

    assert notifications.notify(
        "Telegram test", "only telegram", "system", force=True, channel="telegram"
    ) is True


def test_history_can_be_cleared(monkeypatch):
    notifications.update_settings({"master": True})

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(args=args, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    notifications.notify("One", "first", "system")
    notifications.notify("Two", "second", "system")
    assert len(notifications.history()) == 2

    assert notifications.clear_history() == 2
    assert notifications.history() == []
