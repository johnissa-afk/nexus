"""Strategy backtester built to try to break a strategy, not flatter it.

Conventions:
- A signal is computed at a bar's close; the position changes at the NEXT
  bar's open (no lookahead).
- Costs are charged per side on every position change.
- Parameters are judged on an out-of-sample window (last 30%), never the
  in-sample window they were developed on.
- Verdicts follow: No edge / Inconclusive / Shadow candidate. "Shadow
  candidate" means paper-trade it next, not "go live".
"""

import math
from statistics import mean, pstdev

from .marketdata import atr as atr_series, rsi, sma

STRATEGIES = ("sma_cross", "sma_trend", "rsi_reversion")
DEFAULT_PARAMS = {
    "sma_cross": {"fast": 20, "slow": 50},
    "sma_trend": {"fast": 20, "slow": 50, "trend": 200},
    "rsi_reversion": {"period": 14, "low": 30, "high": 70},
}
OOS_FRACTION = 0.30
MIN_COST_ROUND_TRIP = 0.30  # percent
MIN_TRADES = 100
MIN_WINDOW_DAYS = 270
MIN_SENSITIVITY = 6  # of 9 neighbouring parameter sets must stay profitable


def clean_params(strategy: str, params: dict | None) -> dict:
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy: {strategy}")

    merged = dict(DEFAULT_PARAMS[strategy])

    for key, value in (params or {}).items():
        if key in merged and isinstance(value, (int, float)):
            merged[key] = int(value)

    if strategy in ("sma_cross", "sma_trend"):
        if not (2 <= merged["fast"] < merged["slow"] <= 400):
            raise ValueError("SMA needs 2 <= fast < slow <= 400.")

        if strategy == "sma_trend" and not (20 <= merged["trend"] <= 400):
            raise ValueError("Trend filter needs 20 <= trend <= 400.")
    else:
        if not (2 <= merged["period"] <= 100):
            raise ValueError("RSI period must be 2-100.")
        if not (1 <= merged["low"] < 50 < merged["high"] <= 99):
            raise ValueError("RSI needs low < 50 < high.")

    return merged


def targets(strategy: str, params: dict, closes: list[float], allow_short: bool) -> list[int]:
    """Desired position (-1, 0, 1) after each bar's close."""
    out = [0] * len(closes)

    if strategy in ("sma_cross", "sma_trend"):
        fast, slow = sma(closes, params["fast"]), sma(closes, params["slow"])
        trend = sma(closes, params["trend"]) if strategy == "sma_trend" else None

        for index in range(len(closes)):
            if fast[index] is None or slow[index] is None:
                continue

            if trend is not None:
                if trend[index] is None:
                    continue

                up, down = closes[index] > trend[index], closes[index] < trend[index]
            else:
                up = down = True

            if fast[index] > slow[index] and up:
                out[index] = 1
            elif fast[index] < slow[index] and down and allow_short:
                out[index] = -1

        return out

    values = rsi(closes, params["period"])
    state = 0

    for index in range(len(closes)):
        value = values[index]

        if value is not None:
            if state == 0:
                if value < params["low"]:
                    state = 1
                elif allow_short and value > params["high"]:
                    state = -1
            elif state == 1 and value > 50:
                state = 0
            elif state == -1 and value < 50:
                state = 0

        out[index] = state

    return out


def current_target(strategy: str, params: dict, closes: list[float], allow_short: bool) -> int:
    return targets(strategy, params, closes, allow_short)[-1] if closes else 0


def simulate(bars: list[dict], strategy: str, params: dict, allow_short: bool, cost_side: float) -> dict:
    """Returns per-bar returns and closed trades for one symbol."""
    closes = [bar["c"] for bar in bars]
    desired = targets(strategy, params, closes, allow_short)
    returns = [0.0] * len(bars)
    trades: list[dict] = []
    trade_factor = 1.0
    trade_entry = 0

    for index in range(1, len(bars)):
        new = desired[index - 1]
        old = desired[index - 2] if index >= 2 else 0
        prev_close, open_, close = bars[index - 1]["c"], bars[index]["o"], bars[index]["c"]

        if new == old:
            factor = 1 + old * (close / prev_close - 1)
            trade_factor *= factor if old else 1
            returns[index] = factor - 1
            continue

        close_factor = 1.0

        if old:
            close_factor = 1 + old * (open_ / prev_close - 1) - cost_side
            trade_factor *= close_factor
            trades.append({"side": old, "entry_i": trade_entry, "exit_i": index, "ret": trade_factor - 1})

        open_factor = 1.0

        if new:
            open_factor = (1 - cost_side) * (1 + new * (close / open_ - 1))
            trade_factor = open_factor
            trade_entry = index

        returns[index] = close_factor * open_factor - 1

    held_at_end = desired[-2] if len(desired) >= 2 else 0

    if held_at_end:
        trades.append({"side": held_at_end, "entry_i": trade_entry, "exit_i": len(bars) - 1,
                       "ret": trade_factor * (1 - cost_side) - 1})

    return {"returns": returns, "trades": trades}


def simulate_managed(bars: list[dict], strategy: str, params: dict, allow_short: bool, cost_side: float,
                     atr_mult: float = 2.0, reward_risk: float = 2.0,
                     risk_pct: float = 1.0, max_position_pct: float = 10.0) -> dict:
    """Mirrors the live auto-trader: ATR stop, reward:risk target, risk-based sizing.

    - Decision at bar i uses data through bar i-1; entry at bar i's open.
    - Stop and target are checked inside the bar; if both could trigger, the stop wins.
    - A gap through the stop fills at the open. Stop fills pay one extra side of cost.
    - Like the live bot, one action per symbol per bar: an exit on a bar is not
      followed by a re-entry until the next bar.
    - Position size = risk_pct of equity over the stop distance, capped at max_position_pct.
    - Returns are on total equity; trade 'ret' is the equity impact of that trade.
    """
    n = len(bars)
    desired = targets(strategy, params, [b["c"] for b in bars], allow_short)
    atrs = atr_series(bars)
    returns = [0.0] * n
    trades: list[dict] = []
    pos = None

    def seg(side, frac, start, end):
        return 1 + frac * side * (end / start - 1)

    for i in range(1, n):
        o, h, l, c = bars[i]["o"], bars[i]["h"], bars[i]["l"], bars[i]["c"]
        factor, acted = 1.0, False

        def close_out(price, reason, extra_cost=0.0):
            nonlocal pos, factor
            leg = seg(pos["side"], pos["frac"], pos["ref"], price) - pos["frac"] * (cost_side + extra_cost)
            factor *= leg
            pos["tf"] *= leg
            trades.append({"side": pos["side"], "entry_i": pos["entry_i"], "exit_i": i,
                           "ret": pos["tf"] - 1, "reason": reason})
            pos = None

        def intraday(start_price):
            """Resolve stop/target within the bar. Returns True if the position closed."""
            nonlocal factor, pos
            side = pos["side"]
            stop_hit = l <= pos["stop"] if side > 0 else h >= pos["stop"]
            target_hit = h >= pos["target"] if side > 0 else l <= pos["target"]

            if stop_hit:
                pos["ref"] = start_price
                close_out(pos["stop"], "stop", extra_cost=cost_side)
                return True

            if target_hit:
                pos["ref"] = start_price
                close_out(pos["target"], "target")
                return True

            return False

        if pos:
            side = pos["side"]

            if desired[i - 1] != side:
                close_out(o, "signal")
                acted = True
            elif (side > 0 and o <= pos["stop"]) or (side < 0 and o >= pos["stop"]):
                close_out(o, "stop", extra_cost=cost_side)
                acted = True
            elif (side > 0 and o >= pos["target"]) or (side < 0 and o <= pos["target"]):
                close_out(o, "target")
                acted = True
            else:
                gap = seg(side, pos["frac"], pos["ref"], o)
                factor *= gap
                pos["tf"] *= gap
                pos["ref"] = o

                if intraday(o):
                    acted = True
                else:
                    move = seg(side, pos["frac"], o, c)
                    factor *= move
                    pos["tf"] *= move
                    pos["ref"] = c

        if pos is None and not acted and desired[i - 1] != 0 and atrs[i - 1]:
            side = desired[i - 1]
            distance = atr_mult * atrs[i - 1]
            frac = min(risk_pct / 100 / (distance / o), max_position_pct / 100) if distance > 0 else 0.0

            if frac > 0 and (side > 0 or allow_short):
                pos = {"side": side, "frac": frac, "entry_i": i, "ref": o, "tf": 1 - frac * cost_side,
                       "stop": o - side * distance, "target": o + side * distance * reward_risk}
                factor *= 1 - frac * cost_side

                if not intraday(o):
                    move = seg(side, frac, o, c)
                    factor *= move
                    pos["tf"] *= move
                    pos["ref"] = c

        returns[i] = factor - 1

    if pos:
        leg = 1 - pos["frac"] * cost_side
        pos["tf"] *= leg
        trades.append({"side": pos["side"], "entry_i": pos["entry_i"], "exit_i": n - 1,
                       "ret": pos["tf"] - 1, "reason": "end"})
        returns[-1] = (1 + returns[-1]) * leg - 1

    return {"returns": returns, "trades": trades}


def _profit_factor(trades: list[dict]) -> float | None:
    wins = sum(t["ret"] for t in trades if t["ret"] > 0)
    losses = -sum(t["ret"] for t in trades if t["ret"] < 0)

    if losses == 0:
        return None if wins == 0 else float("inf")

    return wins / losses


def _metrics(returns: list[float], trades: list[dict]) -> dict:
    equity, peak, drawdown = 1.0, 1.0, 0.0

    for value in returns:
        equity *= 1 + value
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)

    deviation = pstdev(returns) if len(returns) > 1 else 0.0
    profit_factor = _profit_factor(trades)
    wins = sum(1 for t in trades if t["ret"] > 0)

    return {
        "total_return_pct": round((equity - 1) * 100, 2),
        "max_drawdown_pct": round(drawdown * 100, 2),
        "sharpe": round(mean(returns) / deviation * math.sqrt(252), 2) if deviation else 0.0,
        "trades": len(trades),
        "win_rate_pct": round(wins / len(trades) * 100, 1) if trades else 0.0,
        "profit_factor": None if profit_factor is None else (999.0 if profit_factor == float("inf") else round(profit_factor, 2)),
        "avg_trade_pct": round(mean(t["ret"] for t in trades) * 100, 2) if trades else 0.0,
    }


def _split(result: dict, split: int) -> tuple[dict, dict]:
    ins = {"returns": result["returns"][:split], "trades": [t for t in result["trades"] if t["entry_i"] < split]}
    oos = {"returns": result["returns"][split:], "trades": [t for t in result["trades"] if t["entry_i"] >= split]}
    return ins, oos


def _neighbours(strategy: str, params: dict) -> list[dict]:
    out = []

    if strategy in ("sma_cross", "sma_trend"):
        for fast_scale in (0.8, 1.0, 1.2):
            for slow_scale in (0.8, 1.0, 1.2):
                fast = max(2, round(params["fast"] * fast_scale))
                slow = max(fast + 1, round(params["slow"] * slow_scale))
                out.append({"fast": fast, "slow": slow, **({"trend": params["trend"]} if "trend" in params else {})})
    else:
        for period_shift in (-4, 0, 4):
            for low_shift in (-5, 0, 5):
                out.append({
                    "period": max(2, params["period"] + period_shift),
                    "low": min(45, max(5, params["low"] + low_shift)),
                    "high": params["high"],
                })

    return out


def run_backtest(
    series: dict[str, list[dict]],
    strategy: str,
    params: dict | None = None,
    allow_short: bool = False,
    cost_round_trip_pct: float = 0.30,
    managed: bool = False,
    atr_mult: float = 2.0,
    reward_risk: float = 2.0,
    risk_pct: float = 1.0,
    max_position_pct: float = 10.0,
) -> dict:
    params = clean_params(strategy, params)
    cost_side = max(0.0, cost_round_trip_pct) / 100 / 2
    if managed:
        def sim(bars, prm, short, cost):
            return simulate_managed(bars, strategy, prm, short, cost, atr_mult, reward_risk, risk_pct, max_position_pct)
    else:
        def sim(bars, prm, short, cost):
            return simulate(bars, strategy, prm, short, cost)

    per_symbol, base_results, stress_results, splits = [], [], [], []
    window_days = 0

    for symbol, bars in series.items():
        if len(bars) < 120:
            raise ValueError(f"{symbol}: need at least 120 daily bars (got {len(bars)}).")

        split = int(len(bars) * (1 - OOS_FRACTION))
        base = sim(bars, params, allow_short, cost_side)
        stress = sim(bars, params, allow_short, cost_side * 2)
        ins, oos = _split(base, split)
        window_days = max(window_days, len(bars))
        hold = bars[-1]["c"] / bars[split]["c"] - 1

        per_symbol.append({
            "symbol": symbol,
            "bars": len(bars),
            "from": bars[0]["t"],
            "to": bars[-1]["t"],
            "in_sample": _metrics(ins["returns"], ins["trades"]),
            "out_of_sample": _metrics(oos["returns"], oos["trades"]),
            "buy_hold_oos_pct": round(hold * 100, 2),
        })
        base_results.append(base)
        stress_results.append(stress)
        splits.append(split)

    def pooled(results: list[dict], part: str) -> float:
        trades = []

        for result, split in zip(results, splits):
            ins, oos = _split(result, split)
            trades.extend((ins if part == "is" else oos)["trades"])

        factor = _profit_factor(trades)
        return 0.0 if factor is None else min(factor, 999.0)

    pf_is, pf_oos = pooled(base_results, "is"), pooled(base_results, "oos")
    pf_stress = pooled(stress_results, "oos")
    total_trades = sum(len(r["trades"]) for r in base_results)
    oos_trades = sum(len(_split(r, s)[1]["trades"]) for r, s in zip(base_results, splits))
    profitable = sum(1 for row in per_symbol if row["out_of_sample"]["total_return_pct"] > 0)
    beat_hold = sum(
        1 for row in per_symbol
        if row["out_of_sample"]["total_return_pct"] > row["buy_hold_oos_pct"]
    )

    sensitivity = 0

    for neighbour in _neighbours(strategy, params):
        results = [sim(bars, neighbour, allow_short, cost_side) for bars in series.values()]

        if pooled(results, "oos") > 1.0:
            sensitivity += 1

    checks = [
        {"check": "Costs charged (>= 0.30% round trip)", "result": "pass" if cost_round_trip_pct >= MIN_COST_ROUND_TRIP else "fail",
         "note": f"{cost_round_trip_pct:.2f}% round trip assumed"},
        {"check": "Profitable out-of-sample (profit factor > 1)", "result": "pass" if pf_oos > 1 else "fail",
         "note": f"OOS profit factor {pf_oos:.2f}, in-sample {pf_is:.2f}"},
        {"check": "Survives 2x costs", "result": "pass" if pf_stress > 1 else "fail",
         "note": f"OOS profit factor {pf_stress:.2f} at {cost_round_trip_pct * 2:.2f}% round trip"},
        {"check": f"Enough trades (>= {MIN_TRADES})", "result": "pass" if total_trades >= MIN_TRADES else "fail",
         "note": f"{total_trades} trades total, {oos_trades} out-of-sample. Under {MIN_TRADES}, win rate and Sharpe are noisy."},
        {"check": f"Long enough window (>= {MIN_WINDOW_DAYS} bars)", "result": "pass" if window_days >= MIN_WINDOW_DAYS else "fail",
         "note": f"{window_days} daily bars"},
        {"check": "Holds across symbols", "result": "not testable" if len(series) < 2 else ("pass" if profitable / len(series) >= 0.6 else "fail"),
         "note": f"{profitable} of {len(series)} profitable out-of-sample"},
        {"check": f"Stable to parameter changes (>= {MIN_SENSITIVITY} of 9)", "result": "pass" if sensitivity >= MIN_SENSITIVITY else "fail",
         "note": f"{sensitivity} of 9 neighbouring parameter sets stay profitable out-of-sample"},
        {"check": "Beats buy-and-hold out-of-sample", "result": "pass" if beat_hold * 2 > len(series) else "fail",
         "note": f"beat buy-and-hold on {beat_hold} of {len(series)} symbols"},
    ]

    if pf_oos < 1.0:
        verdict, reason = "No edge", "Out-of-sample profit factor is below 1.0 after costs."
    elif len(series) >= 2 and profitable <= 1:
        verdict, reason = "No edge", "Profitable on at most one symbol; edge does not generalise."
    elif all(c["result"] == "pass" for c in checks):
        verdict, reason = "Shadow candidate", "Passed every check. Paper trade it next; this is not evidence for live money."
    else:
        failed = [c["check"] for c in checks if c["result"] == "fail"]
        verdict, reason = "Inconclusive", "Positive after costs but not proven: " + "; ".join(failed) + "."

    return {
        "strategy": strategy,
        "params": params,
        "allow_short": allow_short,
        "managed": managed,
        "cost_round_trip_pct": cost_round_trip_pct,
        "verdict": verdict,
        "reason": reason,
        "checks": checks,
        "symbols": per_symbol,
        "pooled": {"pf_in_sample": round(pf_is, 2), "pf_out_of_sample": round(pf_oos, 2),
                   "pf_out_of_sample_2x_cost": round(pf_stress, 2), "trades": total_trades},
        "note": ("Matches the live auto-trader: ATR stop, reward:risk target and risk-based sizing. " if managed
                 else "Unmanaged: always fully invested, no stops or targets (not what the live bot trades). ")
                + "Signals trade at the next bar's open. Past performance does not predict future results.",
    }
