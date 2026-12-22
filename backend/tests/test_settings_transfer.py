"""Settings export/import keeps secrets opt-in and imports jobs as drafts."""

from datetime import datetime, timedelta, timezone

import pytest

from app import alerts, automations, monitor, notifications, settings


def _init():
    alerts.init_db()
    automations.init_db()
    monitor.init_db()
    notifications.init_db()


def _automation(name="Daily report", **overrides):
    values = {
        "name": name,
        "action": "monitor_report",
        "prompt": "",
        "provider": "ollama",
        "interval_minutes": 60,
        "authorized": False,
        "enabled": False,
    }
    values.update(overrides)
    return automations.create_automation(**values)


def _rule(name="CPU busy", **overrides):
    values = {
        "name": name,
        "metric": "cpu_percent",
        "operator": ">",
        "threshold": 90,
        "duration_seconds": 300,
        "cooldown_seconds": 1800,
    }
    values.update(overrides)
    return alerts.create_rule(**values)


def test_export_omits_telegram_secrets_by_default():
    _init()
    notifications.update_settings(
        {
            "telegram_token": "123:secret",
            "telegram_chat_id": "-100123",
            "telegram_enabled": True,
            "quiet_start": "23:00",
        }
    )

    public = settings.export_settings()
    private = settings.export_settings(include_secrets=True)

    assert public["format"] == "nexus-settings"
    assert public["includes_secrets"] is False
    assert "telegram_token" not in public["notifications"]
    assert "telegram_chat_id" not in public["notifications"]
    assert public["notifications"]["quiet_start"] == "23:00"
    assert private["includes_secrets"] is True
    assert private["notifications"]["telegram_token"] == "123:secret"
    assert private["notifications"]["telegram_chat_id"] == "-100123"


def test_export_contains_thresholds_rules_and_automation_names():
    _init()
    monitor.set_thresholds({"cpu_warn": 71, "cpu_crit": 91})
    first = _automation("First job")
    second = _automation(
        "Second job", then_automation_id=first["id"], authorized=True
    )
    _rule(name="Watchdog", action="automation", automation_id=second["id"])

    data = settings.export_settings()

    assert data["monitor_thresholds"]["cpu_warn"] == 71
    assert data["monitor_thresholds"]["cpu_crit"] == 91

    exported_job = next(job for job in data["automations"] if job["name"] == "Second job")
    assert exported_job["then_automation_name"] == "First job"
    assert exported_job["authorized"] is True

    exported_rule = next(rule for rule in data["alert_rules"] if rule["name"] == "Watchdog")
    assert exported_rule["automation_name"] == "Second job"


def test_import_adds_automations_as_drafts_even_if_file_says_enabled():
    _init()
    payload = {
        "format": "nexus-settings",
        "version": 1,
        "automations": [
            {
                "id": "old-id",
                "name": "Imported report",
                "action": "chat",
                "prompt": "Line one\n\nLine two",
                "provider": "ollama",
                "interval_minutes": 30,
                "schedule_type": "interval",
                "enabled": True,
                "authorized": True,
            }
        ],
    }

    result = settings.import_settings(payload)
    jobs = automations.list_automations()

    assert result["automations_created"] == 1
    assert len(jobs) == 1
    assert jobs[0]["name"] == "Imported report"
    assert jobs[0]["authorized"] is False
    assert jobs[0]["enabled"] is False
    assert jobs[0]["next_run_at"] is None
    assert jobs[0]["prompt"] == "Line one\n\nLine two"


def test_import_never_overwrites_an_existing_automation():
    _init()
    existing = _automation("Keep me", interval_minutes=15)
    payload = {
        "format": "nexus-settings",
        "version": 1,
        "automations": [
            {
                "name": "Keep me",
                "action": "security_scan",
                "provider": "ollama",
                "interval_minutes": 5,
                "enabled": True,
                "authorized": True,
            }
        ],
    }

    result = settings.import_settings(payload)
    jobs = automations.list_automations()

    assert result["automations_created"] == 0
    assert len(jobs) == 1
    assert jobs[0]["id"] == existing["id"]
    assert jobs[0]["action"] == "monitor_report"
    assert jobs[0]["interval_minutes"] == 15
    assert any("already exists" in warning for warning in result["warnings"])


def test_import_merges_alert_rules_by_name():
    _init()
    original = _rule(threshold=90)

    result = settings.import_settings(
        {
            "format": "nexus-settings",
            "version": 1,
            "alert_rules": [
                {
                    "name": "CPU busy",
                    "metric": "cpu_percent",
                    "operator": ">",
                    "threshold": 75,
                    "duration_seconds": 60,
                    "cooldown_seconds": 600,
                    "enabled": True,
                }
            ],
        }
    )

    rules = alerts.list_rules()

    assert result["rules_created"] == 0
    assert result["rules_updated"] == 1
    assert len(rules) == 1
    assert rules[0]["id"] == original["id"]
    assert rules[0]["threshold"] == 75
    assert rules[0]["cooldown_seconds"] == 600


def test_import_downgrades_rules_that_point_at_untrusted_automations():
    _init()
    payload = {
        "format": "nexus-settings",
        "version": 1,
        "automations": [
            {
                "id": "a1",
                "name": "Draft job",
                "action": "security_scan",
                "provider": "ollama",
                "interval_minutes": 60,
            }
        ],
        "alert_rules": [
            {
                "name": "Run draft",
                "metric": "new_lan_device",
                "action": "automation",
                "automation_id": "a1",
                "automation_name": "Draft job",
                "enabled": True,
            }
        ],
    }

    result = settings.import_settings(payload)
    rule = alerts.list_rules()[0]

    assert rule["action"] == "notify"
    assert rule["automation_id"] is None
    assert any("not authorized" in warning for warning in result["warnings"])


def test_import_keeps_automation_rules_for_authorized_existing_jobs():
    _init()
    job = _automation("Trusted job", authorized=True, enabled=True)

    settings.import_settings(
        {
            "format": "nexus-settings",
            "version": 1,
            "alert_rules": [
                {
                    "name": "Run trusted",
                    "metric": "new_lan_device",
                    "action": "automation",
                    "automation_name": "Trusted job",
                    "enabled": True,
                }
            ],
        }
    )

    rule = alerts.list_rules()[0]

    assert rule["action"] == "automation"
    assert rule["automation_id"] == job["id"]


def test_import_applies_thresholds_notifications_and_secrets_only_when_asked():
    _init()
    notifications.update_settings({"telegram_token": "keep-me"})

    payload = {
        "format": "nexus-settings",
        "version": 1,
        "notifications": {
            "quiet_start": "21:30",
            "quiet_end": "06:30",
            "quiet_enabled": True,
            "telegram_token": "replace-me",
        },
        "monitor_thresholds": {
            "cpu_warn": 60,
            "cpu_crit": 80,
            "memory_warn": 70,
            "memory_crit": 90,
            "disk_warn": 80,
            "disk_crit": 95,
        },
    }

    result = settings.import_settings(payload)

    assert result["thresholds_updated"] is True
    assert monitor.get_thresholds()["cpu_warn"] == 60
    assert notifications.settings()["quiet_start"] == "21:30"
    assert notifications.settings()["telegram_token"] == "keep-me"
    assert any("ignored" in warning for warning in result["warnings"])

    settings.import_settings(payload, include_secrets=True)

    assert notifications.settings()["telegram_token"] == "replace-me"


def test_import_restores_chains_by_name():
    _init()
    payload = {
        "format": "nexus-settings",
        "version": 1,
        "automations": [
            {
                "id": "a",
                "name": "Step one",
                "action": "backup",
                "provider": "ollama",
                "interval_minutes": 60,
            },
            {
                "id": "b",
                "name": "Step two",
                "action": "backup_verify",
                "provider": "ollama",
                "interval_minutes": 60,
                "then_automation_name": "Step one",
            },
        ],
    }

    settings.import_settings(payload)
    jobs = {job["name"]: job for job in automations.list_automations()}

    assert jobs["Step two"]["then_automation_id"] == jobs["Step one"]["id"]


def test_import_skips_a_one_off_time_that_already_passed():
    _init()
    past = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="minutes")
    payload = {
        "format": "nexus-settings",
        "version": 1,
        "automations": [
            {
                "name": "Old one-off",
                "action": "monitor_report",
                "provider": "ollama",
                "schedule_type": "once",
                "run_at": past,
            }
        ],
    }

    result = settings.import_settings(payload)

    assert result["automations_created"] == 0
    assert any("already passed" in warning for warning in result["warnings"])


def test_export_and_import_preserve_cron_schedules():
    _init()
    _automation(
        "Monthly report",
        schedule_type="cron",
        cron_expression="0 9 1 * *",
    )

    exported = settings.export_settings()
    job = next(item for item in exported["automations"] if item["name"] == "Monthly report")
    assert job["cron_expression"] == "0 9 1 * *"

    result = settings.import_settings(
        {
            "format": "nexus-settings",
            "version": 1,
            "automations": [
                {
                    "name": "Imported cron",
                    "action": "monitor_report",
                    "provider": "ollama",
                    "schedule_type": "cron",
                    "cron_expression": "30 8 * * 1-5",
                }
            ],
        }
    )

    assert result["automations_created"] == 1
    imported = next(
        job for job in automations.list_automations() if job["name"] == "Imported cron"
    )
    assert imported["schedule_type"] == "cron"
    assert imported["cron_expression"] == "30 8 * * 1-5"
    assert imported["authorized"] is False


@pytest.mark.parametrize(
    "payload,message",
    [
        (None, "Choose"),
        ({}, "not a NEXUS settings"),
        ({"format": "something-else", "version": 1}, "not a NEXUS settings"),
        ({"format": "nexus-settings", "version": 0}, "valid version"),
        ({"format": "nexus-settings", "version": 99}, "newer NEXUS"),
    ],
)
def test_foreign_or_newer_files_are_rejected(payload, message):
    _init()

    with pytest.raises(ValueError, match=message):
        settings.import_settings(payload)


def test_bad_thresholds_warn_but_the_rest_imports():
    _init()
    payload = {
        "format": "nexus-settings",
        "version": 1,
        "monitor_thresholds": {"cpu_warn": 90, "cpu_crit": 50},
        "notifications": {"quiet_start": "20:00"},
    }

    result = settings.import_settings(payload)

    assert result["thresholds_updated"] is False
    assert result["notifications_updated"] == 1
    assert any("thresholds" in warning for warning in result["warnings"])
