"""Derived round-trip trade history, performance analytics, and trade journal.

Realized P&L is reconstructed FIFO from NEXUS's local trading_orders ledger.
It uses the recorded fill price when one was captured and otherwise falls back
to the pre-trade reference price (flagged as estimated). It is gross of fees and
not a broker statement: exits filled directly at the broker, such as bracket
stop/target legs, are not in the local ledger.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from .db import connection

SCHEMA = """
CREATE TABLE IF NOT EXISTS trading_journal (
    trade_key  TEXT PRIMARY KEY,
    note       TEXT NOT NULL DEFAULT '',
    tags       TEXT NOT NULL DEFAULT '[]',
    rating     INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

MAX_NOTE = 2000
MAX_TAGS = 12
MAX_TAG_LEN = 24
MAX_TRADE_KEY = 160
BROKERS = ("all", "sim", "alpaca_paper", "alpaca_live")
QTY_EPS = 1e-9

LEDGER_NOTE = (
    "Realized P&L is reconstructed from NEXUS's local order ledger using FIFO "
    "and is gross of commissions and fees. Trades marked estimated used the "
    "pre-trade reference price because no fill price was captured. Exits filled "
    "directly at the broker, such as bracket stop or target legs, are not in "
    "the ledger and are not included."
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_ts(value) -> datetime | None:
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    return parsed


def _round(value, digits: int = 2):
    return None if value is None else round(float(value), digits)


def _entry_payload(row) -> dict:
    try:
        tags = json.loads(row["tags"] or "[]")
    except (TypeError, ValueError):
        tags = []

    if not isinstance(tags, list):
        tags = []

    return {
        "trade_key": row["trade_key"],
        "note": row["note"] or "",
        "tags": [str(tag) for tag in tags],
        "rating": row["rating"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)


def _journal_entries() -> dict[str, dict]:
    with connection() as conn:
        rows = conn.execute("SELECT * FROM trading_journal").fetchall()

    return {row["trade_key"]: _entry_payload(row) for row in rows}


def _clean_tags(tags) -> list[str]:
    cleaned: list[str] = []

    for raw in tags or []:
        tag = " ".join(str(raw or "").strip().lstrip("#").split()).lower()

        if not tag:
            continue

        if len(tag) > MAX_TAG_LEN:
            raise ValueError(f"Tags must be {MAX_TAG_LEN} characters or fewer.")

        if tag not in cleaned:
            cleaned.append(tag)

    if len(cleaned) > MAX_TAGS:
        raise ValueError(f"Use {MAX_TAGS} tags or fewer.")

    return cleaned


def known_trade_keys(broker: str = "all") -> set[str]:
    """Trade keys for closed round trips currently derivable from the ledger."""
    trades, _open_lots = build_trades(broker)
    return {trade["trade_key"] for trade in trades}


def save_journal_entry(
    trade_key: str,
    note: str = "",
    tags: list[str] | None = None,
    rating: int | None = None,
) -> dict:
    key = str(trade_key or "").strip()

    if not key or len(key) > MAX_TRADE_KEY:
        raise ValueError("Invalid trade key.")

    note = str(note or "").strip()

    if len(note) > MAX_NOTE:
        raise ValueError(f"Note must be {MAX_NOTE} characters or fewer.")

    cleaned_tags = _clean_tags(tags)

    if rating is not None:
        if isinstance(rating, bool) or not isinstance(rating, int) or not 1 <= rating <= 5:
            raise ValueError("Rating must be a whole number from 1 to 5.")

    if not note and not cleaned_tags and rating is None:
        delete_journal_entry(key)
        return {
            "trade_key": key,
            "note": "",
            "tags": [],
            "rating": None,
            "created_at": None,
            "updated_at": None,
        }

    if key not in known_trade_keys("all"):
        raise ValueError("Unknown trade key; only closed trades can be journalled.")

    now = _now()

    with connection() as conn:
        conn.execute(
            "INSERT INTO trading_journal (trade_key, note, tags, rating, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(trade_key) DO UPDATE SET note = excluded.note, "
            "tags = excluded.tags, rating = excluded.rating, updated_at = excluded.updated_at",
            (key, note, json.dumps(cleaned_tags), rating, now, now),
        )
        row = conn.execute(
            "SELECT * FROM trading_journal WHERE trade_key = ?", (key,)
        ).fetchone()

    return _entry_payload(row)


def delete_journal_entry(trade_key: str) -> bool:
    key = str(trade_key or "").strip()

    if not key:
        return False

    with connection() as conn:
        cursor = conn.execute(
            "DELETE FROM trading_journal WHERE trade_key = ?", (key,)
        )
        return cursor.rowcount > 0


def _order_price(row) -> tuple[float | None, bool]:
    """Return (price, estimated). Recorded fills are exact; references are not."""
    fill_price = row["fill_price"]

    if fill_price is not None and float(fill_price) > 0:
        return float(fill_price), False

    for field in ("ref_price", "limit_price"):
        value = row[field]

        if value is not None and float(value) > 0:
            return float(value), True

    return None, False


def _ledger_rows(broker: str | None) -> list:
    query = (
        "SELECT id, broker, source, symbol, asset, side, intent, qty, stop_loss, "
        "take_profit, ref_price, limit_price, fill_price, filled_at, created_at "
        "FROM trading_orders WHERE status = 'filled'"
    )
    params: list[str] = []

    if broker and broker != "all":
        query += " AND broker = ?"
        params.append(broker)

    query += " ORDER BY created_at ASC, id ASC"

    with connection() as conn:
        return conn.execute(query, tuple(params)).fetchall()


def build_trades(broker: str = "all") -> tuple[list[dict], int]:
    """Match filled ledger orders FIFO into closed round-trip trades."""
    lots: dict[tuple, deque] = defaultdict(deque)
    trades: list[dict] = []

    for row in _ledger_rows(broker):
        price, estimated = _order_price(row)

        if price is None:
            continue

        signed = float(row["qty"]) if row["side"] == "buy" else -float(row["qty"])

        if abs(signed) <= QTY_EPS:
            continue

        key = (row["broker"], row["symbol"], row["asset"])
        queue = lots[key]
        remaining = signed
        at = row["filled_at"] or row["created_at"]

        while (
            abs(remaining) > QTY_EPS
            and queue
            and (queue[0]["qty"] > 0) != (remaining > 0)
        ):
            lot = queue[0]
            closed = min(abs(lot["qty"]), abs(remaining))

            if lot["qty"] > 0:
                direction = "long"
                pnl = (price - lot["price"]) * closed
            else:
                direction = "short"
                pnl = (lot["price"] - price) * closed

            entry_notional = lot["price"] * closed
            pnl_pct = pnl / entry_notional * 100 if entry_notional else 0.0
            stop = lot.get("stop_loss")
            risk_per_unit = None

            if stop is not None:
                if direction == "long" and stop < lot["price"]:
                    risk_per_unit = lot["price"] - stop
                elif direction == "short" and stop > lot["price"]:
                    risk_per_unit = stop - lot["price"]

            r_multiple = (
                pnl / (risk_per_unit * closed) if risk_per_unit and closed else None
            )
            entry_at = lot["at"]
            entry_dt, exit_dt = _parse_ts(entry_at), _parse_ts(at)
            hold_seconds = (
                max(0, int((exit_dt - entry_dt).total_seconds()))
                if entry_dt and exit_dt
                else None
            )
            trade_key = f"{row['broker']}:{row['symbol']}:{lot['order_id']}-{row['id']}"

            trades.append({
                "trade_key": trade_key,
                "broker": row["broker"],
                "symbol": row["symbol"],
                "asset": row["asset"],
                "direction": direction,
                "qty": _round(closed, 6),
                "entry_price": _round(lot["price"], 4),
                "exit_price": _round(price, 4),
                "entry_at": entry_at,
                "exit_at": at,
                "hold_seconds": hold_seconds,
                "pnl": _round(pnl, 2),
                "pnl_pct": _round(pnl_pct, 2),
                "r_multiple": _round(r_multiple, 2),
                "entry_source": lot["source"],
                "exit_source": row["source"],
                "entry_order_id": lot["order_id"],
                "exit_order_id": row["id"],
                "stop_loss": stop,
                "take_profit": lot.get("take_profit"),
                "estimated": bool(estimated or lot["estimated"]),
            })

            lot_left = abs(lot["qty"]) - closed
            remaining_left = abs(remaining) - closed
            lot["qty"] = (
                math.copysign(lot_left, lot["qty"]) if lot_left > QTY_EPS else 0.0
            )
            remaining = (
                math.copysign(remaining_left, remaining)
                if remaining_left > QTY_EPS
                else 0.0
            )

            if lot["qty"] == 0:
                queue.popleft()

        if abs(remaining) > QTY_EPS:
            queue.append({
                "qty": remaining,
                "price": price,
                "at": at,
                "order_id": row["id"],
                "source": row["source"],
                "stop_loss": row["stop_loss"],
                "take_profit": row["take_profit"],
                "estimated": estimated,
            })

    open_lots = sum(len(queue) for queue in lots.values())
    return trades, open_lots


def _attach_entries(trades: list[dict], entries: dict[str, dict]) -> None:
    for trade in trades:
        entry = entries.get(trade["trade_key"])
        trade["note"] = entry["note"] if entry else ""
        trade["tags"] = entry["tags"] if entry else []
        trade["rating"] = entry["rating"] if entry else None
        trade["journalled_at"] = entry["updated_at"] if entry else None
        trade["has_note"] = bool(
            trade["note"] or trade["tags"] or trade["rating"] is not None
        )


def _cutoff(days: int) -> datetime | None:
    if not days:
        return None

    return datetime.now(timezone.utc) - timedelta(days=days)


def _filter_days(trades: list[dict], days: int) -> list[dict]:
    cutoff = _cutoff(days)

    if cutoff is None:
        return trades

    kept = []

    for trade in trades:
        exited = _parse_ts(trade["exit_at"])

        if exited is not None and exited >= cutoff:
            kept.append(trade)

    return kept


def _group(trades: list[dict], label_name: str, buckets: dict) -> list[dict]:
    rows = []

    for label, items in buckets.items():
        wins = sum(1 for t in items if t["pnl"] > 0)
        losses = sum(1 for t in items if t["pnl"] < 0)
        decided = wins + losses
        rows.append({
            label_name: label,
            "trades": len(items),
            "wins": wins,
            "losses": losses,
            "win_rate_pct": _round(wins / decided * 100 if decided else 0.0, 1),
            "net_pnl": _round(sum(t["pnl"] for t in items), 2),
        })

    rows.sort(key=lambda row: (-row["net_pnl"], -row["trades"], str(row[label_name])))
    return rows


def _metrics(trades: list[dict]) -> dict:
    count = len(trades)
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] < 0]
    scratches = count - len(wins) - len(losses)
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    net = sum(t["pnl"] for t in trades)
    decided = len(wins) + len(losses)
    avg_win = gross_profit / len(wins) if wins else None
    avg_loss = gross_loss / len(losses) if losses else None
    r_values = [t["r_multiple"] for t in trades if t["r_multiple"] is not None]
    holds = [t["hold_seconds"] for t in trades if t["hold_seconds"] is not None]

    cumulative = 0.0
    peak = 0.0
    max_drawdown = 0.0

    for trade in trades:
        cumulative += trade["pnl"]
        peak = max(peak, cumulative)
        max_drawdown = max(max_drawdown, peak - cumulative)

    return {
        "trades": count,
        "wins": len(wins),
        "losses": len(losses),
        "scratches": scratches,
        "win_rate_pct": _round(len(wins) / decided * 100 if decided else 0.0, 1),
        "net_pnl": _round(net, 2),
        "gross_profit": _round(gross_profit, 2),
        "gross_loss": _round(gross_loss, 2),
        "profit_factor": (
            _round(gross_profit / gross_loss, 2)
            if gross_loss > 0
            else None
        ),
        "expectancy": _round(net / count, 2) if count else None,
        "avg_win": _round(avg_win, 2),
        "avg_loss": _round(-avg_loss, 2) if avg_loss is not None else None,
        "payoff_ratio": (
            _round(avg_win / avg_loss, 2) if avg_win is not None and avg_loss else None
        ),
        "largest_win": _round(max((t["pnl"] for t in wins), default=None), 2),
        "largest_loss": _round(min((t["pnl"] for t in losses), default=None), 2),
        "max_drawdown": _round(max_drawdown, 2),
        "avg_hold_seconds": int(sum(holds) / len(holds)) if holds else None,
        "avg_r": _round(sum(r_values) / len(r_values), 2) if r_values else None,
        "r_trades": len(r_values),
        "estimated_trades": sum(1 for t in trades if t["estimated"]),
    }


def analytics(broker: str = "all", days: int = 0) -> dict:
    broker = broker if broker in BROKERS else "all"
    trades, open_lots = build_trades(broker)
    trades = _filter_days(trades, days)
    entries = _journal_entries()
    _attach_entries(trades, entries)

    by_symbol: dict[str, list] = defaultdict(list)
    by_source: dict[str, list] = defaultdict(list)
    by_broker: dict[str, list] = defaultdict(list)
    by_direction: dict[str, list] = defaultdict(list)
    by_month: dict[str, list] = defaultdict(list)
    by_tag: dict[str, list] = defaultdict(list)

    for trade in trades:
        by_symbol[trade["symbol"]].append(trade)
        by_source[trade["entry_source"]].append(trade)
        by_broker[trade["broker"]].append(trade)
        by_direction[trade["direction"]].append(trade)
        exited = _parse_ts(trade["exit_at"])
        month = exited.strftime("%Y-%m") if exited else str(trade["exit_at"])[:7]
        by_month[month].append(trade)

        for tag in trade["tags"]:
            by_tag[tag].append(trade)

    equity_curve = []
    cumulative = 0.0

    for index, trade in enumerate(trades, start=1):
        cumulative += trade["pnl"]
        equity_curve.append({
            "index": index,
            "at": trade["exit_at"],
            "symbol": trade["symbol"],
            "trade_key": trade["trade_key"],
            "pnl": _round(trade["pnl"], 2),
            "cumulative": _round(cumulative, 2),
        })

    months = _group(trades, "month", by_month)
    months.sort(key=lambda row: row["month"], reverse=True)

    return {
        "metrics": _metrics(trades),
        "by_symbol": _group(trades, "symbol", by_symbol),
        "by_source": _group(trades, "source", by_source),
        "by_broker": _group(trades, "broker", by_broker),
        "by_direction": _group(trades, "direction", by_direction),
        "by_month": months,
        "by_tag": _group(trades, "tag", by_tag),
        "equity_curve": equity_curve,
        "open_lots": open_lots,
        "filters": {"broker": broker, "days": days},
        "note": LEDGER_NOTE,
    }


def journal(
    broker: str = "all",
    days: int = 0,
    symbol: str | None = None,
    tag: str | None = None,
    limit: int = 100,
) -> dict:
    broker = broker if broker in BROKERS else "all"
    result, _open_lots = build_trades(broker)
    result = _filter_days(result, days)
    entries = _journal_entries()
    _attach_entries(result, entries)

    symbol_filter = (symbol or "").strip().upper()

    if symbol_filter:
        result = [trade for trade in result if trade["symbol"].upper() == symbol_filter]

    tag_filter = " ".join((tag or "").strip().lstrip("#").split()).lower()

    if tag_filter:
        result = [trade for trade in result if tag_filter in trade["tags"]]

    all_tags = sorted({
        entry_tag
        for entry in entries.values()
        for entry_tag in entry["tags"]
    })
    total = len(result)
    page = list(reversed(result))[:limit]

    return {
        "trades": page,
        "total": total,
        "tags": all_tags,
        "filters": {
            "broker": broker,
            "days": days,
            "symbol": symbol_filter or None,
            "tag": tag_filter or None,
            "limit": limit,
        },
        "note": LEDGER_NOTE,
    }
