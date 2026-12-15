"""Mechanics of the managed backtest (ATR stop, target, risk sizing) on hand-built bars."""

import math

import pytest

from app import backtest


def bar(o, h, l, c):
    return {"t": "x", "o": o, "h": h, "l": l, "c": c}


CALM = bar(100, 101, 99, 100)


@pytest.fixture
def rig(monkeypatch):
    """Always bullish, ATR fixed at 2 (4% stop at price 100). risk 1% over a 4% stop -> 25% position."""
    monkeypatch.setattr(backtest, "targets", lambda strategy, params, closes, short: [1] * len(closes))
    monkeypatch.setattr(backtest, "atr_series", lambda bars: [2.0] * len(bars))

    def run(bars, cost=0.0, **kw):
        kw.setdefault("max_position_pct", 100.0)
        return backtest.simulate_managed(bars, "sma_cross", {}, False, cost, **kw)

    return run


def test_stop_loses_about_risk_pct(rig):
    result = rig([CALM, CALM, bar(100, 101, 95, 97), CALM])
    stop = result["trades"][0]
    assert stop["reason"] == "stop"
    assert stop["ret"] == pytest.approx(-0.01, abs=1e-6)


def test_target_gains_reward_risk_times_risk(rig):
    result = rig([CALM, bar(100, 109, 99, 108)])
    assert result["trades"][0]["reason"] == "target"
    assert result["trades"][0]["ret"] == pytest.approx(0.02, abs=1e-6)


def test_stop_wins_when_stop_and_target_both_in_range(rig):
    result = rig([CALM, bar(100, 110, 90, 100)])
    assert result["trades"][0]["reason"] == "stop"


def test_gap_through_stop_fills_at_the_open_not_the_stop(rig):
    result = rig([CALM, CALM, bar(90, 91, 89, 90)])
    trade = result["trades"][0]
    assert trade["reason"] == "stop"
    assert trade["ret"] == pytest.approx(0.25 * -0.10, abs=1e-6)  # worse than -1%


def test_position_cap_limits_size(rig):
    capped = rig([CALM, bar(100, 101, 95, 97)], max_position_pct=10.0)
    assert capped["trades"][0]["ret"] == pytest.approx(-0.004, abs=1e-6)  # 10% of a 4% stop


def test_stop_fills_pay_extra_slippage_but_targets_do_not(rig):
    free_stop = rig([CALM, bar(100, 101, 95, 97)])["trades"][0]["ret"]
    paid_stop = rig([CALM, bar(100, 101, 95, 97)], cost=0.002)["trades"][0]["ret"]
    free_tp = rig([CALM, bar(100, 109, 99, 108)])["trades"][0]["ret"]
    paid_tp = rig([CALM, bar(100, 109, 99, 108)], cost=0.002)["trades"][0]["ret"]
    assert free_stop - paid_stop == pytest.approx(0.25 * 0.002 * 3, abs=1e-5)  # entry + exit + stop extra
    assert free_tp - paid_tp == pytest.approx(0.25 * 0.002 * 2, abs=1e-5)  # entry + exit


def test_no_reentry_on_the_bar_that_stopped_out(rig):
    result = rig([CALM, bar(100, 101, 95, 97), CALM, CALM])
    assert [t["entry_i"] for t in result["trades"][:2]] == [1, 2]
    assert result["trades"][0]["exit_i"] == 1


def test_signal_flip_exits_at_open_and_waits_a_bar(monkeypatch):
    monkeypatch.setattr(backtest, "targets", lambda s, p, c, short: [1, 1, 0, 0, 0, 0])
    monkeypatch.setattr(backtest, "atr_series", lambda bars: [2.0] * len(bars))
    result = backtest.simulate_managed([CALM] * 6, "sma_cross", {}, False, 0.0, max_position_pct=100.0)
    assert [t["reason"] for t in result["trades"]] == ["signal"]
    assert result["trades"][0]["exit_i"] == 3


def test_equity_curve_matches_trade_results(rig):
    bars = [CALM, bar(100, 109, 99, 108), CALM, bar(100, 101, 95, 97), CALM, CALM]
    result = rig(bars, cost=0.001)
    curve = math.prod(1 + r for r in result["returns"])
    trades = math.prod(1 + t["ret"] for t in result["trades"])
    assert curve == pytest.approx(trades, rel=1e-9)


def test_managed_flag_changes_what_run_backtest_simulates():
    import random
    random.seed(3)
    price, bars = 100.0, []

    for _ in range(400):
        o = price * (1 + random.gauss(0, 0.003))
        c = o * (1 + random.gauss(0.0005, 0.012))
        bars.append({"t": "x", "o": o, "h": max(o, c) * 1.004, "l": min(o, c) * 0.996, "c": c})
        price = c

    plain = backtest.run_backtest({"A": bars}, "sma_cross")
    managed = backtest.run_backtest({"A": bars}, "sma_cross", managed=True)
    assert plain["managed"] is False and managed["managed"] is True
    assert plain["symbols"][0]["out_of_sample"] != managed["symbols"][0]["out_of_sample"]
    assert managed["symbols"][0]["in_sample"]["max_drawdown_pct"] < plain["symbols"][0]["in_sample"]["max_drawdown_pct"] + 50


def test_trend_filter_only_buys_above_the_trend_average():
    closes = [100 - i * 0.2 for i in range(250)] + [60 + i * 0.5 for i in range(80)]  # long fall, then a rally
    plain = backtest.targets("sma_cross", {"fast": 5, "slow": 20}, closes, False)
    filtered = backtest.targets("sma_trend", {"fast": 5, "slow": 20, "trend": 200}, closes, False)
    sma200 = backtest.sma(closes, 200)

    assert all(not f or (sma200[i] is not None and closes[i] > sma200[i]) for i, f in enumerate(filtered))
    assert sum(filtered) < sum(plain)  # it skips the early rally still below the 200-day average


def test_trend_filter_has_no_lookahead():
    closes = [100 + (i % 17) - 0.05 * i for i in range(400)]
    full = backtest.targets("sma_trend", {"fast": 5, "slow": 20, "trend": 100}, closes, False)
    cut = backtest.targets("sma_trend", {"fast": 5, "slow": 20, "trend": 100}, closes[:300], False)
    assert full[:300] == cut


def test_trend_params_validated_and_kept_in_neighbours():
    assert backtest.clean_params("sma_trend", None)["trend"] == 200

    with pytest.raises(ValueError):
        backtest.clean_params("sma_trend", {"trend": 5})

    assert all(n["trend"] == 200 for n in backtest._neighbours("sma_trend", {"fast": 20, "slow": 50, "trend": 200}))
