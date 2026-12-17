"""Security overview, scan, finding, device, and run routes live in their own router."""

import asyncio

import httpx

from app import main, security
from app.routers import security as security_routes

SECURITY_PATHS = {
    ("GET", "/api/security"),
    ("POST", "/api/security/scan"),
    ("POST", "/api/security/portscan"),
    ("GET", "/api/security/findings"),
    ("PATCH", "/api/security/findings/{finding_id}"),
    ("GET", "/api/security/devices"),
    ("PATCH", "/api/security/devices/{mac}"),
    ("GET", "/api/security/runs"),
}


def test_security_router_owns_security_endpoints():
    owned = {
        (method, route.path)
        for route in security_routes.router.routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == SECURITY_PATHS


def test_app_mounts_security_routes():
    paths = main.app.openapi()["paths"]

    for method, path in SECURITY_PATHS:
        assert method.lower() in paths[path]


def test_security_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    overview = {"score": 88, "grade": "B", "findings": [], "devices": []}
    finding = {"id": 7, "status": "dismissed", "title": "Open port"}
    device = {"mac": "AA:BB:CC:DD:EE:FF", "trusted": True, "label": "Laptop"}
    runs = [{"id": 1, "kind": "quick", "status": "ok"}]
    scan_calls = []
    run_limits = []

    monkeypatch.setattr(security, "overview", lambda: overview)

    async def fake_scan():
        scan_calls.append(True)
        if len(scan_calls) == 2:
            raise RuntimeError("boom")
        return {"kind": "quick", "status": "ok"}

    async def fake_port_scan(target, authorized):
        if not authorized:
            raise ValueError("Authorization is required.")
        if target == "explode":
            raise RuntimeError("boom")
        return {"kind": "portscan", "target": target, "open": [22]}

    monkeypatch.setattr(security, "run_quick_scan", fake_scan)
    monkeypatch.setattr(security, "run_port_scan", fake_port_scan)
    monkeypatch.setattr(security, "list_findings", lambda status: [
        {"id": 1, "status": status}
    ])
    monkeypatch.setattr(
        security,
        "update_finding",
        lambda finding_id, status: finding
        if finding_id == 7
        else None,
    )
    monkeypatch.setattr(security, "list_devices", lambda: [device])

    def fake_update_device(mac, trusted, label, note, tags):
        if mac != device["mac"]:
            return None
        return {
            **device,
            "trusted": trusted,
            "label": label,
            "note": note,
            "tags": tags,
        }

    monkeypatch.setattr(security, "update_device", fake_update_device)

    def fake_list_runs(limit):
        run_limits.append(limit)
        return runs

    monkeypatch.setattr(security, "list_runs", fake_list_runs)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            results = {
                "overview": await client.get("/api/security"),
                "scan": await client.post("/api/security/scan"),
                "scan_failed": await client.post("/api/security/scan"),
                "port": await client.post(
                    "/api/security/portscan",
                    json={"target": "192.168.1.10", "authorized": True},
                ),
                "port_denied": await client.post(
                    "/api/security/portscan",
                    json={"target": "192.168.1.10", "authorized": False},
                ),
                "port_failed": await client.post(
                    "/api/security/portscan",
                    json={"target": "explode", "authorized": True},
                ),
                "findings": await client.get(
                    "/api/security/findings?status=dismissed"
                ),
                "finding_updated": await client.patch(
                    "/api/security/findings/7", json={"status": "dismissed"}
                ),
                "finding_missing": await client.patch(
                    "/api/security/findings/999", json={"status": "dismissed"}
                ),
                "devices": await client.get("/api/security/devices"),
                "device_updated": await client.patch(
                    f"/api/security/devices/{device['mac']}",
                    json={
                        "trusted": True,
                        "label": "Laptop",
                        "note": "work machine",
                        "tags": ["work"],
                    },
                ),
                "device_missing": await client.patch(
                    "/api/security/devices/00:00:00:00:00:00",
                    json={"label": "Ghost"},
                ),
                "runs_default": await client.get("/api/security/runs"),
                "runs_clamped_high": await client.get(
                    "/api/security/runs?limit=500"
                ),
                "runs_clamped_low": await client.get(
                    "/api/security/runs?limit=0"
                ),
            }

            # A held scan lock rejects both scan endpoints with 409.
            await security.scan_lock.acquire()
            try:
                results["scan_busy"] = await client.post(
                    "/api/security/scan"
                )
                results["port_busy"] = await client.post(
                    "/api/security/portscan",
                    json={"target": "192.168.1.10", "authorized": True},
                )
            finally:
                security.scan_lock.release()

            return results

    results = asyncio.run(scenario())

    assert results["overview"].status_code == 200
    assert results["overview"].json() == overview
    assert results["scan"].status_code == 200
    assert results["scan"].json() == {"kind": "quick", "status": "ok"}
    assert results["scan_failed"].status_code == 500
    assert (
        results["scan_failed"].json()["detail"]
        == "Security scan failed. See server log."
    )
    assert results["port"].status_code == 200
    assert results["port"].json()["open"] == [22]
    assert results["port_denied"].status_code == 422
    assert results["port_denied"].json()["detail"] == "Authorization is required."
    assert results["port_failed"].status_code == 500
    assert (
        results["port_failed"].json()["detail"]
        == "Port scan failed. See server log."
    )
    assert results["findings"].status_code == 200
    assert results["findings"].json() == {
        "findings": [{"id": 1, "status": "dismissed"}]
    }
    assert results["finding_updated"].status_code == 200
    assert results["finding_updated"].json() == finding
    assert results["finding_missing"].status_code == 404
    assert results["finding_missing"].json()["detail"] == "Finding not found."
    assert results["devices"].status_code == 200
    assert results["devices"].json() == {"devices": [device]}
    assert results["device_updated"].status_code == 200
    updated = results["device_updated"].json()
    assert updated["trusted"] is True
    assert updated["note"] == "work machine"
    assert updated["tags"] == ["work"]
    assert results["device_missing"].status_code == 404
    assert results["device_missing"].json()["detail"] == "Device not found."
    assert results["runs_default"].status_code == 200
    assert results["runs_default"].json() == {"runs": runs}
    assert results["runs_clamped_high"].json() == {"runs": runs}
    assert results["runs_clamped_low"].json() == {"runs": runs}
    assert run_limits == [15, 100, 1]
    assert results["scan_busy"].status_code == 409
    assert (
        results["scan_busy"].json()["detail"] == "A scan is already running."
    )
    assert results["port_busy"].status_code == 409
    assert (
        results["port_busy"].json()["detail"] == "A scan is already running."
    )
