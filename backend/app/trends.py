"""Long-term trend history for security, QA, and portfolio metrics.

Points are lightweight and append-only. The dashboard compares the newest
sample with the closest sample at or before seven days ago, so “what changed
since last week” survives restarts and does not depend on browser state.
"""

import csv
import io
import json
from datetime import datetime, timedelta, timezone

from .db import connection

SCHEMA = """
CREATE TABLE IF NOT EXISTS trend_points (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at         TEXT NOT NULL,
    security_open       INTEGER,
    security_high       INTEGER,
    untrusted_devices   INTEGER,
    qa_score            REAL,
    qa_delta            REAL,
    portfolio_equity    REAL,
    day_pnl             REAL,
    day_pnl_pct         REAL
);

CREATE INDEX IF NOT EXISTS idx_trend_points_time
    ON trend_points (captured_at);
"""

FIELDS = (
    "security_open",
    "security_high",
    "untrusted_devices",
    "qa_score",
    "qa_delta",
    "portfolio_equity",
    "day_pnl",
    "day_pnl_pct",
)

RETENTION_DAYS = 180


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse(value) -> datetime:
    moment = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def save_point(**values) -> dict:
    """Append a sample. Missing or non-numeric values are stored as NULL."""
    captured = values.pop("captured_at", None)
    captured = _parse(captured) if captured else datetime.now(timezone.utc)
    clean = {}

    for field in FIELDS:
        value = values.get(field)

        try:
            clean[field] = None if value is None else float(value)
        except (TypeError, ValueError):
            clean[field] = None

    with connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO trend_points (
                captured_at, security_open, security_high, untrusted_devices,
                qa_score, qa_delta, portfolio_equity, day_pnl, day_pnl_pct
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _iso(captured), clean["security_open"], clean["security_high"],
                clean["untrusted_devices"], clean["qa_score"], clean["qa_delta"],
                clean["portfolio_equity"], clean["day_pnl"], clean["day_pnl_pct"],
            ),
        )
        point_id = cursor.lastrowid
        cutoff = _iso(datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS))
        conn.execute("DELETE FROM trend_points WHERE captured_at < ?", (cutoff,))

    return {"id": point_id, "captured_at": _iso(captured), **clean}


def _row(row) -> dict:
    return dict(row)


def history(days: int = 30) -> dict:
    days = max(1, min(int(days), 180))
    now = datetime.now(timezone.utc)
    cutoff = _iso(now - timedelta(days=days))

    with connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM trend_points
             WHERE captured_at >= ?
             ORDER BY captured_at
            """,
            (cutoff,),
        ).fetchall()

    points = [_row(row) for row in rows]
    latest = points[-1] if points else None
    week_cutoff = _iso(now - timedelta(days=7))
    baseline = None

    for point in reversed(points):
        if point["captured_at"] <= week_cutoff:
            baseline = point
            break

    if baseline is None and points:
        baseline = points[0]

    deltas = {}

    for field in FIELDS:
        current = (latest or {}).get(field)
        before = (baseline or {}).get(field)
        deltas[field] = (
            round(float(current) - float(before), 2)
            if current is not None and before is not None else None
        )

    return {
        "generated_at": _iso(now),
        "days": days,
        "points": points,
        "latest": latest,
        "week_ago": baseline,
        "deltas": deltas,
        "has_week_baseline": bool(
            baseline and baseline["captured_at"] <= week_cutoff
        ),
    }


def to_csv(payload: dict) -> str:
    """One row per sample, with blank cells where a metric was unavailable."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(("captured_at", *FIELDS))

    for point in payload.get("points", []):
        writer.writerow(
            [point.get("captured_at", "")]
            + ["" if point.get(field) is None else point.get(field) for field in FIELDS]
        )

    return buffer.getvalue()


def to_json(payload: dict) -> str:
    return json.dumps(payload, indent=2) + "\n"
