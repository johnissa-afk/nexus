"""Trend capture maps alert-engine metric names to trend columns."""

import asyncio

from app import main, trends


def test_capture_stores_security_counts(monkeypatch):
    trends.init_db()

    async def fake_metrics(include_trading=True):
        return {
            "open_findings": 7,
            "high_findings": 2,
            "untrusted_devices": 3,
            "qa_score": 88,
            "qa_delta": 4,
        }

    monkeypatch.setattr(main, "_signal_metrics", fake_metrics)

    point = asyncio.run(main._capture_trend())

    assert point["security_open"] == 7
    assert point["security_high"] == 2
    assert point["untrusted_devices"] == 3

    latest = trends.history(days=1)["latest"]
    assert latest["security_open"] == 7
    assert latest["security_high"] == 2
