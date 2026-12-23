"""Local system telemetry for the System Monitor module.

Everything is sampled on demand from psutil and kept in memory. Nothing is
sent anywhere: this is the local-first half of the module.
"""

import os
import platform
import socket
import threading
import time
from collections import deque
from datetime import datetime, timezone

import psutil

from .db import connection

HISTORY_LENGTH = 60

CPU_WARN = float(os.getenv("MONITOR_CPU_WARN", "85"))
CPU_CRIT = float(os.getenv("MONITOR_CPU_CRIT", "95"))
MEM_WARN = float(os.getenv("MONITOR_MEM_WARN", "80"))
MEM_CRIT = float(os.getenv("MONITOR_MEM_CRIT", "92"))
DISK_WARN = float(os.getenv("MONITOR_DISK_WARN", "80"))
DISK_CRIT = float(os.getenv("MONITOR_DISK_CRIT", "92"))

THRESHOLD_FIELDS = (
    "cpu_warn", "cpu_crit",
    "memory_warn", "memory_crit",
    "disk_warn", "disk_crit",
)

_DEFAULT_THRESHOLDS = {
    "cpu_warn": CPU_WARN,
    "cpu_crit": CPU_CRIT,
    "memory_warn": MEM_WARN,
    "memory_crit": MEM_CRIT,
    "disk_warn": DISK_WARN,
    "disk_crit": DISK_CRIT,
}


def init_db() -> None:
    """Create the threshold table, seeding it from the environment once."""
    with connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS monitor_thresholds (
                id          INTEGER PRIMARY KEY CHECK (id = 1),
                cpu_warn    REAL NOT NULL,
                cpu_crit    REAL NOT NULL,
                memory_warn REAL NOT NULL,
                memory_crit REAL NOT NULL,
                disk_warn   REAL NOT NULL,
                disk_crit   REAL NOT NULL,
                updated_at  TEXT NOT NULL
            )
            """
        )

        exists = conn.execute(
            "SELECT 1 FROM monitor_thresholds WHERE id = 1"
        ).fetchone()

        if not exists:
            conn.execute(
                """
                INSERT INTO monitor_thresholds
                    (id, cpu_warn, cpu_crit, memory_warn, memory_crit,
                     disk_warn, disk_crit, updated_at)
                VALUES (1, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _DEFAULT_THRESHOLDS["cpu_warn"],
                    _DEFAULT_THRESHOLDS["cpu_crit"],
                    _DEFAULT_THRESHOLDS["memory_warn"],
                    _DEFAULT_THRESHOLDS["memory_crit"],
                    _DEFAULT_THRESHOLDS["disk_warn"],
                    _DEFAULT_THRESHOLDS["disk_crit"],
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )


def get_thresholds() -> dict:
    try:
        with connection() as conn:
            row = conn.execute(
                """
                SELECT cpu_warn, cpu_crit, memory_warn, memory_crit,
                       disk_warn, disk_crit
                  FROM monitor_thresholds
                 WHERE id = 1
                """
            ).fetchone()
    except Exception:
        row = None

    if row is None:
        return dict(_DEFAULT_THRESHOLDS)

    return {name: float(row[name]) for name in THRESHOLD_FIELDS}


def _validate_thresholds(values: dict) -> dict:
    clean = {}

    for name in THRESHOLD_FIELDS:
        try:
            value = float(values[name])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{name} must be a number.") from exc

        if not 1 <= value <= 100:
            raise ValueError(f"{name} must be between 1 and 100.")

        clean[name] = value

    for prefix, label in (("cpu", "CPU"), ("memory", "Memory"), ("disk", "Disk")):
        if clean[f"{prefix}_warn"] >= clean[f"{prefix}_crit"]:
            raise ValueError(
                f"{label} warning threshold must be lower than its critical threshold."
            )

    return clean


def set_thresholds(changes: dict) -> dict:
    values = {**get_thresholds(), **{k: v for k, v in changes.items() if k in THRESHOLD_FIELDS}}
    clean = _validate_thresholds(values)

    with connection() as conn:
        conn.execute(
            """
            UPDATE monitor_thresholds
               SET cpu_warn = ?, cpu_crit = ?, memory_warn = ?,
                   memory_crit = ?, disk_warn = ?, disk_crit = ?, updated_at = ?
             WHERE id = 1
            """,
            (
                clean["cpu_warn"],
                clean["cpu_crit"],
                clean["memory_warn"],
                clean["memory_crit"],
                clean["disk_warn"],
                clean["disk_crit"],
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )

    return clean

_history: deque[dict] = deque(maxlen=HISTORY_LENGTH)
_lock = threading.Lock()

_last_net = None
_last_disk_io = None
_last_sample_at = None
_last_cpu_times = None
_last_cpu_times_percpu = None
_proc_prev: dict[int, tuple[float, float]] = {}
_prev_pruned_at = 0.0
# Listing every process on Windows is expensive (one handle per process).
# Process rows change slowly, so reuse the last sample briefly; CPU, memory,
# disk, and network metrics still refresh on every snapshot().
PROCESS_TTL_SECONDS = max(0.0, float(os.getenv("MONITOR_PROCESS_TTL", "8")))
_process_cache: dict = {"at": 0.0, "rows": []}

_quick_lock = threading.Lock()
_quick_at = None
_quick_cpu_times = None
_quick_net = None


def _mb(value: float) -> float:
    return round(value / (1024 * 1024), 1)


def _cpu_usage(current, previous) -> float:
    """Busy share of total CPU time between two cpu_times samples.

    psutil.cpu_percent() keeps its baseline per thread, which breaks under
    FastAPI's thread pool, so the delta is tracked here instead.
    """
    if previous is None:
        return 0.0

    total = sum(current) - sum(previous)
    idle = current.idle - previous.idle

    if total <= 0:
        return 0.0

    return max(0.0, min(100.0, (total - idle) / total * 100.0))


def _rates(current, previous, elapsed, keys) -> dict:
    if previous is None or not elapsed:
        return {key: 0.0 for key in keys}

    result = {}

    for key in keys:
        delta = getattr(current, key) - getattr(previous, key)
        result[key] = round(max(0.0, delta / elapsed), 1)

    return result


def _prime() -> None:
    """Give the first sample a short measurement window."""
    global _last_cpu_times, _last_cpu_times_percpu

    if _last_cpu_times is not None:
        return

    _last_cpu_times = psutil.cpu_times()
    _last_cpu_times_percpu = psutil.cpu_times(percpu=True)
    time.sleep(0.15)


def _processes(now: float) -> list[dict]:
    global _prev_pruned_at

    cached = _process_cache["rows"]
    if cached and now - _process_cache["at"] < PROCESS_TTL_SECONDS:
        return [dict(row) for row in cached]

    rows = []
    # memory_percent() re-reads total RAM for every process on Windows; read it
    # once and derive the share from the RSS we already fetched.
    total_memory = psutil.virtual_memory().total

    for proc in psutil.process_iter(
        ["pid", "name", "status", "memory_info", "cpu_times"]
    ):
        try:
            info = proc.info

            # Idle process reports summed idle time and is pure noise.
            if proc.pid == 0 or info.get("name") == "System Idle Process":
                continue

            times = info.get("cpu_times")
            if times is None:
                continue
            total_time = times.user + times.system
            previous = _proc_prev.get(proc.pid)

            cpu = 0.0

            if previous is not None:
                elapsed = now - previous[1]

                if elapsed > 0:
                    cpu = max(
                        0.0, (total_time - previous[0]) / elapsed * 100.0
                    )

            _proc_prev[proc.pid] = (total_time, now)

            memory = info.get("memory_info")
            rss = memory.rss if memory else 0
            percent = (
                round(rss / total_memory * 100.0, 1)
                if total_memory else 0.0
            )

            rows.append({
                "pid": proc.pid,
                "name": info.get("name") or "unknown",
                "status": info.get("status") or "",
                "cpu": round(cpu, 1),
                "memory_mb": _mb(rss),
                "memory_percent": percent,
            })

        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if now - _prev_pruned_at > 30:
        alive = {proc.pid for proc in psutil.process_iter(["pid"])}

        for pid in list(_proc_prev):
            if pid not in alive:
                _proc_prev.pop(pid, None)

        _prev_pruned_at = now

    rows.sort(key=lambda item: (item["cpu"], item["memory_mb"]), reverse=True)
    top = rows[:8]
    _process_cache.update({"at": now, "rows": top})
    return [dict(row) for row in top]


def _disks() -> list[dict]:
    items = []

    for partition in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(partition.mountpoint)
        except (PermissionError, OSError):
            continue

        items.append({
            "device": partition.device,
            "mountpoint": partition.mountpoint,
            "fstype": partition.fstype,
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
            "percent": usage.percent,
        })

    return items


def _alerts(cpu: float, memory, disks: list[dict]) -> list[dict]:
    alerts = []
    limits = get_thresholds()

    if cpu >= limits["cpu_crit"]:
        alerts.append({
            "level": "critical",
            "title": "CPU critically high",
            "detail": f"{cpu:.0f}% sustained usage.",
        })
    elif cpu >= limits["cpu_warn"]:
        alerts.append({
            "level": "warning",
            "title": "CPU usage high",
            "detail": f"{cpu:.0f}% usage.",
        })

    if memory.percent >= limits["memory_crit"]:
        alerts.append({
            "level": "critical",
            "title": "Memory critically high",
            "detail": f"{memory.percent:.0f}% of RAM in use.",
        })
    elif memory.percent >= limits["memory_warn"]:
        alerts.append({
            "level": "warning",
            "title": "Memory usage high",
            "detail": f"{memory.percent:.0f}% of RAM in use.",
        })

    for disk in disks:
        if disk["percent"] >= limits["disk_crit"]:
            alerts.append({
                "level": "critical",
                "title": f"Disk {disk['device']} almost full",
                "detail": f"{disk['percent']:.0f}% used, "
                          f"{_mb(disk['free'])} MB free.",
            })
        elif disk["percent"] >= limits["disk_warn"]:
            alerts.append({
                "level": "warning",
                "title": f"Disk {disk['device']} filling up",
                "detail": f"{disk['percent']:.0f}% used.",
            })

    return alerts


def snapshot() -> dict:
    global _last_net, _last_disk_io, _last_sample_at
    global _last_cpu_times, _last_cpu_times_percpu

    with _lock:
        _prime()

        now_mono = time.monotonic()
        now = time.time()

        elapsed = (
            now_mono - _last_sample_at
            if _last_sample_at is not None else 0.0
        )

        cpu_times = psutil.cpu_times()
        cpu_times_percpu = psutil.cpu_times(percpu=True)

        cpu_percent = _cpu_usage(cpu_times, _last_cpu_times)
        per_core = [
            _cpu_usage(current, previous)
            for current, previous in zip(
                cpu_times_percpu, _last_cpu_times_percpu or []
            )
        ]

        if not per_core:
            per_core = [0.0] * len(cpu_times_percpu)

        _last_cpu_times = cpu_times
        _last_cpu_times_percpu = cpu_times_percpu

        frequency = psutil.cpu_freq()
        memory = psutil.virtual_memory()
        swap = psutil.swap_memory()

        net = psutil.net_io_counters()
        disk_io = psutil.disk_io_counters()

        net_rates = _rates(
            net, _last_net, elapsed, ("bytes_sent", "bytes_recv")
        )
        disk_rates = _rates(
            disk_io, _last_disk_io, elapsed, ("read_bytes", "write_bytes")
        )

        _last_net = net
        _last_disk_io = disk_io
        _last_sample_at = now_mono

        disks = _disks()
        alerts = _alerts(cpu_percent, memory, disks)
        processes = _processes(now_mono)

        try:
            load = [round(value, 2) for value in psutil.getloadavg()]
        except (AttributeError, OSError):
            load = [0.0, 0.0, 0.0]

        boot_time = psutil.boot_time()
        uptime = max(0, int(now - boot_time))

        sample = {
            "time": datetime.fromtimestamp(now).strftime("%H:%M:%S"),
            "cpu": round(cpu_percent, 1),
            "memory": round(memory.percent, 1),
            "net_recv": round(net_rates["bytes_recv"] / 1024, 1),
            "net_sent": round(net_rates["bytes_sent"] / 1024, 1),
        }
        _history.append(sample)

        level = "healthy"

        if any(item["level"] == "critical" for item in alerts):
            level = "critical"
        elif alerts:
            level = "warning"

        return {
            "hostname": socket.gethostname(),
            "platform": f"{platform.system()} {platform.release()}",
            "uptime": uptime,
            "boot_time": boot_time,
            "health": {
                "status": level,
                "alerts": alerts,
            },
            "cpu": {
                "percent": round(cpu_percent, 1),
                "per_core": [round(value, 1) for value in per_core],
                "physical": psutil.cpu_count(logical=False),
                "logical": psutil.cpu_count(logical=True),
                "frequency_mhz": (
                    round(frequency.current) if frequency else None
                ),
                "load": load,
            },
            "memory": {
                "total": memory.total,
                "used": memory.used,
                "available": memory.available,
                "percent": round(memory.percent, 1),
                "swap_total": swap.total,
                "swap_used": swap.used,
                "swap_percent": round(swap.percent, 1),
            },
            "disks": disks,
            "disk_io": {
                "read_bytes": disk_io.read_bytes if disk_io else 0,
                "write_bytes": disk_io.write_bytes if disk_io else 0,
                "read_per_sec": disk_rates["read_bytes"],
                "write_per_sec": disk_rates["write_bytes"],
            },
            "network": {
                "bytes_sent": net.bytes_sent,
                "bytes_recv": net.bytes_recv,
                "sent_per_sec": net_rates["bytes_sent"],
                "recv_per_sec": net_rates["bytes_recv"],
            },
            "processes": processes,
        }


def quick_snapshot() -> dict:
    """CPU, memory, disks, and network without the process walk.

    The full snapshot enumerates every process, which can take seconds. Chat
    context only needs headline numbers, so this uses delta samples with its
    own baseline and returns in well under a second.
    """
    global _quick_at, _quick_cpu_times, _quick_net

    with _quick_lock:
        if _quick_at is None:
            # First call: take a short paired sample so the values are real.
            started = time.monotonic()
            prior_cpu = psutil.cpu_times()
            prior_net = psutil.net_io_counters()
            time.sleep(0.2)
            cpu_times = psutil.cpu_times()
            net = psutil.net_io_counters()
            elapsed = time.monotonic() - started
            cpu = _cpu_usage(cpu_times, prior_cpu)
            net_rates = _rates(
                net, prior_net, elapsed, ("bytes_sent", "bytes_recv")
            )
        else:
            now = time.monotonic()
            cpu_times = psutil.cpu_times()
            net = psutil.net_io_counters()
            elapsed = now - _quick_at
            cpu = _cpu_usage(cpu_times, _quick_cpu_times)
            net_rates = _rates(
                net, _quick_net, elapsed, ("bytes_sent", "bytes_recv")
            )

        _quick_at = time.monotonic()
        _quick_cpu_times = cpu_times
        _quick_net = net

        memory = psutil.virtual_memory()

        return {
            "cpu": {"percent": cpu},
            "memory": {
                "percent": memory.percent,
                "used": memory.used,
                "total": memory.total,
            },
            "disks": _disks(),
            "network": {
                "sent_per_sec": net_rates["bytes_sent"],
                "recv_per_sec": net_rates["bytes_recv"],
            },
        }


def history() -> list[dict]:
    with _lock:
        return list(_history)
