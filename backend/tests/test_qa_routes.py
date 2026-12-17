"""QA scan, comparison, summary, and report routes live in their own router."""

import asyncio

import httpx

from app import main, qa
from app.routers import qa as qa_routes

QA_PATHS = {
    ("POST", "/api/qa/scans"),
    ("GET", "/api/qa/scans"),
    ("GET", "/api/qa/scans/{scan_id}"),
    ("POST", "/api/qa/scans/{scan_id}/cancel"),
    ("GET", "/api/qa/scans/{scan_id}/comparison"),
    ("DELETE", "/api/qa/scans/{scan_id}"),
    ("POST", "/api/qa/scans/{scan_id}/ai-summary"),
    ("GET", "/api/qa/scans/{scan_id}/report.{fmt}"),
}


def _router():
    async def reply(provider, messages):
        return "", "", provider, None

    return qa_routes.create_router(reply)


def test_qa_router_owns_qa_endpoints():
    owned = {
        (method, route.path)
        for route in _router().routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == QA_PATHS


def test_app_mounts_qa_routes():
    paths = main.app.openapi()["paths"]

    for method, path in QA_PATHS:
        assert method.lower() in paths[path]


def test_qa_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    report = {
        "scan_id": "scan-1",
        "url": "https://example.com",
        "started_at": "2026-12-17T00:00:00+00:00",
        "score": 92,
        "grade": "A",
        "scores": {"security": 95, "seo": 90},
        "requests": 4,
        "duration_s": 0.5,
        "pages": ["https://example.com/"],
        "counts": {"high": 0, "medium": 0, "low": 0, "info": 0},
        "findings": [],
        "notes": ["Done."],
        "comparison": None,
    }
    finished = {
        "id": "scan-1",
        "url": "https://example.com",
        "status": "done",
        "score": 92,
        "started_at": "2026-12-17T00:00:00+00:00",
        "finished_at": "2026-12-17T00:01:00+00:00",
        "report": report,
        "ai_summary": None,
    }
    started = {"id": "scan-1", "url": "https://example.com", "status": "queued"}
    saved = []
    summary_calls = []

    async def fake_start(url, authorized, max_pages, check_external):
        assert url in ("https://example.com", "https://busy.example")
        if not authorized:
            raise qa.ScanError(
                "Confirm that you own this site or are authorized to test it."
            )
        if url == "https://busy.example":
            raise qa.ScanError("A scan is already running.")
        assert (max_pages, check_external) == (10, False)
        return started

    def fake_get(scan_id):
        return finished if scan_id == "scan-1" else None

    def fake_compare(scan_id, previous=None):
        if scan_id != "scan-1":
            raise qa.ScanError("Scan not found.")
        return {"delta": 4, "previous_id": previous}

    def fake_delete(scan_id):
        return scan_id == "scan-1"

    def fake_save(scan_id, text):
        saved.append((scan_id, text))

    async def fake_reply(provider, messages):
        if provider == "openai":
            raise main.ProviderFailure(
                "openai", {"kind": "network", "detail": "provider offline"}
            )
        summary_calls.append((provider, messages))
        return "  concise summary  ", "llama3.2", "ollama", "fallback notice"

    monkeypatch.setattr(qa, "start_scan", fake_start)
    monkeypatch.setattr(qa, "list_scans", lambda: [finished])
    monkeypatch.setattr(qa, "get_scan", fake_get)
    monkeypatch.setattr(qa, "cancel_scan", lambda scan_id: scan_id == "scan-1")
    monkeypatch.setattr(qa, "compare_scans", fake_compare)
    monkeypatch.setattr(qa, "delete_scan", fake_delete)
    monkeypatch.setattr(qa, "save_summary", fake_save)
    monkeypatch.setattr(main, "_reply_with_fallback", fake_reply)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return {
                "started": await client.post(
                    "/api/qa/scans",
                    json={
                        "url": "https://example.com",
                        "authorized": True,
                        "max_pages": 10,
                        "check_external": False,
                    },
                ),
                "denied": await client.post(
                    "/api/qa/scans",
                    json={"url": "https://example.com", "authorized": False},
                ),
                "busy": await client.post(
                    "/api/qa/scans",
                    json={"url": "https://busy.example", "authorized": True},
                ),
                "listed": await client.get("/api/qa/scans"),
                "detail": await client.get("/api/qa/scans/scan-1"),
                "missing": await client.get("/api/qa/scans/missing"),
                "cancelled": await client.post(
                    "/api/qa/scans/scan-1/cancel"
                ),
                "compared": await client.get(
                    "/api/qa/scans/scan-1/comparison?previous=old-1"
                ),
                "bad_compare": await client.get(
                    "/api/qa/scans/missing/comparison"
                ),
                "deleted": await client.delete("/api/qa/scans/scan-1"),
                "missing_delete": await client.delete("/api/qa/scans/missing"),
                "summarized": await client.post(
                    "/api/qa/scans/scan-1/ai-summary",
                    json={"provider": "ollama"},
                ),
                "summary_failed": await client.post(
                    "/api/qa/scans/scan-1/ai-summary",
                    json={"provider": "openai"},
                ),
                "markdown": await client.get(
                    "/api/qa/scans/scan-1/report.md"
                ),
                "html": await client.get("/api/qa/scans/scan-1/report.html"),
                "pdf": await client.get("/api/qa/scans/scan-1/report.pdf"),
                "missing_report": await client.get(
                    "/api/qa/scans/missing/report.md"
                ),
            }

    responses = asyncio.run(scenario())

    assert responses["started"].status_code == 200
    assert responses["started"].json() == started
    assert responses["denied"].status_code == 422
    assert "Confirm" in responses["denied"].json()["detail"]
    assert responses["busy"].status_code == 409
    assert responses["busy"].json()["detail"] == "A scan is already running."
    assert responses["listed"].status_code == 200
    assert responses["listed"].json() == {"scans": [finished]}
    assert responses["detail"].status_code == 200
    assert responses["detail"].json() == finished
    assert responses["missing"].status_code == 404
    assert responses["missing"].json()["detail"] == "Scan not found."
    assert responses["cancelled"].status_code == 200
    assert responses["cancelled"].json() == {"cancelled": True}
    assert responses["compared"].status_code == 200
    assert responses["compared"].json() == {
        "comparison": {"delta": 4, "previous_id": "old-1"}
    }
    assert responses["bad_compare"].status_code == 422
    assert responses["bad_compare"].json()["detail"] == "Scan not found."
    assert responses["deleted"].status_code == 200
    assert responses["deleted"].json() == {"deleted": True}
    assert responses["missing_delete"].status_code == 404
    assert (
        responses["missing_delete"].json()["detail"]
        == "Scan not found or still running."
    )
    assert responses["summarized"].status_code == 200
    assert responses["summarized"].json() == {
        "summary": "concise summary",
        "model": "llama3.2",
        "provider": "ollama",
        "notice": "fallback notice",
    }
    assert saved == [("scan-1", "concise summary")]
    assert summary_calls[0][0] == "ollama"
    assert responses["summary_failed"].status_code == 503
    assert responses["summary_failed"].json()["detail"] == "provider offline"
    assert responses["markdown"].status_code == 200
    assert responses["markdown"].text.startswith("# Website QA Report")
    assert (
        responses["markdown"].headers["content-disposition"]
        == 'attachment; filename="qa-report-scan-1.md"'
    )
    assert responses["html"].status_code == 200
    assert responses["html"].text.startswith("<!doctype html>")
    assert responses["pdf"].status_code == 200
    assert responses["pdf"].content.startswith(b"%PDF-")
    assert responses["missing_report"].status_code == 404
    assert (
        responses["missing_report"].json()["detail"]
        == "Finished scan not found."
    )
