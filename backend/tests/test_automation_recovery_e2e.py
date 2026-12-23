"""End-to-end automation recovery: restarts, interrupted runs, retry chain."""

import asyncio
from datetime import timedelta

import pytest

from app import automations, db, main, notifications

RECOVERY_ERROR = (
    "Interrupted by a backend restart. Not retried automatically; "
    "run it again if needed."
)


@pytest.fixture(autouse=True)
def clean_automations():
    automations.init_db()

    with db.connection() as conn:
        conn.execute("DELETE FROM automation_runs")
        conn.execute("DELETE FROM automations")

    main.runtime.running_jobs.clear()
    yield
    main.runtime.running_jobs.clear()


def _job(**overrides):
    values = {
        "name": "Recovery job",
        "action": "backup",
        "prompt": "",
        "provider": "ollama",
        "interval_minutes": 60,
        "authorized": True,
        "enabled": True,
    }
    values.update(overrides)
    return automations.create_automation(**values)


def _make_due(automation_id, column="next_run_at"):
    past = automations._iso(automations._now() - timedelta(seconds=1))

    with db.connection() as conn:
        conn.execute(
            f"UPDATE automations SET {column} = ? WHERE id = ?",
            (past, automation_id),
        )


def _notifications(monkeypatch):
    calls = []

    def record(title, message, module="system", level="info"):
        calls.append({"title": title, "message": message, "module": module, "level": level})

    monkeypatch.setattr(notifications, "notify", record)
    return calls


def test_restart_closes_interrupted_run_without_retrying(monkeypatch):
    calls = _notifications(monkeypatch)
    job = _job(max_retries=2)
    _make_due(job["id"])

    # Worker claimed the job and the process died before finish_run().
    run_id = automations.start_run(job["id"], "schedule")
    assert automations.has_running_runs()

    # Simulate the next backend start.
    recovered = automations.init_db()

    assert recovered == 1
    run = automations.get_run(run_id)
    assert run["status"] == "error"
    assert run["error"] == RECOVERY_ERROR
    assert run["finished_at"] is not None

    stored = automations.get_automation(job["id"])
    assert stored["retry_at"] is None
    assert stored["retry_count"] == 0
    assert stored["failure_open"] is False
    assert automations.due_retries() == []

    # A second restart has nothing left to close and no retry is invented.
    assert automations.init_db() == 0
    assert automations.due_retries() == []
    assert calls == []


def test_restart_on_clean_database_reports_nothing():
    automations.init_db()

    assert automations.recover_interrupted_runs() == 0


def test_restart_keeps_a_pending_retry_due_at_its_original_time():
    job = _job(max_retries=2)
    run_id = automations.start_run(job["id"], "schedule")
    automations.finish_run(run_id, "error", None, "boom")
    planned = automations.plan_retry(job["id"], 1, "schedule")
    assert planned["scheduled"]

    automations.init_db()  # restart while waiting for the retry

    stored = automations.get_automation(job["id"])
    assert stored["retry_at"] == planned["retry_at"]
    assert stored["retry_count"] == 1
    assert automations.due_retries() == []

    _make_due(job["id"], "retry_at")
    due = automations.due_retries()
    assert [item["id"] for item in due] == [job["id"]]


def test_graceful_shutdown_leaves_run_for_next_start_recovery(monkeypatch):
    job = _job(max_retries=2)
    _make_due(job["id"])
    started = asyncio.Event()

    async def hanging_action(_job):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(main, "_run_action", hanging_action)

    async def scenario():
        task = asyncio.create_task(main._run_scheduled(job))
        await started.wait()
        assert automations.has_running_runs()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    # The cancelled task released the in-flight claim, but the run row is left
    # 'running' until the next startup closes it and the user is told.
    assert job["id"] not in main.runtime.running_jobs
    assert automations.has_running_runs()
    assert automations.init_db() == 1
    run = automations.list_runs(job["id"])[0]
    assert run["status"] == "error"
    assert run["error"] == RECOVERY_ERROR
    assert automations.get_automation(job["id"])["retry_at"] is None


def test_worker_picks_up_retry_after_restart_and_runs_it_once(monkeypatch):
    calls = _notifications(monkeypatch)
    job = _job(max_retries=1)
    state = {"fail": True}

    async def fake_action(item):
        if state["fail"]:
            raise RuntimeError("disk full")
        return "backup ok"

    monkeypatch.setattr(main, "_run_action", fake_action)
    monkeypatch.setattr(main, "AUTOMATIONS_ENABLED", True)
    monkeypatch.setattr(main, "AUTOMATION_TICK_SECONDS", 0.01)

    first = asyncio.run(main._execute_job(job, "schedule"))
    assert first["status"] == "error"
    stored = automations.get_automation(job["id"])
    assert stored["retry_at"] is not None
    assert stored["failure_open"] is False

    # Restart, then make the persisted retry due and let the real worker loop
    # claim it exactly once.
    automations.init_db()
    _make_due(job["id"], "retry_at")
    state["fail"] = False

    async def scenario():
        worker = asyncio.create_task(main._automation_worker())
        try:
            for _ in range(200):
                runs = automations.list_runs(job["id"])
                if len(runs) == 2 and runs[0]["status"] == "success":
                    break
                await asyncio.sleep(0.01)
            # Give the loop a couple of extra ticks to prove it does not rerun.
            await asyncio.sleep(0.05)
        finally:
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker

    asyncio.run(scenario())

    runs = automations.list_runs(job["id"])
    assert [run["status"] for run in runs] == ["success", "error"]
    assert [run["attempt"] for run in runs] == [2, 1]
    assert runs[0]["trigger"] == "auto_retry"
    assert runs[0]["output"] == "backup ok"

    final = automations.get_automation(job["id"])
    assert final["retry_at"] is None
    assert final["failure_open"] is False
    assert final["retry_count"] == 0

    # A successful retry clears the failure state silently: the final-failure
    # notification was never sent, so there is nothing to "recover" from.
    assert [call["title"] for call in calls] == []


def test_manual_run_after_restart_notifies_recovery_from_final_failure(monkeypatch):
    calls = _notifications(monkeypatch)
    job = _job(name="Recovery notice", max_retries=0)

    async def fake_action(_job):
        return "backup ok"

    async def failing_action(_job):
        raise RuntimeError("disk full")

    # Attempt 1 fails with no retries left: failure_open is raised.
    monkeypatch.setattr(main, "_run_action", failing_action)
    first = asyncio.run(main._execute_job(job, "schedule"))
    assert first["status"] == "error"
    assert automations.get_automation(job["id"])["failure_open"] is True

    automations.init_db()  # restart
    monkeypatch.setattr(main, "_run_action", fake_action)
    second = asyncio.run(main._execute_job(job, "manual"))

    assert second["status"] == "success"
    assert automations.get_automation(job["id"])["failure_open"] is False
    assert "Automation recovered: Recovery notice" in [c["title"] for c in calls]


def test_interrupted_job_does_not_advance_its_chain():
    target = _job(name="After")
    source = _job(name="First", max_retries=2, then_automation_id=target["id"])
    _make_due(source["id"])

    automations.start_run(source["id"], "schedule")
    automations.init_db()  # crash while the first link was running

    assert automations.list_runs(source["id"])[0]["status"] == "error"
    assert automations.list_runs(target["id"]) == []


def test_retry_claim_is_rejected_while_another_run_is_running():
    job = _job(max_retries=1)
    run_id = automations.start_run(job["id"], "schedule")
    automations.finish_run(run_id, "error", None, "boom")
    automations.plan_retry(job["id"], 1, "schedule")
    _make_due(job["id"], "retry_at")
    scheduled_retry = automations.get_automation(job["id"])["retry_at"]
    assert scheduled_retry is not None

    # Another trigger already holds the single-running-run slot.
    now = automations._iso(automations._now())
    with db.connection() as conn:
        conn.execute(
            "INSERT INTO automation_runs "
            "(automation_id, trigger, status, attempt, started_at) "
            "VALUES (?, 'manual', 'running', 1, ?)",
            (job["id"], now),
        )

    with pytest.raises(ValueError, match="already running"):
        automations.start_run(job["id"], "auto_retry")

    stored = automations.get_automation(job["id"])
    assert stored["retry_at"] == scheduled_retry
    assert stored["retry_count"] == 1
    assert [item["id"] for item in automations.due_retries()] == [job["id"]]

    # Once the other run finishes, the retry can be claimed.
    with db.connection() as conn:
        conn.execute(
            "UPDATE automation_runs SET status = 'success' WHERE status = 'running'"
        )
    claimed = automations.start_run(job["id"], "auto_retry")
    assert automations.get_run(claimed)["attempt"] == 2
