"""QA scan comparison returns finding-level detail and guards bad baselines."""

import json

import pytest

from app import qa
from app.db import connection

URL = "https://example.com"


def _finding(fid, title, severity="medium", category="seo", count=1):
    return {
        "id": fid,
        "title": title,
        "severity": severity,
        "category": category,
        "detail": "detail",
        "fix": "fix",
        "count": count,
        "details": [],
        "pages": [],
    }


def _report(scan_id, claimed_at, score, findings, counts=None):
    return {
        "scan_id": scan_id,
        "url": URL,
        "started_at": claimed_at,
        "finished_at": claimed_at,
        "score": score,
        "grade": "B",
        "scores": {"seo": score},
        "counts": counts or {"high": 0, "medium": 0, "low": 0, "info": 0},
        "findings": findings,
        "pages": [],
        "requests": 1,
        "duration_s": 1,
        "notes": [],
        "comparison": None,
    }


def _insert(scan_id, claimed_at, score, findings, status="done", counts=None):
    qa.init_db()
    report = _report(scan_id, claimed_at, score, findings, counts)

    with connection() as conn:
        conn.execute(
            "INSERT INTO qa_scans (id, url, status, score, started_at, finished_at, report) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                scan_id,
                URL,
                status,
                score if status == "done" else None,
                claimed_at,
                claimed_at,
                json.dumps(report) if status == "done" else None,
            ),
        )

    return report


def test_auto_comparison_lists_new_and_fixed_findings():
    _insert(
        "old1", "2026-12-01T10:00:00+00:00", 70,
        [
            _finding("seo_meta", "Missing meta description"),
            _finding("perf_gzip", "HTML is not compressed", "low", "performance"),
        ],
        counts={"high": 0, "medium": 1, "low": 1, "info": 0},
    )
    current = _insert(
        "new1", "2026-12-08T10:00:00+00:00", 85,
        [
            _finding("seo_meta", "Missing meta description"),
            _finding("sec_hsts", "HSTS header missing", "high", "security"),
        ],
        counts={"high": 1, "medium": 1, "low": 0, "info": 0},
    )

    comparison = qa.compare_scans(current["scan_id"])

    assert comparison["previous_scan_id"] == "old1"
    assert comparison["delta"] == 15
    assert comparison["new_ids"] == ["sec_hsts"]
    assert comparison["fixed_ids"] == ["perf_gzip"]
    assert comparison["new"][0] == {
        "id": "sec_hsts",
        "title": "HSTS header missing",
        "severity": "high",
        "category": "security",
        "count": 1,
    }
    assert comparison["fixed"][0]["title"] == "HTML is not compressed"
    assert comparison["previous_counts"]["low"] == 1
    assert comparison["current_counts"]["high"] == 1


def test_explicit_previous_scan_is_used():
    _insert("old1", "2026-12-01T10:00:00+00:00", 60, [_finding("a", "Alpha")])
    _insert("old2", "2026-12-05T10:00:00+00:00", 80, [_finding("b", "Beta")])
    current = _insert("new1", "2026-12-08T10:00:00+00:00", 90, [_finding("b", "Beta")])

    comparison = qa.compare_scans(current["scan_id"], previous_id="old1")

    assert comparison["previous_scan_id"] == "old1"
    assert comparison["delta"] == 30
    assert comparison["new"][0]["title"] == "Beta"
    assert comparison["fixed"][0]["title"] == "Alpha"


def test_first_scan_has_no_comparison():
    current = _insert("new1", "2026-12-08T10:00:00+00:00", 90, [])

    assert qa.compare_scans(current["scan_id"]) is None


def test_incomplete_baseline_is_rejected():
    _insert("old1", "2026-12-01T10:00:00+00:00", 0, [], status="error")
    current = _insert("new1", "2026-12-08T10:00:00+00:00", 90, [])

    with pytest.raises(qa.ScanError, match="did not complete"):
        qa.compare_scans(current["scan_id"], previous_id="old1")


def test_running_scan_cannot_be_compared():
    current = _insert("new1", "2026-12-08T10:00:00+00:00", 0, [], status="running")

    with pytest.raises(qa.ScanError, match="completed"):
        qa.compare_scans(current["scan_id"])


def test_unknown_scan_is_rejected():
    qa.init_db()

    with pytest.raises(qa.ScanError, match="not found"):
        qa.compare_scans("nope")


def test_get_scan_upgrades_legacy_id_only_comparison():
    _insert(
        "old1", "2026-12-01T10:00:00+00:00", 70,
        [_finding("perf_gzip", "HTML is not compressed", "low", "performance")],
    )
    report = _insert(
        "new1", "2026-12-08T10:00:00+00:00", 85,
        [_finding("sec_hsts", "HSTS header missing", "high", "security")],
    )
    report["comparison"] = {
        "previous_scan_id": "old1",
        "previous_started_at": "2026-12-01T10:00:00+00:00",
        "previous_score": 70,
        "delta": 15,
        "new": ["sec_hsts"],
        "fixed": ["perf_gzip"],
    }

    with connection() as conn:
        conn.execute(
            "UPDATE qa_scans SET report = ? WHERE id = ?",
            (json.dumps(report), "new1"),
        )

    scan = qa.get_scan("new1")

    assert scan["report"]["comparison"]["new"][0]["title"] == "HSTS header missing"
    assert scan["report"]["comparison"]["fixed"][0]["title"] == "HTML is not compressed"


def test_legacy_id_lists_still_render_in_exports():
    report = _report(
        "new1", "2026-12-08T10:00:00+00:00", 85,
        [_finding("sec_hsts", "HSTS header missing", "high", "security")],
    )
    report["comparison"] = {
        "previous_started_at": "2026-12-01T10:00:00+00:00",
        "previous_score": 70,
        "delta": 15,
        "new": ["sec_hsts"],
        "fixed": ["perf_gzip"],
    }
    scan = {"report": report, "ai_summary": None}

    markdown = qa.to_markdown(scan)
    html = qa.to_html(scan)
    pdf = qa.to_pdf(scan)

    assert "New issues: sec_hsts" in markdown
    assert "Fixed: perf_gzip" in markdown
    assert "HSTS" not in html or "sec_hsts" in html
    assert pdf.startswith(b"%PDF-")


def test_detailed_comparison_renders_titles_not_dicts():
    report = _report(
        "new1", "2026-12-08T10:00:00+00:00", 85,
        [_finding("sec_hsts", "HSTS header missing", "high", "security")],
    )
    report["comparison"] = {
        "previous_started_at": "2026-12-01T10:00:00+00:00",
        "previous_score": 70,
        "delta": 15,
        "new": [{"id": "sec_hsts", "title": "HSTS header missing", "severity": "high"}],
        "fixed": [{"id": "perf_gzip", "title": "HTML is not compressed", "severity": "low"}],
    }
    scan = {"report": report, "ai_summary": None}

    markdown = qa.to_markdown(scan)
    html = qa.to_html(scan)

    assert "HSTS header missing" in markdown
    assert "HTML is not compressed" in markdown
    assert "HSTS header missing" in html
    assert "{'id'" not in markdown
    assert "{'id'" not in html
