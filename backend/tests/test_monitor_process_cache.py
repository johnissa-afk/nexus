"""Kernel-less tests for the short-lived top-process cache."""

from types import SimpleNamespace

from app import monitor


class _FakeProcess:
    def __init__(self, pid, name, rss):
        self.pid = pid
        self.info = {
            "pid": pid,
            "name": name,
            "status": "running",
            "memory_info": SimpleNamespace(rss=rss),
            "cpu_times": SimpleNamespace(user=1.0, system=0.5),
        }


def test_process_rows_are_cached_and_cpu_times_come_from_the_single_pass(monkeypatch):
    calls = []
    attrs_seen = []

    def fake_iter(attrs=None):
        if attrs and "cpu_times" in attrs:
            calls.append(1)
            attrs_seen.extend(attrs)
            yield _FakeProcess(1234, "worker.exe", 10 * 1024 * 1024)
        else:
            yield SimpleNamespace(pid=1234)

    monkeypatch.setattr(monitor.psutil, "process_iter", fake_iter)
    monkeypatch.setattr(
        monitor.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=100 * 1024 * 1024),
    )
    monkeypatch.setattr(monitor, "_process_cache", {"at": 0.0, "rows": []})
    monkeypatch.setattr(monitor, "_proc_prev", {})
    monkeypatch.setattr(monitor, "_prev_pruned_at", 1e18)

    first = monitor._processes(1000.0)
    assert [row["pid"] for row in first] == [1234]
    assert "cpu_times" in attrs_seen
    assert "memory_percent" not in attrs_seen
    assert first[0]["memory_percent"] == 10.0
    assert calls == [1]

    first[0]["pid"] = 9999  # callers get copies, not the cached dicts
    second = monitor._processes(1001.0)
    assert second[0]["pid"] == 1234
    assert calls == [1]

    # Once the TTL expires the process table is enumerated again.
    third = monitor._processes(1000.0 + monitor.PROCESS_TTL_SECONDS + 1.0)
    assert [row["pid"] for row in third] == [1234]
    assert calls == [1, 1]
