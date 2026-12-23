"""Profile NEXUS backend memory, CPU, and request latency on this machine.

Starts the real FastAPI app under uvicorn with a throwaway database and
integrations disabled, samples idle resource use, then runs representative
read-only requests plus one quick security scan. Nothing leaves localhost.

Usage (from the repo root):
    backend\\.venv\\Scripts\\python.exe scripts\\profile-runtime.py
    backend\\.venv\\Scripts\\python.exe scripts\\profile-runtime.py --idle 10 --json profile.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND_DIST = ROOT / "frontend" / "dist"

WORKLOADS = (
    ("GET", "/api/health", None),
    ("GET", "/api/monitor", None),
    # Immediate repeat: the UI polls faster than the process table cache TTL.
    ("GET", "/api/monitor", None),
    ("GET", "/api/security", None),
    ("POST", "/api/security/scan", None),
    ("GET", "/api/monitor", None),
    ("GET", "/api/trading/status", None),
    ("GET", "/api/automations", None),
    ("GET", "/api/notifications", None),
    ("GET", "/api/briefing", None),
    ("GET", "/api/jarvis/actions", None),
)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def backend_env(temp: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "NEXUS_DB_PATH": str(temp / "nexus.db"),
        "NEXUS_BACKUP_DIR": str(temp / "backups"),
        "NEXUS_OUI_PATH": str(temp / "oui.csv"),
        "NEXUS_AUTH_ENABLED": "false",
        "AUTOMATIONS_ENABLED": "false",
        "NOTIFICATIONS_ENABLED": "false",
        "TRADING_NOTIFICATIONS": "false",
        "TRENDS_ENABLED": "false",
        "NEXUS_AUTO_VERIFY_BACKUPS": "false",
        "NEXUS_OUI_ENABLED": "false",
        "NEXUS_ALLOWED_HOSTS": "127.0.0.1,localhost",
    })
    return env


def request(base: str, method: str, path: str, timeout: float = 120.0):
    started = time.perf_counter()
    req = urllib.request.Request(base + path, method=method, data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        body, status = error.read(), error.code
    return status, time.perf_counter() - started, len(body)


def _tree(process: psutil.Process) -> list[psutil.Process]:
    """The server process plus any children (Windows venv redirectors spawn one)."""
    members = [process]
    try:
        members.extend(process.children(recursive=True))
    except psutil.Error:
        pass
    return members


def _rss(processes: list[psutil.Process]) -> int:
    total = 0
    for item in processes:
        try:
            total += item.memory_info().rss
        except psutil.Error:
            pass
    return total


def _cpu_seconds(processes: list[psutil.Process]) -> float:
    total = 0.0
    for item in processes:
        try:
            times = item.cpu_times()
            total += times.user + times.system
        except psutil.Error:
            pass
    return total


def wait_ready(base: str, process: subprocess.Popen, timeout: float = 40.0) -> float:
    deadline = time.perf_counter() + timeout
    started = time.perf_counter()

    while time.perf_counter() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"uvicorn exited early with code {process.returncode}")
        try:
            status, _, _ = request(base, "GET", "/health", timeout=2.0)
            if status == 200:
                return time.perf_counter() - started
        except OSError:
            pass
        time.sleep(0.2)

    raise RuntimeError("uvicorn did not become ready in time")


def bundle_summary() -> dict | None:
    assets = FRONTEND_DIST / "assets"
    if not assets.is_dir():
        return None
    files = [path for path in assets.iterdir() if path.is_file()]
    total = sum(path.stat().st_size for path in files)
    largest = max(files, key=lambda path: path.stat().st_size, default=None)
    return {
        "files": len(files),
        "total_bytes": total,
        "largest": {
            "name": largest.name if largest else None,
            "bytes": largest.stat().st_size if largest else 0,
        },
    }


def profile(idle_seconds: float) -> dict:
    temp = Path(tempfile.mkdtemp(prefix="nexus-profile-"))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=BACKEND,
        env=backend_env(temp),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    try:
        startup = wait_ready(base, process, timeout=60.0)
        root = psutil.Process(process.pid)
        rss_ready = _rss(_tree(root))

        samples = []
        for _ in range(max(1, int(idle_seconds))):
            before_time, before_cpu = time.perf_counter(), _cpu_seconds(_tree(root))
            time.sleep(1.0)
            elapsed = time.perf_counter() - before_time
            used_cpu = max(0.0, _cpu_seconds(_tree(root)) - before_cpu)
            samples.append({"cpu": used_cpu / elapsed * 100, "rss": _rss(_tree(root))})

        idle = {
            "seconds": len(samples),
            "avg_cpu_percent": round(sum(s["cpu"] for s in samples) / len(samples), 2),
            "peak_cpu_percent": round(max(s["cpu"] for s in samples), 2),
            "avg_rss_mb": round(sum(s["rss"] for s in samples) / len(samples) / (1024 * 1024), 2),
            "rss_ready_mb": round(rss_ready / (1024 * 1024), 2),
        }

        results = []
        peak_rss = rss_ready
        for method, path, _ in WORKLOADS:
            before = _cpu_seconds(_tree(root))
            status, elapsed, size = request(base, method, path)
            after = _cpu_seconds(_tree(root))
            rss = _rss(_tree(root))
            peak_rss = max(peak_rss, rss)
            results.append({
                "method": method,
                "path": path,
                "status": status,
                "seconds": round(elapsed, 3),
                "response_bytes": size,
                "cpu_seconds": round(max(0.0, after - before), 3),
                "rss_mb": round(rss / (1024 * 1024), 2),
            })

        return {
            "host": {
                "platform": platform.platform(),
                "processor": platform.processor() or "unknown",
                "logical_cpus": psutil.cpu_count(),
                "total_ram_gb": round(psutil.virtual_memory().total / (1024 ** 3), 1),
                "python": platform.python_version(),
            },
            "backend": {
                "startup_seconds": round(startup, 3),
                "idle": idle,
                "peak_rss_mb": round(peak_rss / (1024 * 1024), 2),
                "requests": results,
            },
            "frontend_dist": bundle_summary(),
        }
    finally:
        try:
            tree = _tree(psutil.Process(process.pid))
        except psutil.Error:
            tree = []
        for item in reversed(tree):
            try:
                item.terminate()
            except psutil.Error:
                pass
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        shutil.rmtree(temp, ignore_errors=True)


def render(report: dict) -> str:
    host = report["host"]
    backend = report["backend"]
    idle = backend["idle"]
    lines = [
        f"Host: {host['processor']} | {host['logical_cpus']} logical CPUs | "
        f"{host['total_ram_gb']} GB RAM | Python {host['python']}",
        f"Backend startup: {backend['startup_seconds']}s",
        f"Idle ({idle['seconds']}s): avg CPU {idle['avg_cpu_percent']}% "
        f"(peak {idle['peak_cpu_percent']}%), RSS {idle['avg_rss_mb']} MB",
        f"Peak RSS during requests: {backend['peak_rss_mb']} MB",
        "",
        f"{'Method':<6} {'Path':<24} {'Status':>6} {'Seconds':>9} {'CPU s':>8} {'RSS MB':>8}",
    ]
    for item in backend["requests"]:
        lines.append(
            f"{item['method']:<6} {item['path']:<24} {item['status']:>6} "
            f"{item['seconds']:>9.3f} {item['cpu_seconds']:>8.3f} {item['rss_mb']:>8.2f}"
        )

    bundle = report.get("frontend_dist")
    lines.append("")
    if bundle:
        lines.append(
            f"Frontend dist: {bundle['files']} asset(s), "
            f"{bundle['total_bytes'] / 1024:.0f} KB total, largest "
            f"{bundle['largest']['name']} ({bundle['largest']['bytes'] / 1024:.0f} KB)"
        )
    else:
        lines.append("Frontend dist: not built (run npm run build in frontend/)")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idle", type=float, default=5.0, help="idle sample seconds")
    parser.add_argument("--json", type=Path, help="also write the raw report as JSON")
    args = parser.parse_args()

    report = profile(args.idle)
    print(render(report))
    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nWrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
