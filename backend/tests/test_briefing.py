"""Daily briefing data selection."""

from app import automations
from app.db import connection


def _insert(name, next_run, enabled=1, authorized=1, action="monitor_report"):
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO automations
                (id, name, action, prompt, target, provider, interval_minutes,
                 schedule_type, time_of_day, days_of_week, run_at, enabled,
                 authorized, created_at, updated_at, next_run_at)
            VALUES
                (?, ?, ?, '', '', 'ollama', 60, 'interval', NULL,
                 '0,1,2,3,4,5,6', NULL, ?, ?, ?, ?, ?)
            """,
            (
                name, name, action, enabled, authorized,
                "2026-12-01T00:00:00+00:00",
                "2026-12-01T00:00:00+00:00",
                next_run,
            ),
        )


def test_next_scheduled_is_the_earliest_runnable_job():
    automations.init_db()
    _insert("Later", "2026-12-03T18:00:00+00:00")
    _insert("Sooner", "2026-12-03T12:00:00+00:00")
    _insert("Disabled", "2026-12-03T09:00:00+00:00", enabled=0)
    _insert("Unauthorized", "2026-12-03T10:00:00+00:00", authorized=0)

    upcoming = automations.next_scheduled()

    assert upcoming is not None
    assert upcoming["name"] == "Sooner"
    assert upcoming["next_run_at"] == "2026-12-03T12:00:00+00:00"


def test_next_scheduled_is_none_without_enabled_jobs():
    automations.init_db()
    _insert("Paused", "2026-12-03T12:00:00+00:00", enabled=0)

    assert automations.next_scheduled() is None
