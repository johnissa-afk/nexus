"""Automation CRUD, run history, manual run, and retry routes live in their own router."""

import asyncio

import httpx

from app import automations, main, runtime
from app.routers import automations as automation_routes

AUTOMATION_PATHS = {
    ("GET", "/api/automations"),
    ("POST", "/api/automations"),
    ("PATCH", "/api/automations/{automation_id}"),
    ("DELETE", "/api/automations/{automation_id}"),
    ("GET", "/api/automations/{automation_id}/runs"),
    ("POST", "/api/automations/{automation_id}/run"),
    ("POST", "/api/automations/{automation_id}/runs/{run_id}/retry"),
}


def _router():
    async def execute_job(job, trigger):
        return None

    async def run_authorized_job(job, trigger):
        return None

    return automation_routes.create_router(
        lambda: False,
        execute_job,
        run_authorized_job,
    )


def test_automation_router_owns_automation_endpoints():
    owned = {
        (method, route.path)
        for route in _router().routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == AUTOMATION_PATHS


def test_app_mounts_automation_routes():
    paths = main.app.openapi()["paths"]

    for method, path in AUTOMATION_PATHS:
        assert method.lower() in paths[path]


def test_automation_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    automations.init_db()
    runtime.running_jobs.clear()

    execute_calls = []
    retry_calls = []

    async def fake_execute_job(job, trigger):
        execute_calls.append((job["id"], trigger))
        return {"id": 11, "trigger": trigger, "status": "success"}

    async def fake_run_authorized_job(job, trigger):
        retry_calls.append((job["id"], trigger))
        return {"id": 12, "trigger": trigger, "status": "success"}

    monkeypatch.setattr(main, "_execute_job", fake_execute_job)
    monkeypatch.setattr(main, "_run_authorized_job", fake_run_authorized_job)

    authorized = automations.create_automation(
        "Nightly backup",
        "backup",
        "",
        "ollama",
        60,
        True,
        False,
    )
    unauthorized = automations.create_automation(
        "Draft job",
        "backup",
        "",
        "ollama",
        60,
        False,
        False,
    )
    other = automations.create_automation(
        "Other job",
        "backup",
        "",
        "ollama",
        60,
        True,
        False,
    )
    succeeded = automations.start_run(authorized["id"], "manual")
    automations.finish_run(succeeded, "success", "finished", None)
    failed = automations.start_run(authorized["id"], "manual")
    automations.finish_run(failed, "error", None, "boom")
    foreign = automations.start_run(other["id"], "manual")
    automations.finish_run(foreign, "error", None, "boom")

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            results = {}
            results["listed_disabled"] = await client.get("/api/automations")

            monkeypatch.setattr(main, "AUTOMATIONS_ENABLED", True)
            results["listed_enabled"] = await client.get("/api/automations")

            results["blank_chat"] = await client.post(
                "/api/automations",
                json={
                    "name": "Chat job",
                    "action": "chat",
                    "prompt": "   ",
                },
            )
            results["created"] = await client.post(
                "/api/automations",
                json={
                    "name": "  Daily chat  ",
                    "action": "chat",
                    "prompt": "Summarize the day",
                    "authorized": True,
                    "enabled": True,
                    "schedule_type": "time",
                    "time_of_day": "08:30",
                    "days_of_week": [1, 3],
                },
            )
            results["bad_cron"] = await client.post(
                "/api/automations",
                json={
                    "name": "Bad cron",
                    "action": "monitor_report",
                    "schedule_type": "cron",
                    "cron_expression": "not a cron",
                },
            )
            results["created_cron"] = await client.post(
                "/api/automations",
                json={
                    "name": "Monthly report",
                    "action": "monitor_report",
                    "authorized": True,
                    "enabled": True,
                    "schedule_type": "cron",
                    "cron_expression": "  0 9 1 * *  ",
                },
            )
            results["bad_update"] = await client.patch(
                f"/api/automations/{authorized['id']}",
                json={"name": "   "},
            )
            results["missing_update"] = await client.patch(
                "/api/automations/missing", json={"enabled": False}
            )
            results["updated"] = await client.patch(
                f"/api/automations/{authorized['id']}",
                json={"enabled": True, "days_of_week": [1, 5]},
            )
            results["runs"] = await client.get(
                f"/api/automations/{authorized['id']}/runs?limit=500"
            )
            results["missing_runs"] = await client.get(
                "/api/automations/missing/runs"
            )

            monkeypatch.setattr(main, "AUTOMATIONS_ENABLED", False)
            results["run_disabled"] = await client.post(
                f"/api/automations/{authorized['id']}/run"
            )
            results["retry_disabled"] = await client.post(
                f"/api/automations/{authorized['id']}/runs/{failed}/retry"
            )

            monkeypatch.setattr(main, "AUTOMATIONS_ENABLED", True)
            results["run_unauthorized"] = await client.post(
                f"/api/automations/{unauthorized['id']}/run"
            )
            results["run_missing"] = await client.post(
                "/api/automations/missing/run"
            )
            results["run"] = await client.post(
                f"/api/automations/{authorized['id']}/run"
            )

            runtime.running_jobs.add(authorized["id"])
            try:
                results["run_busy"] = await client.post(
                    f"/api/automations/{authorized['id']}/run"
                )
            finally:
                runtime.running_jobs.discard(authorized["id"])

            results["retry_unauthorized"] = await client.post(
                f"/api/automations/{unauthorized['id']}/runs/{failed}/retry"
            )
            results["retry_missing_job"] = await client.post(
                f"/api/automations/missing/runs/{failed}/retry"
            )
            results["retry_missing_run"] = await client.post(
                f"/api/automations/{authorized['id']}/runs/9999/retry"
            )
            results["retry_foreign_run"] = await client.post(
                f"/api/automations/{authorized['id']}/runs/{foreign}/retry"
            )
            results["retry_successful_run"] = await client.post(
                f"/api/automations/{authorized['id']}/runs/{succeeded}/retry"
            )
            results["retry_failed_run"] = await client.post(
                f"/api/automations/{authorized['id']}/runs/{failed}/retry"
            )

            results["deleted"] = await client.delete(
                f"/api/automations/{authorized['id']}"
            )
            results["delete_missing"] = await client.delete(
                f"/api/automations/{authorized['id']}"
            )
            return results

    results = asyncio.run(scenario())

    assert results["listed_disabled"].status_code == 200
    disabled_body = results["listed_disabled"].json()
    assert disabled_body["engine_enabled"] is False
    assert isinstance(disabled_body["stats"], dict)
    assert isinstance(disabled_body["timezone"], str)
    assert {
        item["id"] for item in disabled_body["automations"]
    } == {authorized["id"], unauthorized["id"], other["id"]}

    assert results["listed_enabled"].status_code == 200
    assert results["listed_enabled"].json()["engine_enabled"] is True

    assert results["blank_chat"].status_code == 400
    assert (
        results["blank_chat"].json()["detail"]
        == "A chat automation needs a prompt."
    )

    assert results["created"].status_code == 201
    created = results["created"].json()
    assert created["name"] == "Daily chat"
    assert created["action"] == "chat"
    assert created["schedule_type"] == "time"
    assert created["days_of_week"] == "1,3"
    assert created["authorized"] is True
    assert created["enabled"] is True

    assert results["bad_cron"].status_code == 400
    assert "cron" in results["bad_cron"].json()["detail"].lower()
    assert results["created_cron"].status_code == 201
    created_cron = results["created_cron"].json()
    assert created_cron["schedule_type"] == "cron"
    assert created_cron["cron_expression"] == "0 9 1 * *"
    assert created_cron["enabled"] is True
    assert created_cron["next_run_at"] is not None

    assert results["bad_update"].status_code == 400
    assert (
        results["bad_update"].json()["detail"]
        == "Automation name is required."
    )
    assert results["missing_update"].status_code == 404
    assert results["missing_update"].json()["detail"] == "Automation not found."
    assert results["updated"].status_code == 200
    updated = results["updated"].json()
    assert updated["enabled"] is True
    assert updated["days_of_week"] == "1,5"

    assert results["runs"].status_code == 200
    assert len(results["runs"].json()["runs"]) == 2
    assert results["missing_runs"].status_code == 404
    assert results["missing_runs"].json()["detail"] == "Automation not found."

    for key in ("run_disabled", "retry_disabled"):
        assert results[key].status_code == 403
        assert (
            results[key].json()["detail"]
            == "Automation engine is disabled in the backend settings."
        )

    assert results["run_unauthorized"].status_code == 403
    assert (
        results["run_unauthorized"].json()["detail"]
        == "Automation is not authorized."
    )
    assert results["run_missing"].status_code == 404
    assert results["run_missing"].json()["detail"] == "Automation not found."

    assert results["run"].status_code == 200
    assert results["run"].json() == {
        "run": {"id": 11, "trigger": "manual", "status": "success"}
    }
    assert execute_calls == [(authorized["id"], "manual")]
    assert authorized["id"] not in runtime.running_jobs

    assert results["run_busy"].status_code == 409
    assert results["run_busy"].json()["detail"] == "Automation is already running."

    assert results["retry_unauthorized"].status_code == 403
    assert results["retry_missing_job"].status_code == 404
    assert results["retry_missing_job"].json()["detail"] == "Automation not found."
    assert results["retry_missing_run"].status_code == 404
    assert results["retry_missing_run"].json()["detail"] == "Run not found."
    assert results["retry_foreign_run"].status_code == 404
    assert results["retry_foreign_run"].json()["detail"] == "Run not found."
    assert results["retry_successful_run"].status_code == 400
    assert (
        results["retry_successful_run"].json()["detail"]
        == "Only failed or skipped runs can be retried."
    )
    assert results["retry_failed_run"].status_code == 200
    assert results["retry_failed_run"].json() == {
        "run": {"id": 12, "trigger": "retry", "status": "success"}
    }
    assert retry_calls == [(authorized["id"], "retry")]

    assert results["deleted"].status_code == 200
    assert results["deleted"].json() == {
        "deleted": True,
        "id": authorized["id"],
    }
    assert results["delete_missing"].status_code == 404
    assert results["delete_missing"].json()["detail"] == "Automation not found."


def test_manual_run_maps_job_errors_to_conflict(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    monkeypatch.setattr(main, "AUTOMATIONS_ENABLED", True)
    automations.init_db()
    job = automations.create_automation(
        "Failing job",
        "backup",
        "",
        "ollama",
        60,
        True,
        False,
    )

    async def failing_execute_job(_job, _trigger):
        raise ValueError("A security scan is already running; skipped.")

    monkeypatch.setattr(main, "_execute_job", failing_execute_job)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.post(f"/api/automations/{job['id']}/run")

    response = asyncio.run(scenario())

    assert response.status_code == 409
    assert (
        response.json()["detail"]
        == "A security scan is already running; skipped."
    )
    assert job["id"] not in runtime.running_jobs
