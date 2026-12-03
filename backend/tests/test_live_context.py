"""JARVIS live-context prompt formatting."""

import asyncio

from app import main


def sample_data():
    return {
        "security": {
            "open_total": 15,
            "high": 1,
            "medium": 4,
            "low": 10,
            "untrusted_devices": 2,
            "device_count": 25,
            "last_scan_at": "2026-12-02T08:00:54+00:00",
        },
        "automation": {
            "automations": 2,
            "enabled": 1,
            "runs": 3,
            "next": {
                "name": "Daily Report",
                "action": "monitor_report",
                "next_run_at": "2026-12-03T16:00:00+00:00",
            },
        },
        "trading": {
            "mode": "sim",
            "equity": 10000.0,
            "day_pnl": 12.5,
            "day_pnl_pct": 0.13,
            "open_positions": 1,
            "open_orders": 0,
            "kill_engaged": False,
            "market_open": False,
            "error": None,
        },
        "qa": {
            "latest": {
                "url": "https://example.test/",
                "status": "done",
                "score": 88,
                "finished_at": "2026-12-01T09:52:32+00:00",
            }
        },
    }


def test_context_includes_each_module_and_is_read_only():
    snapshot = {
        "cpu": {"percent": 12.3},
        "memory": {
            "percent": 44.0,
            "used": 4 * 1024 ** 3,
            "total": 8 * 1024 ** 3,
        },
        "disks": [{"device": "C:", "percent": 60.2}],
        "network": {"recv_per_sec": 125000, "sent_per_sec": 0},
    }

    text = main._format_live_context(sample_data(), snapshot)

    assert "Live NEXUS snapshot" in text
    assert "read-only" in text
    assert "open findings = 15" in text
    assert "high = 1, medium = 4, low = 10" in text
    assert "untrusted devices = 2 of 25" in text
    assert "Daily Report" in text
    assert "equity = $10,000.00" in text
    assert "+$12.50" in text
    assert "+0.13%" in text
    assert "kill switch = clear" in text
    assert "latest score = 88/100" in text
    assert "example.test" in text
    assert "CPU = 12.3%" in text
    assert "memory = 44.0% used (4.0 of 8.0 GB)" in text
    assert "1.00 Mbps down / 0.00 Mbps up" in text
    assert "C: 60% used" in text


def test_context_reports_unavailable_trading_without_inventing_values():
    data = sample_data()
    data["trading"] = {
        "mode": "alpaca_paper",
        "equity": None,
        "day_pnl": None,
        "day_pnl_pct": None,
        "open_positions": 0,
        "open_orders": 0,
        "kill_engaged": True,
        "market_open": None,
        "error": "BrokerError: keys rejected",
    }

    text = main._format_live_context(data, None)

    assert "- Trading: unavailable — BrokerError: keys rejected" in text
    assert "equity" not in text
    assert "open position" not in text


def test_context_can_be_disabled(monkeypatch):
    monkeypatch.setattr(main, "LIVE_CONTEXT_ENABLED", False)

    prompt, used = asyncio.run(main._system_prompt_with_context())

    assert prompt == main.SYSTEM_PROMPT
    assert used is False


def test_context_failure_falls_back_to_the_plain_prompt(monkeypatch):
    async def explode():
        raise RuntimeError("telemetry unavailable")

    monkeypatch.setattr(main, "_live_context_text", explode)

    prompt, used = asyncio.run(main._system_prompt_with_context())

    assert prompt == main.SYSTEM_PROMPT
    assert used is False
