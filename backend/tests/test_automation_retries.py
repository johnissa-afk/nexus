"""Automatic retries, backoff, final-failure and recovery notifications."""

import asyncio
from datetime import timedelta

import pytest

from app import alerts, automations, db, main, monitor, notifications, settings


def _job(**overrides):
    values = {
        "name": "Nightly backup",
        "action": "backup",
        "prompt": "",
        "provider": "ollama",
        "interval_minutes": 60,
        "authorized": True,
        "enabled": True,
    }
    values.update(overrides)
    return automations.create_automation(**values)


def _make_retry_due(automation_id):
    past = automations._iso(automations._now() - timedelta(seconds=1))

    with db.connection() as conn:
        conn.execute(
            "UPDATE automations SET retry_at = ? WHERE id = ?",
            (past, automation_id),
        )


def test_retry_settings_default_off_and_validate():
    automations.init_db()
    job = _job()

    assert job["max_retries"] == 0
    assert job["notify_recovery"] is True
    assert job["retry_at"] is None
    assert job["retry_count"] == 0
    assert job["failure_open"] is False

    with pytest.raises(ValueError):
        _job(max_retries=-1)

    with pytest.raises(ValueError):
        _job(max_retries=automations.MAX_RETRIES + 1)

    with pytest.raises(ValueError):
        automations.update_automation(job["id"], {"max_retries": 99})


def test_retry_backoff_grows_then_final_failure_opens_recovery_state():
    automations.init_db()
    job = _job(max_retries=3)

    assert [automations.retry_delay_minutes(n) for n in (1, 2, 3)] == [1, 5, 15]

    for attempt, delay in ((1, 1), (2, 5), (3, 15)):
        result = automations.plan_retry(job["id"], attempt, "schedule")

        assert result["scheduled"] is True
        assert result["final"] is False
        assert result["attempt"] == attempt + 1
        assert result["delay_minutes"] == delay

        stored = automations.get_automation(job["id"])
        assert stored["retry_at"] == result["retry_at"]
        assert stored["retry_count"] == attempt
        assert stored["failure_open"] is False

    final = automations.plan_retry(job["id"], 4, "schedule")

    assert final["scheduled"] is False
    assert final["final"] is True

    stored = automations.get_automation(job["id"])
    assert stored["retry_at"] is None
    assert stored["retry_count"] == 0
    assert stored["failure_open"] is True


def test_default_zero_retries_fails_without_scheduling_a_retry():
    automations.init_db()
    job = _job()

    result = automations.plan_retry(job["id"], 1, "schedule")

    assert result["scheduled"] is False
    assert result["final"] is True

    stored = automations.get_automation(job["id"])
    assert stored["retry_at"] is None
    assert stored["failure_open"] is True


def test_pause_deauthorize_or_lower_limit_cancels_pending_retry():
    automations.init_db()

    paused = _job(name="Paused", max_retries=2)
    automations.plan_retry(paused["id"], 1, "schedule")
    assert automations.get_automation(paused["id"])["retry_at"] is not None

    updated = automations.update_automation(paused["id"], {"enabled": False})
    assert updated["retry_at"] is None
    assert updated["retry_count"] == 0

    deauthorized = _job(name="Deauthorized", max_retries=2)
    automations.plan_retry(deauthorized["id"], 1, "schedule")
    updated = automations.update_automation(
        deauthorized["id"], {"authorized": False}
    )
    assert updated["retry_at"] is None
    assert updated["enabled"] is False

    lowered = _job(name="Lowered", max_retries=2)
    automations.plan_retry(lowered["id"], 1, "schedule")
    updated = automations.update_automation(lowered["id"], {"max_retries": 0})
    assert updated["retry_at"] is None
    assert updated["retry_count"] == 0


def test_auto_retry_claim_logs_attempt_and_clears_slot():
    automations.init_db()
    job = _job(max_retries=2)
    failed = automations.start_run(job["id"], "schedule")
    automations.finish_run(failed, "error", None, "boom")
    automations.plan_retry(job["id"], 1, "schedule")
    _make_retry_due(job["id"])

    run_id = automations.start_run(job["id"], "auto_retry")

    run = automations.get_run(run_id)
    assert run["trigger"] == "auto_retry"
    assert run["status"] == "running"
    assert run["attempt"] == 2
    assert automations.get_automation(job["id"])["retry_at"] is None

    with pytest.raises(ValueError):
        automations.start_run(job["id"], "auto_retry")

    automations.finish_run(run_id, "success", "ok", None)

    runs = automations.list_runs(job["id"])
    assert [item["attempt"] for item in runs] == [2, 1]
    assert [item["trigger"] for item in runs] == ["auto_retry", "schedule"]


def test_duplicate_running_claim_keeps_pending_retry_due():
    automations.init_db()
    job = _job(max_retries=1)
    blocking = automations.start_run(job["id"], "manual")
    automations.plan_retry(job["id"], 1, "schedule")
    _make_retry_due(job["id"])

    with pytest.raises(ValueError):
        automations.start_run(job["id"], "auto_retry")

    assert automations.get_automation(job["id"])["retry_at"] is not None
    assert [item["id"] for item in automations.due_retries()] == [job["id"]]

    automations.finish_run(blocking, "error", None, "boom")
    run_id = automations.start_run(job["id"], "auto_retry")

    assert automations.get_run(run_id)["attempt"] == 2


def test_skipped_and_interrupted_runs_are_not_auto_retried():
    automations.init_db()
    missed = _job(name="Missed", max_retries=2, schedule_type="time", time_of_day="08:00")
    automations._skip_missed(
        missed, automations._now() - timedelta(minutes=30), automations._now()
    )

    stored = automations.get_automation(missed["id"])
    assert stored["retry_at"] is None
    assert automations.due_retries() == []
    assert automations.list_runs(missed["id"])[0]["status"] == "skipped"

    interrupted = _job(name="Interrupted", max_retries=2)
    run_id = automations.start_run(interrupted["id"], "schedule")
    assert automations.init_db() == 1

    run = automations.get_run(run_id)
    assert run["status"] == "error"
    assert "Interrupted" in run["error"]
    stored = automations.get_automation(interrupted["id"])
    assert stored["retry_at"] is None
    assert stored["retry_count"] == 0
    assert automations.due_retries() == []


def test_one_off_failure_can_finish_its_retry_chain_after_auto_pause():
    automations.init_db()
    job = _job(
        name="One off",
        max_retries=1,
        schedule_type="once",
        run_at=automations._iso(automations._now() + timedelta(hours=1)),
    )
    run_id = automations.start_run(job["id"], "schedule")
    automations.finish_run(run_id, "error", None, "boom")

    assert automations.get_automation(job["id"])["enabled"] is False

    result = automations.plan_retry(job["id"], 1, "schedule")
    assert result["scheduled"] is True

    _make_retry_due(job["id"])
    assert [item["id"] for item in automations.due_retries()] == [job["id"]]

    retry_run = automations.start_run(job["id"], "auto_retry")
    assert automations.get_run(retry_run)["attempt"] == 2
    assert automations.get_automation(job["id"])["enabled"] is False


def _notification_recorder(monkeypatch):
    calls = []

    def fake_notify(title, message, module="system", level="info", *args, **kwargs):
        calls.append({
            "title": title,
            "message": message,
            "module": module,
            "level": level,
        })
        return True

    monkeypatch.setattr(main.notifications, "notify", fake_notify)
    return calls


def test_executor_notifies_on_final_failure_then_recovery(monkeypatch):
    automations.init_db()
    job = _job(max_retries=1)
    calls = _notification_recorder(monkeypatch)
    state = {"fail": True}

    async def fake_action(_job):
        if state["fail"]:
            raise RuntimeError("disk busy")
        return "backup ok"

    monkeypatch.setattr(main, "_run_action", fake_action)

    first = asyncio.run(main._execute_job(job, "schedule"))

    assert first["status"] == "error"
    assert calls == []
    stored = automations.get_automation(job["id"])
    assert stored["retry_at"] is not None
    assert stored["retry_count"] == 1
    assert stored["failure_open"] is False

    _make_retry_due(job["id"])
    retry_job = automations.get_automation(job["id"])
    second = asyncio.run(main._execute_job(retry_job, "auto_retry"))

    assert second["status"] == "error"
    assert second["trigger"] == "auto_retry"
    assert second["attempt"] == 2
    assert len(calls) == 1
    assert calls[0]["title"] == "Automation failed: Nightly backup"
    assert "Failed after 2 attempts" in calls[0]["message"]
    assert calls[0]["module"] == "automation"
    assert calls[0]["level"] == "warning"

    stored = automations.get_automation(job["id"])
    assert stored["retry_at"] is None
    assert stored["failure_open"] is True

    state["fail"] = False
    third = asyncio.run(
        main._execute_job(automations.get_automation(job["id"]), "schedule")
    )

    assert third["status"] == "success"
    assert len(calls) == 2
    assert calls[1]["title"] == "Automation recovered: Nightly backup"
    assert calls[1]["module"] == "automation"
    assert automations.get_automation(job["id"])["failure_open"] is False


def test_executor_skips_recovery_notice_when_disabled(monkeypatch):
    automations.init_db()
    job = _job(max_retries=0, notify_recovery=False)
    calls = _notification_recorder(monkeypatch)
    state = {"fail": True}

    async def fake_action(_job):
        if state["fail"]:
            raise RuntimeError("disk busy")
        return "backup ok"

    monkeypatch.setattr(main, "_run_action", fake_action)

    asyncio.run(main._execute_job(job, "schedule"))
    state["fail"] = False
    asyncio.run(
        main._execute_job(automations.get_automation(job["id"]), "schedule")
    )

    assert [call["title"] for call in calls] == [
        "Automation failed: Nightly backup",
        "Automation complete: Nightly backup",
    ]
    assert automations.get_automation(job["id"])["failure_open"] is False


def test_chain_runs_only_after_the_final_success(monkeypatch):
    automations.init_db()
    target = _job(name="After")
    source = _job(
        name="First", max_retries=1, then_automation_id=target["id"]
    )
    _notification_recorder(monkeypatch)
    state = {"fail": True}

    async def fake_action(job):
        if job["id"] == source["id"] and state["fail"]:
            raise RuntimeError("boom")
        return f"{job['name']} ok"

    monkeypatch.setattr(main, "_run_action", fake_action)

    first = asyncio.run(main._execute_job(source, "schedule"))

    assert first["status"] == "error"
    assert automations.list_runs(target["id"]) == []

    _make_retry_due(source["id"])
    state["fail"] = False
    second = asyncio.run(
        main._execute_job(automations.get_automation(source["id"]), "auto_retry")
    )

    assert second["status"] == "success"
    target_runs = automations.list_runs(target["id"])
    assert len(target_runs) == 1
    assert target_runs[0]["status"] == "success"
    assert target_runs[0]["trigger"] == "chain"


def test_old_tables_gain_retry_and_attempt_columns():
    with db.connection() as conn:
        conn.execute(
            """
            CREATE TABLE automations (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                action TEXT NOT NULL CHECK (action IN
                    ('chat', 'monitor_report', 'security_scan', 'qa_scan')),
                prompt TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT 'ollama',
                interval_minutes INTEGER NOT NULL DEFAULT 60,
                enabled INTEGER NOT NULL DEFAULT 0,
                authorized INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_run_at TEXT,
                next_run_at TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE automation_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                automation_id TEXT NOT NULL,
                trigger TEXT NOT NULL,
                status TEXT NOT NULL,
                output TEXT,
                error TEXT,
                started_at TEXT NOT NULL,
                finished_at TEXT
            )
            """
        )

    automations.init_db()

    with db.connection() as conn:
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(automations)")
        }
        run_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(automation_runs)")
        }

    assert {
        "max_retries", "notify_recovery", "retry_at", "retry_count",
        "failure_open", "target", "then_automation_id",
    } <= columns
    assert "attempt" in run_columns

    job = _job(max_retries=2)

    assert job["max_retries"] == 2
    assert job["notify_recovery"] is True


def test_editing_a_one_off_keeps_its_pending_retry():
    automations.init_db()
    job = _job(
        name="One off edit",
        max_retries=2,
        schedule_type="once",
        run_at=automations._iso(automations._now() + timedelta(hours=1)),
    )
    run_id = automations.start_run(job["id"], "schedule")
    automations.finish_run(run_id, "error", None, "boom")
    automations.plan_retry(job["id"], 1, "schedule")
    pending = automations.get_automation(job["id"])["retry_at"]
    assert pending is not None

    updated = automations.update_automation(
        job["id"],
        {"name": "Renamed", "enabled": False, "authorized": True},
    )

    assert updated["name"] == "Renamed"
    assert updated["retry_at"] == pending
    assert updated["retry_count"] == 1


def test_settings_export_and_import_carry_retry_preferences():
    alerts.init_db()
    automations.init_db()
    monitor.init_db()
    notifications.init_db()
    _job(name="Retry job", max_retries=2, notify_recovery=False)

    payload = settings.export_settings()
    exported = payload["automations"][0]

    assert exported["max_retries"] == 2
    assert exported["notify_recovery"] is False

    payload["automations"][0]["name"] = "Imported retry job"
    result = settings.import_settings(payload)

    assert result["automations_created"] == 1
    imported = next(
        item
        for item in automations.list_automations()
        if item["name"] == "Imported retry job"
    )
    assert imported["max_retries"] == 2
    assert imported["notify_recovery"] is False
    assert imported["authorized"] is False
    assert imported["retry_at"] is None
    assert imported["retry_count"] == 0
