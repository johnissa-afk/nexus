"""QA report exports render without a live scan."""

from app import qa

SCAN = {
    "ai_summary": "The site is in good shape. Fix the missing description next.",
    "report": {
        "scan_id": "abc123",
        "url": "https://example.com",
        "started_at": "2026-12-11T10:00:00+00:00",
        "score": 82,
        "grade": "B",
        "scores": {"security": 90, "accessibility": 75, "seo": 88},
        "requests": 12,
        "duration_s": 3.2,
        "pages": ["https://example.com/", "https://example.com/about"],
        "counts": {"high": 0, "medium": 1, "low": 1, "info": 0},
        "findings": [
            {
                "id": "seo_meta_description",
                "category": "seo",
                "severity": "medium",
                "title": "Missing meta description",
                "detail": "Search engines may pick their own snippet.",
                "fix": "Add a unique meta description to each page.",
                "count": 2,
                "details": ["/", "/about"],
                "pages": ["https://example.com/", "https://example.com/about"],
            },
            {
                "id": "perf_no_compression",
                "category": "performance",
                "severity": "low",
                "title": "HTML is not compressed",
                "detail": "Enable gzip or Brotli.",
                "fix": "Turn on compression at the server or CDN.",
                "count": 1,
                "details": [],
                "pages": [],
            },
        ],
        "notes": ["Crawled 2 pages and checked 12 requests."],
        "comparison": {
            "previous_started_at": "2026-12-04T09:00:00+00:00",
            "delta": 4,
            "new": ["Missing meta description"],
            "fixed": [],
        },
    },
}


def test_pdf_export_is_a_valid_pdf():
    data = qa.to_pdf(SCAN)

    assert data.startswith(b"%PDF-")
    assert len(data) > 800


def test_pdf_export_handles_a_clean_report():
    clean = {
        "report": {
            **SCAN["report"],
            "findings": [],
            "notes": [],
            "comparison": None,
        }
    }

    data = qa.to_pdf(clean)

    assert data.startswith(b"%PDF-")


def test_html_and_markdown_exports_still_render():
    html = qa.to_html(SCAN)
    markdown = qa.to_markdown(SCAN)

    assert "Website QA report" in html
    assert "Missing meta description" in html
    assert "# Website QA Report" in markdown
    assert "Missing meta description" in markdown
