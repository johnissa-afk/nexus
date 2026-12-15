"""Trend history exports as CSV and JSON."""

import csv
import io
import json
from datetime import datetime, timedelta, timezone

from app import trends


def _seed():
    trends.init_db()
    now = datetime.now(timezone.utc)
    trends.save_point(
        captured_at=now - timedelta(days=10),
        security_open=4,
        security_high=1,
        untrusted_devices=2,
        qa_score=88.5,
        qa_delta=-1.5,
        portfolio_equity=1000.0,
        day_pnl=12.5,
        day_pnl_pct=1.25,
    )
    trends.save_point(
        captured_at=now - timedelta(hours=1),
        security_open=None,
        qa_score=91,
        portfolio_equity=1012.5,
    )


def test_csv_has_header_and_one_row_per_point():
    _seed()
    payload = trends.history(days=30)

    body = trends.to_csv(payload)
    rows = list(csv.reader(io.StringIO(body)))

    assert rows[0] == ["captured_at", *trends.FIELDS]
    assert len(rows) == 3
    assert rows[1][1] == "4"
    # Missing metrics render as an empty cell, not "None".
    assert rows[2][1] == ""
    assert "None" not in body


def test_json_export_round_trips_the_payload():
    _seed()
    payload = trends.history(days=7)

    restored = json.loads(trends.to_json(payload))

    assert restored["days"] == 7
    assert len(restored["points"]) == 1
    assert restored["points"][0]["qa_score"] == 91.0
