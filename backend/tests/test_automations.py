"""Schedule parsing and automation validation."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import automations, db, main, security


def test_time_schedule_normalizes_days():
    kind, time_of_day, days, run_at, cron = automations.normalize_schedule(
        "time", "08:30", [5, 1, 1, 3]
    )

    assert cron is None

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

    kind, _, _, run_at, cron = automations.normalize_schedule(
        "once", None, None, "2999-01-01T00:00"
    )

    assert kind == "once"
    assert run_at is not None
    assert cron is None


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


def test_compute_next_run_weekly_exact_time_same_day():
    local = datetime.now().astimezone().tzinfo
    after = datetime(2026, 12, 9, 12, 0, tzinfo=local)  # Wednesday noon
    item = {
        "schedule_type": "time",
        "time_of_day": "17:00",
        "days_of_week": "0,1,2,3,4",  # weekdays
    }

    next_run = datetime.fromisoformat(automations.compute_next_run(item, after))

    assert next_run.astimezone(local) == datetime(
        2026, 12, 9, 17, 0, tzinfo=local
    )


def test_compute_next_run_weekly_exact_time_rolls_to_monday():
    local = datetime.now().astimezone().tzinfo
    after = datetime(2026, 12, 11, 18, 0, tzinfo=local)  # Friday after close
    item = {
        "schedule_type": "time",
        "time_of_day": "17:00",
        "days_of_week": "0,1,2,3,4",
    }

    next_run = datetime.fromisoformat(automations.compute_next_run(item, after))

    assert next_run.astimezone(local) == datetime(
        2026, 12, 14, 17, 0, tzinfo=local
    )


def test_compute_next_run_weekly_at_exact_minute_moves_to_next_day():
    local = datetime.now().astimezone().tzinfo
    after = datetime(2026, 12, 9, 17, 0, tzinfo=local)  # Wednesday 17:00 exactly
    item = {
        "schedule_type": "time",
        "time_of_day": "17:00",
        "days_of_week": "0,1,2,3,4",
    }

    next_run = datetime.fromisoformat(automations.compute_next_run(item, after))

    assert next_run.astimezone(local) == datetime(
        2026, 12, 10, 17, 0, tzinfo=local
    )


def test_cron_schedule_normalizes_and_validates():
    kind, time_of_day, days, run_at, cron = automations.normalize_schedule(
        "cron", None, None, None, cron_expression="  0   9 1 * *  "
    )

    assert kind == "cron"
    assert time_of_day is None
    assert days == "0,1,2,3,4,5,6"
    assert run_at is None
    assert cron == "0 9 1 * *"

    for bad in (
        "",
        "0 9 1 *",
        "60 9 1 * *",
        "0 24 1 * *",
        "0 9 0 * *",
        "0 9 1 13 *",
        "0 9 1 * 8",
        "0 9 */0 * *",
        "0 9 5-1 * *",
        "hello",
        "0 0 31 2 *",
    ):
        with pytest.raises(ValueError):
            automations.normalize_schedule(
                "cron", None, None, None, cron_expression=bad
            )


def test_compute_next_run_cron_monthly_and_weekly():
    local = datetime.now().astimezone().tzinfo
    after = datetime(2026, 12, 2, 12, 0, tzinfo=local)

    monthly = {
        "schedule_type": "cron",
        "cron_expression": "0 9 1 * *",
    }
    next_month = datetime.fromisoformat(automations.compute_next_run(monthly, after))
    assert next_month.astimezone(local) == datetime(2027, 1, 1, 9, 0, tzinfo=local)

    weekdays = {
        "schedule_type": "cron",
        "cron_expression": "30 8 * * 1-5",
    }
    next_weekday = datetime.fromisoformat(
        automations.compute_next_run(weekdays, after)
    )
    assert next_weekday.astimezone(local) == datetime(2026, 12, 3, 8, 30, tzinfo=local)


def test_compute_next_run_cron_steps_lists_and_day_or_semantics():
    local = datetime.now().astimezone().tzinfo
    after = datetime(2026, 12, 2, 12, 7, tzinfo=local)

    stepped = {"schedule_type": "cron", "cron_expression": "*/15 * * * *"}
    nxt = datetime.fromisoformat(automations.compute_next_run(stepped, after))
    assert nxt.astimezone(local) == datetime(2026, 12, 2, 12, 15, tzinfo=local)

    # Both day fields restricted: matches the 13th OR any Friday.
    either = {"schedule_type": "cron", "cron_expression": "0 0 13 * 5"}
    nxt = datetime.fromisoformat(automations.compute_next_run(either, after))
    assert nxt.astimezone(local) == datetime(2026, 12, 4, 0, 0, tzinfo=local)

    sunday = {"schedule_type": "cron", "cron_expression": "0 6 * * 7"}
    nxt = datetime.fromisoformat(automations.compute_next_run(sunday, after))
    assert nxt.astimezone(local).weekday() == 6
    assert (nxt.astimezone(local).hour, nxt.astimezone(local).minute) == (6, 0)


def test_cron_automation_persists_next_run_and_updates():
    automations.init_db()
    job = automations.create_automation(
        name="Monthly report",
        action="monitor_report",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=True,
        enabled=True,
        schedule_type="cron",
        cron_expression="0 9 1 * *",
    )

    assert job["schedule_type"] == "cron"
    assert job["cron_expression"] == "0 9 1 * *"
    assert job["next_run_at"] is not None
    assert job["next_run_at"].endswith("+00:00")

    updated = automations.update_automation(
        job["id"],
        {
            "schedule_type": "cron",
            "cron_expression": "30 7 * * 1-5",
        },
    )
    assert updated["cron_expression"] == "30 7 * * 1-5"

    paused = automations.update_automation(job["id"], {"enabled": False})
    assert paused["next_run_at"] is None

    switched = automations.update_automation(
        job["id"],
        {
            "schedule_type": "interval",
            "interval_minutes": 60,
            "enabled": True,
        },
    )
    assert switched["cron_expression"] is None
    assert switched["next_run_at"] is not None

    with pytest.raises(ValueError):
        automations.update_automation(
            job["id"],
            {"schedule_type": "cron", "cron_expression": "bad"},
        )


def test_missed_cron_run_is_skipped_and_logged():
    automations.init_db()
    job = automations.create_automation(
        name="Missed cron",
        action="backup",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=True,
        enabled=True,
        schedule_type="cron",
        cron_expression="0 9 * * *",
    )
    scheduled = automations._now() - timedelta(minutes=30)

    assert job["cron_expression"] == "0 9 * * *"
    automations._skip_missed(job, scheduled, automations._now())

    runs = automations.list_runs(job["id"])
    assert runs[0]["status"] == "skipped"
    assert "Missed" in runs[0]["error"]
    refreshed = automations.get_automation(job["id"])
    assert refreshed["next_run_at"] is not None
    assert datetime.fromisoformat(refreshed["next_run_at"]) > automations._now()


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


def _make_backup_job():
    automations.init_db()
    return automations.create_automation(
        name="Backup check",
        action="backup",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=True,
        enabled=True,
    )


def test_interrupted_run_is_closed_on_startup():
    job = _make_backup_job()
    run_id = automations.start_run(job["id"], "schedule")

    assert automations.has_running_runs() is True
    assert automations.init_db() == 1
    assert automations.has_running_runs() is False

    run = automations.get_run(run_id)
    assert run["status"] == "error"
    assert "Interrupted" in run["error"]
    assert "Not retried" in run["error"]
    assert automations.init_db() == 0


def test_same_automation_cannot_run_twice_at_once():
    job = _make_backup_job()
    run_id = automations.start_run(job["id"], "manual")

    with pytest.raises(ValueError):
        automations.start_run(job["id"], "manual")

    automations.finish_run(run_id, "success", "done", None)
    second = automations.start_run(job["id"], "manual")
    assert second != run_id


def test_intermediate_action_check_is_migrated():
    """A DB from a build with security_scan but not backup must still migrate."""
    automations.init_db()

    with db.connection() as conn:
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'automations'"
        ).fetchone()["sql"]
        old = sql.replace(
            "('chat', 'monitor_report', 'security_scan', 'qa_scan', "
            "'backup', 'backup_verify', 'trading_digest')",
            "('chat', 'monitor_report', 'security_scan', 'qa_scan')",
        )
        assert old != sql
        conn.execute("DROP TABLE automations")
        conn.execute(old)

    automations.init_db()

    job = automations.create_automation(
        name="Backup job",
        action="backup",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=True,
        enabled=True,
    )
    assert job["action"] == "backup"


def test_qa_automation_target_must_be_http():
    automations.init_db()

    with pytest.raises(ValueError):
        automations.create_automation(
            name="FTP scan",
            action="qa_scan",
            prompt="",
            provider="ollama",
            interval_minutes=60,
            authorized=True,
            enabled=True,
            target="ftp://x.test",
        )

    job = automations.create_automation(
        name="Web scan",
        action="qa_scan",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=True,
        enabled=True,
        target="https://example.com",
    )
    assert job["target"] == "https://example.com"


def test_scheduled_security_scan_skips_when_lock_is_held(monkeypatch):
    calls = []

    async def fake_scan():
        calls.append(True)
        return {"summary": "ok"}

    monkeypatch.setattr(security, "run_quick_scan", fake_scan)

    async def scenario():
        async with security.scan_lock:
            with pytest.raises(ValueError):
                await main._run_action({"action": "security_scan"})

    asyncio.run(scenario())
    assert calls == []


def _make_job(name, then=None):
    automations.init_db()
    return automations.create_automation(
        name=name,
        action="backup",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=True,
        enabled=True,
        then_automation_id=then,
    )


def test_chain_persists_and_is_cleaned_on_delete():
    first = _make_job("First")
    second = _make_job("Second", then=first["id"])

    assert second["then_automation_id"] == first["id"]
    assert automations.get_automation(second["id"])["then_automation_id"] == first["id"]

    assert automations.delete_automation(first["id"]) is True
    assert automations.get_automation(second["id"])["then_automation_id"] is None


def test_chain_rejects_self_reference():
    job = _make_job("Self")

    with pytest.raises(ValueError):
        automations.update_automation(job["id"], {"then_automation_id": job["id"]})


def test_chain_rejects_loops():
    first = _make_job("A")
    second = _make_job("B", then=first["id"])

    with pytest.raises(ValueError):
        automations.update_automation(
            first["id"], {"then_automation_id": second["id"]}
        )


def test_chain_rejects_missing_target():
    with pytest.raises(ValueError):
        _make_job("Orphan", then="does-not-exist")


def test_retry_reruns_a_failed_job(monkeypatch):
    job = _make_backup_job()
    failed = automations.start_run(job["id"], "manual")
    automations.finish_run(failed, "error", None, "boom")

    monkeypatch.setattr(main, "AUTOMATIONS_ENABLED", True)
    monkeypatch.setattr(main.auth, "ENABLED", False)

    async def fake_action(_job):
        return "recovered"

    monkeypatch.setattr(main, "_run_action", fake_action)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.post(
                f"/api/automations/{job['id']}/runs/{failed}/retry"
            )

    response = asyncio.run(scenario())

    assert response.status_code == 200
    result = response.json()
    assert result["run"]["trigger"] == "retry"
    assert result["run"]["status"] == "success"
    assert result["run"]["output"] == "recovered"
    assert result["run"]["id"] != failed


def test_retry_rejects_a_successful_run(monkeypatch):
    job = _make_backup_job()
    done = automations.start_run(job["id"], "manual")
    automations.finish_run(done, "success", "fine", None)

    monkeypatch.setattr(main, "AUTOMATIONS_ENABLED", True)
    monkeypatch.setattr(main.auth, "ENABLED", False)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.post(
                f"/api/automations/{job['id']}/runs/{done}/retry"
            )

    response = asyncio.run(scenario())

    assert response.status_code == 400
    assert (
        response.json()["detail"]
        == "Only failed or skipped runs can be retried."
    )


def test_retry_rejects_a_run_from_another_job(monkeypatch):
    first = _make_backup_job()
    second = _make_backup_job()
    failed = automations.start_run(first["id"], "manual")
    automations.finish_run(failed, "error", None, "boom")

    monkeypatch.setattr(main, "AUTOMATIONS_ENABLED", True)
    monkeypatch.setattr(main.auth, "ENABLED", False)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.post(
                f"/api/automations/{second['id']}/runs/{failed}/retry"
            )

    response = asyncio.run(scenario())

    assert response.status_code == 404
    assert response.json()["detail"] == "Run not found."
