"""Trend points and the week-over-week comparison."""

from datetime import datetime, timedelta, timezone

from app import trends


def test_history_compares_with_the_closest_week_old_point():
    trends.init_db()
    now = datetime.now(timezone.utc)

    trends.save_point(
        captured_at=now - timedelta(days=8),
        security_open=9,
        qa_score=62,
        portfolio_equity=10000,
    )
    trends.save_point(
        captured_at=now - timedelta(days=2),
        security_open=7,
        qa_score=70,
        portfolio_equity=10250,
    )
    trends.save_point(
        captured_at=now,
        security_open=4,
        qa_score=78,
        portfolio_equity=10400,
    )

    data = trends.history(30)

    assert len(data["points"]) == 3
    assert data["latest"]["security_open"] == 4
    assert data["has_week_baseline"] is True
    assert data["deltas"]["security_open"] == -5
    assert data["deltas"]["qa_score"] == 16
    assert data["deltas"]["portfolio_equity"] == 400


def test_history_without_points_is_empty():
    trends.init_db()
    data = trends.history(7)

    assert data["points"] == []
    assert data["latest"] is None
    assert all(value is None for value in data["deltas"].values())


def test_save_point_ignores_non_numeric_values():
    trends.init_db()
    point = trends.save_point(security_open="not a number", qa_score=80)

    assert point["security_open"] is None
    assert point["qa_score"] == 80
