"""Configurable System Monitor thresholds persist and drive alerts."""

from types import SimpleNamespace

import pytest

from app import monitor


def test_thresholds_seed_from_defaults():
    monitor.init_db()

    values = monitor.get_thresholds()

    assert set(values) == set(monitor.THRESHOLD_FIELDS)
    assert values["cpu_warn"] < values["cpu_crit"]


def test_thresholds_round_trip_and_migrate_once():
    monitor.init_db()
    monitor.init_db()

    saved = monitor.set_thresholds(
        {
            "cpu_warn": 70,
            "cpu_crit": 90,
            "memory_warn": 65,
            "memory_crit": 85,
            "disk_warn": 60,
            "disk_crit": 80,
        }
    )

    assert saved["cpu_warn"] == 70
    assert monitor.get_thresholds() == saved


def test_thresholds_reject_wrong_order():
    monitor.init_db()

    with pytest.raises(ValueError):
        monitor.set_thresholds({"cpu_warn": 96, "cpu_crit": 90})

    with pytest.raises(ValueError):
        monitor.set_thresholds({"disk_warn": 90, "disk_crit": 90})


def test_alerts_follow_saved_thresholds():
    monitor.init_db()
    monitor.set_thresholds(
        {
            "cpu_warn": 30,
            "cpu_crit": 90,
            "memory_warn": 30,
            "memory_crit": 90,
            "disk_warn": 30,
            "disk_crit": 90,
        }
    )

    memory = SimpleNamespace(percent=35)
    disks = [{"device": "C:", "percent": 35, "free": 10 * 1024 * 1024}]

    alerts = monitor._alerts(35, memory, disks)

    assert [alert["level"] for alert in alerts] == ["warning", "warning", "warning"]

    monitor.set_thresholds(
        {
            "cpu_warn": 80, "cpu_crit": 95,
            "memory_warn": 80, "memory_crit": 95,
            "disk_warn": 80, "disk_crit": 95,
        }
    )
    assert monitor._alerts(35, memory, disks) == []
