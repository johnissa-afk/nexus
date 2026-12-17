"""FIFO round-trip reconstruction, analytics metrics, and trade journal."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import db, main, marketdata, trade_journal, trading
from app.routers import trading as trading_routes


def order(
    order_id,
    *,
    broker="sim",
    symbol="AAPL",
    asset="stock",
    side="buy",
    intent="open",
    qty=10,
    source="manual",
    status="filled",
    fill_price=100.0,
    ref_price=None,
    stop_loss=None,
    take_profit=None,
    created_at="2026-01-01T15:00:00+00:00",
    filled_at=None,
):
    trading.record_order(
        client_order_id=f"test-{order_id}",
        broker=broker,
        source=source,
        symbol=symbol,
        asset=asset,
        side=side,
        intent=intent,
        qty=qty,
        order_type="market",
        stop_loss=stop_loss,
        take_profit=take_profit,
        ref_price=ref_price,
        fill_price=fill_price,
        status=status,
        created_at=created_at,
        filled_at=filled_at if filled_at is not None else created_at,
    )
    return order_id


@pytest.fixture
def trading_db():
    trading.init_db()
    trading.release_kill()
    yield
    trading.disable_auto("test cleanup")
    trading.release_kill()


def _seed_round_trips():
    # Long winner: +100, risk 5/share, R 2.0.
    order(1, side="buy", qty=10, fill_price=100.0, stop_loss=95.0,
          created_at="2026-01-01T15:00:00+00:00")
    order(2, side="sell", qty=10, intent="close", fill_price=110.0,
          created_at="2026-01-01T16:00:00+00:00")
    # Long loser: -25, risk 5/share, R -1.0.
    order(3, symbol="MSFT", side="buy", qty=5, fill_price=100.0, stop_loss=95.0,
          created_at="2026-01-02T15:00:00+00:00")
    order(4, symbol="MSFT", side="sell", qty=5, intent="close", fill_price=95.0,
          created_at="2026-01-02T15:30:00+00:00")
    # Short winner: +20, risk 5/share, R 1.0.
    order(5, symbol="TSLA", side="sell", qty=4, fill_price=50.0, stop_loss=55.0,
          created_at="2026-01-03T15:00:00+00:00")
    order(6, symbol="TSLA", side="buy", qty=4, intent="close", fill_price=45.0,
          created_at="2026-01-03T17:00:00+00:00")
    # Partial closes: +40 and +120 from one entry.
    order(7, symbol="QQQ", side="buy", qty=10, fill_price=100.0,
          created_at="2026-01-04T15:00:00+00:00")
    order(8, symbol="QQQ", side="sell", qty=4, intent="close", fill_price=110.0,
          created_at="2026-01-04T16:00:00+00:00")
    order(9, symbol="QQQ", side="sell", qty=6, intent="close", fill_price=120.0,
          created_at="2026-01-04T18:00:00+00:00")
    # Legacy row with no fill price falls back to reference and is estimated.
    order(10, symbol="NVDA", side="buy", qty=2, fill_price=None, ref_price=100.0,
          created_at="2026-01-05T15:00:00+00:00")
    order(11, symbol="NVDA", side="sell", qty=2, intent="close", fill_price=None,
          ref_price=105.0, created_at="2026-01-05T16:00:00+00:00")


def test_init_db_adds_fill_columns_and_journal_table(trading_db):
    with db.connection() as conn:
        order_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(trading_orders)")
        }
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }

    assert {"fill_price", "filled_at"} <= order_columns
    assert "trading_journal" in tables


def test_init_db_migrates_a_legacy_orders_table(trading_db):
    with db.connection() as conn:
        conn.execute("DROP TABLE trading_orders")
        conn.execute(
            "CREATE TABLE trading_orders (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "client_order_id TEXT NOT NULL UNIQUE, broker TEXT NOT NULL, "
            "source TEXT NOT NULL, symbol TEXT NOT NULL, asset TEXT NOT NULL, "
            "side TEXT NOT NULL, intent TEXT NOT NULL, qty REAL NOT NULL, "
            "order_type TEXT NOT NULL, limit_price REAL, stop_loss REAL, "
            "take_profit REAL, ref_price REAL, status TEXT NOT NULL, "
            "broker_order_id TEXT, message TEXT, created_at TEXT NOT NULL)"
        )

    trading.init_db()

    with db.connection() as conn:
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(trading_orders)")
        }

    assert {"fill_price", "filled_at"} <= columns


def test_fifo_trades_round_trip_and_pnl(trading_db):
    _seed_round_trips()

    trades, open_lots = trade_journal.build_trades("all")

    assert open_lots == 0
    assert [trade["pnl"] for trade in trades] == [100.0, -25.0, 20.0, 40.0, 120.0, 10.0]
    assert [trade["direction"] for trade in trades] == [
        "long", "long", "short", "long", "long", "long"
    ]

    winner = trades[0]
    assert winner["symbol"] == "AAPL"
    assert winner["entry_price"] == 100.0
    assert winner["exit_price"] == 110.0
    assert winner["pnl_pct"] == 10.0
    assert winner["r_multiple"] == 2.0
    assert winner["hold_seconds"] == 3600
    assert winner["estimated"] is False
    assert winner["trade_key"] == "sim:AAPL:1-2"

    loser = trades[1]
    assert loser["pnl"] == -25.0
    assert loser["r_multiple"] == -1.0

    short = trades[2]
    assert short["direction"] == "short"
    assert short["pnl_pct"] == 10.0
    assert short["r_multiple"] == 1.0

    partials = trades[3:5]
    assert [trade["qty"] for trade in partials] == [4.0, 6.0]
    assert [trade["trade_key"] for trade in partials] == ["sim:QQQ:7-8", "sim:QQQ:7-9"]

    legacy = trades[5]
    assert legacy["pnl"] == 10.0
    assert legacy["estimated"] is True


def test_open_and_ignored_orders_stay_out_of_closed_trades(trading_db):
    order(1, symbol="AAPL", side="buy", qty=3, fill_price=100.0)
    order(2, symbol="AAPL", side="sell", qty=3, fill_price=105.0, status="rejected")
    order(3, symbol="AAPL", side="sell", qty=3, fill_price=105.0, status="pending")
    order(4, symbol="AAPL", side="sell", qty=3, fill_price=105.0, status="UNPROTECTED")

    trades, open_lots = trade_journal.build_trades("all")

    assert trades == []
    assert open_lots == 1


def test_brokers_never_match_each_other(trading_db):
    order(1, broker="sim", side="buy", qty=5, fill_price=100.0)
    order(2, broker="alpaca_paper", side="sell", qty=5, fill_price=200.0)

    trades, open_lots = trade_journal.build_trades("all")

    assert trades == []
    assert open_lots == 2

    # Filling the sim side only closes the sim lot.
    order(3, broker="sim", side="sell", qty=5, fill_price=110.0)

    trades, open_lots = trade_journal.build_trades("all")
    assert [(t["broker"], t["pnl"]) for t in trades] == [("sim", 50.0)]
    assert open_lots == 1


def test_fractional_quantities_do_not_leave_phantom_lots(trading_db):
    # 0.1 + 0.2 does not equal 0.3 exactly in binary floating point.
    order(1, symbol="BTC", asset="crypto", side="buy", qty=0.1, fill_price=100.0)
    order(2, symbol="BTC", asset="crypto", side="buy", qty=0.2, fill_price=110.0)
    order(3, symbol="BTC", asset="crypto", side="sell", qty=0.3, intent="close",
          fill_price=120.0)
    # A genuinely open fractional remainder is still tracked.
    order(4, symbol="ETH", asset="crypto", side="buy", qty=0.1, fill_price=10.0)
    order(5, symbol="ETH", asset="crypto", side="buy", qty=0.2, fill_price=20.0)
    order(6, symbol="ETH", asset="crypto", side="sell", qty=0.1, intent="close",
          fill_price=15.0)

    trades, open_lots = trade_journal.build_trades("all")

    btc = [trade for trade in trades if trade["symbol"] == "BTC"]
    assert [trade["qty"] for trade in btc] == [0.1, 0.2]
    assert [trade["pnl"] for trade in btc] == [2.0, 2.0]
    assert sum(trade["qty"] for trade in btc) == pytest.approx(0.3)

    eth = [trade for trade in trades if trade["symbol"] == "ETH"]
    assert [trade["qty"] for trade in eth] == [0.1]
    assert open_lots == 1


def test_analytics_metrics_and_breakdowns(trading_db):
    _seed_round_trips()

    trade_journal.save_journal_entry(
        "sim:AAPL:1-2", "Clean breakout", ["Breakout", "#breakout", "a+"], 5
    )
    trade_journal.save_journal_entry("sim:MSFT:3-4", "Chased the open", ["mistake"], 2)

    result = trade_journal.analytics("all", 0)
    metrics = result["metrics"]

    assert metrics["trades"] == 6
    assert metrics["wins"] == 5
    assert metrics["losses"] == 1
    assert metrics["win_rate_pct"] == 83.3
    assert metrics["net_pnl"] == 265.0
    assert metrics["gross_profit"] == 290.0
    assert metrics["gross_loss"] == 25.0
    assert metrics["profit_factor"] == 11.6
    assert metrics["expectancy"] == 44.17
    assert metrics["avg_win"] == 58.0
    assert metrics["avg_loss"] == -25.0
    assert metrics["payoff_ratio"] == 2.32
    assert metrics["largest_win"] == 120.0
    assert metrics["largest_loss"] == -25.0
    assert metrics["max_drawdown"] == 25.0
    assert metrics["avg_r"] == 0.67
    assert metrics["r_trades"] == 3
    assert metrics["estimated_trades"] == 1

    assert result["open_lots"] == 0
    assert [point["cumulative"] for point in result["equity_curve"]] == [
        100.0, 75.0, 95.0, 135.0, 255.0, 265.0
    ]
    assert result["equity_curve"][0]["symbol"] == "AAPL"

    by_symbol = {row["symbol"]: row for row in result["by_symbol"]}
    assert by_symbol["AAPL"]["net_pnl"] == 100.0
    assert by_symbol["QQQ"]["trades"] == 2
    assert by_symbol["QQQ"]["net_pnl"] == 160.0
    assert by_symbol["MSFT"]["win_rate_pct"] == 0.0
    assert [row["symbol"] for row in result["by_symbol"]][:2] == ["QQQ", "AAPL"]

    by_direction = {row["direction"]: row for row in result["by_direction"]}
    assert by_direction["short"]["trades"] == 1
    assert by_direction["short"]["net_pnl"] == 20.0

    by_source = {row["source"]: row for row in result["by_source"]}
    assert by_source["manual"]["trades"] == 6

    by_tag = {row["tag"]: row for row in result["by_tag"]}
    assert by_tag["breakout"]["trades"] == 1
    assert by_tag["breakout"]["net_pnl"] == 100.0
    assert by_tag["mistake"]["net_pnl"] == -25.0

    months = {row["month"]: row for row in result["by_month"]}
    assert months["2026-01"]["trades"] == 6
    assert result["note"] == trade_journal.LEDGER_NOTE
    assert result["filters"] == {"broker": "all", "days": 0}


def test_analytics_days_and_broker_filters(trading_db):
    now = datetime.now(timezone.utc)
    recent = (now - timedelta(days=2)).isoformat(timespec="seconds")
    old = (now - timedelta(days=90)).isoformat(timespec="seconds")

    order(1, broker="sim", symbol="OLD", side="buy", fill_price=10.0, created_at=old)
    order(2, broker="sim", symbol="OLD", side="sell", qty=10, fill_price=11.0,
          created_at=old)
    order(3, broker="sim", symbol="NEW", side="buy", fill_price=20.0, created_at=recent)
    order(4, broker="sim", symbol="NEW", side="sell", qty=10, fill_price=19.0,
          created_at=recent)
    order(5, broker="alpaca_paper", symbol="PAPER", side="buy", fill_price=30.0,
          created_at=recent)
    order(6, broker="alpaca_paper", symbol="PAPER", side="sell", qty=10,
          fill_price=33.0, created_at=recent)

    recent_all = trade_journal.analytics("all", 30)
    assert recent_all["metrics"]["trades"] == 2
    assert recent_all["metrics"]["net_pnl"] == 20.0
    assert {row["symbol"] for row in recent_all["by_symbol"]} == {"NEW", "PAPER"}

    sim_only = trade_journal.analytics("sim", 30)
    assert sim_only["metrics"]["trades"] == 1
    assert sim_only["metrics"]["net_pnl"] == -10.0

    paper_only = trade_journal.analytics("alpaca_paper", 0)
    assert paper_only["metrics"]["net_pnl"] == 30.0

    everything = trade_journal.analytics("all", 0)
    assert everything["metrics"]["trades"] == 3
    assert everything["metrics"]["net_pnl"] == 30.0


def test_analytics_with_no_trades_is_empty_not_an_error(trading_db):
    result = trade_journal.analytics("all", 0)

    assert result["metrics"]["trades"] == 0
    assert result["metrics"]["net_pnl"] == 0.0
    assert result["metrics"]["win_rate_pct"] == 0.0
    assert result["metrics"]["profit_factor"] is None
    assert result["metrics"]["expectancy"] is None
    assert result["metrics"]["avg_win"] is None
    assert result["metrics"]["largest_win"] is None
    assert result["metrics"]["max_drawdown"] == 0.0
    assert result["metrics"]["avg_hold_seconds"] is None
    assert result["metrics"]["avg_r"] is None
    assert result["by_symbol"] == []
    assert result["by_tag"] == []
    assert result["equity_curve"] == []


def test_journal_notes_tags_filters_and_delete(trading_db):
    _seed_round_trips()

    saved = trade_journal.save_journal_entry(
        "sim:AAPL:1-2", "  Clean breakout  ", ["Breakout", "#breakout", "A+"], 5
    )
    assert saved["note"] == "Clean breakout"
    assert saved["tags"] == ["breakout", "a+"]
    assert saved["rating"] == 5
    assert saved["created_at"] and saved["updated_at"]

    trade_journal.save_journal_entry("sim:MSFT:3-4", "Chased", ["mistake"], 2)

    listing = trade_journal.journal("all", 0)
    assert listing["total"] == 6
    assert [trade["exit_order_id"] for trade in listing["trades"]] == [
        11, 9, 8, 6, 4, 2
    ]
    assert listing["tags"] == ["a+", "breakout", "mistake"]

    aapl = next(t for t in listing["trades"] if t["trade_key"] == "sim:AAPL:1-2")
    assert aapl["note"] == "Clean breakout"
    assert aapl["tags"] == ["breakout", "a+"]
    assert aapl["rating"] == 5
    assert aapl["has_note"] is True

    plain = next(t for t in listing["trades"] if t["trade_key"] == "sim:TSLA:5-6")
    assert plain["note"] == ""
    assert plain["tags"] == []
    assert plain["rating"] is None
    assert plain["has_note"] is False

    tagged = trade_journal.journal("all", 0, tag="#Breakout")
    assert [t["trade_key"] for t in tagged["trades"]] == ["sim:AAPL:1-2"]

    by_symbol = trade_journal.journal("all", 0, symbol="msft")
    assert [t["trade_key"] for t in by_symbol["trades"]] == ["sim:MSFT:3-4"]

    limited = trade_journal.journal("all", 0, limit=2)
    assert limited["total"] == 6
    assert [t["exit_order_id"] for t in limited["trades"]] == [11, 9]

    updated = trade_journal.save_journal_entry("sim:AAPL:1-2", "Updated", [], None)
    assert updated["tags"] == []
    assert updated["rating"] is None
    assert updated["created_at"] == saved["created_at"]

    cleared = trade_journal.save_journal_entry("sim:AAPL:1-2", "", [], None)
    assert cleared["updated_at"] is None
    assert trade_journal.delete_journal_entry("sim:AAPL:1-2") is False
    assert trade_journal.delete_journal_entry("sim:MSFT:3-4") is True
    assert trade_journal.delete_journal_entry("sim:MSFT:3-4") is False


def test_journal_validation(trading_db):
    with pytest.raises(ValueError, match="24 characters"):
        trade_journal.save_journal_entry("sim:AAPL:1-2", "", ["x" * 25], None)

    with pytest.raises(ValueError, match="12 tags"):
        trade_journal.save_journal_entry(
            "sim:AAPL:1-2", "", [f"tag{index}" for index in range(13)], None
        )

    with pytest.raises(ValueError, match="Rating"):
        trade_journal.save_journal_entry("sim:AAPL:1-2", "note", [], 6)

    with pytest.raises(ValueError, match="Rating"):
        trade_journal.save_journal_entry("sim:AAPL:1-2", "note", [], True)

    with pytest.raises(ValueError, match="Invalid trade key"):
        trade_journal.save_journal_entry("", "note", [], None)

    with pytest.raises(ValueError, match="2000"):
        trade_journal.save_journal_entry("sim:AAPL:1-2", "x" * 2001, [], None)


def test_journal_rejects_unknown_trade_keys(trading_db):
    order(1, symbol="AAPL", side="buy", qty=1, fill_price=100.0)
    order(2, symbol="AAPL", side="sell", qty=1, fill_price=110.0)

    with pytest.raises(ValueError, match="Unknown trade key"):
        trade_journal.save_journal_entry("sim:AAPL:1-9", "Wrong exit", [], None)

    with pytest.raises(ValueError, match="Unknown trade key"):
        trade_journal.save_journal_entry("sim:GHOST:1-2", "No such trade", [], None)

    # Clearing an unknown key stays a harmless no-op and creates no row.
    cleared = trade_journal.save_journal_entry("sim:GHOST:1-2", "", [], None)
    assert cleared["updated_at"] is None
    assert trade_journal.journal("all", 0)["trades"][0]["has_note"] is False

    saved = trade_journal.save_journal_entry("sim:AAPL:1-2", "Real trade", [], None)
    assert saved["note"] == "Real trade"


def test_analytics_and_journal_routes(trading_db, monkeypatch):
    _seed_round_trips()
    monkeypatch.setattr(main.auth, "ENABLED", False)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return {
                "analytics": await client.get("/api/trading/analytics"),
                "analytics_filtered": await client.get(
                    "/api/trading/analytics?broker=sim&days=30"
                ),
                "analytics_bad_broker": await client.get(
                    "/api/trading/analytics?broker=other"
                ),
                "analytics_bad_days": await client.get(
                    "/api/trading/analytics?days=99999"
                ),
                "journal": await client.get("/api/trading/journal"),
                "journal_filtered": await client.get(
                    "/api/trading/journal?symbol=aapl&limit=1"
                ),
                "save": await client.put(
                    "/api/trading/journal/sim:AAPL:1-2",
                    json={
                        "note": "Breakout with volume",
                        "tags": ["Breakout", "a+"],
                        "rating": 4,
                    },
                ),
                "save_bad_rating": await client.put(
                    "/api/trading/journal/sim:AAPL:1-2",
                    json={"note": "x", "tags": [], "rating": 9},
                ),
                "save_bad_tag": await client.put(
                    "/api/trading/journal/sim:AAPL:1-2",
                    json={"note": "x", "tags": ["y" * 25]},
                ),
                "save_unknown": await client.put(
                    "/api/trading/journal/sim:GHOST:1-2",
                    json={"note": "No such trade", "tags": [], "rating": None},
                ),
                "journal_after": await client.get("/api/trading/journal?tag=breakout"),
                "delete": await client.delete("/api/trading/journal/sim:AAPL:1-2"),
                "delete_again": await client.delete(
                    "/api/trading/journal/sim:AAPL:1-2"
                ),
            }

    results = asyncio.run(scenario())

    assert results["analytics"].status_code == 200
    analytics = results["analytics"].json()
    assert analytics["metrics"]["net_pnl"] == 265.0
    assert analytics["filters"] == {"broker": "all", "days": 0}

    assert results["analytics_filtered"].status_code == 200
    assert results["analytics_filtered"].json()["filters"] == {
        "broker": "sim",
        "days": 30,
    }
    assert results["analytics_bad_broker"].status_code == 422
    assert results["analytics_bad_days"].status_code == 422

    assert results["journal"].status_code == 200
    journal = results["journal"].json()
    assert journal["total"] == 6
    assert len(journal["trades"]) == 6

    assert results["journal_filtered"].status_code == 200
    filtered = results["journal_filtered"].json()
    assert filtered["total"] == 1
    assert filtered["trades"][0]["trade_key"] == "sim:AAPL:1-2"
    assert filtered["filters"]["symbol"] == "AAPL"
    assert filtered["filters"]["limit"] == 1

    assert results["save"].status_code == 200
    saved = results["save"].json()
    assert saved["trade_key"] == "sim:AAPL:1-2"
    assert saved["note"] == "Breakout with volume"
    assert saved["tags"] == ["breakout", "a+"]
    assert saved["rating"] == 4

    assert results["save_bad_rating"].status_code == 422
    assert results["save_bad_tag"].status_code == 422
    assert results["save_bad_tag"].json()["detail"] == (
        "Tags must be 24 characters or fewer."
    )
    assert results["save_unknown"].status_code == 422
    assert results["save_unknown"].json()["detail"] == (
        "Unknown trade key; only closed trades can be journalled."
    )

    assert results["journal_after"].status_code == 200
    matched = results["journal_after"].json()["trades"]
    assert [t["note"] for t in matched] == ["Breakout with volume"]

    assert results["delete"].status_code == 200
    assert results["delete"].json() == {"ok": True, "removed": True}
    assert results["delete_again"].status_code == 200
    assert results["delete_again"].json() == {"ok": True, "removed": False}


def test_router_owns_analytics_and_journal_paths():
    owned = {
        (method, route.path)
        for route in trading_routes.router.routes
        for method in route.methods
    }

    assert ("GET", "/api/trading/analytics") in owned
    assert ("GET", "/api/trading/journal") in owned
    assert ("PUT", "/api/trading/journal/{trade_key}") in owned
    assert ("DELETE", "/api/trading/journal/{trade_key}") in owned


class FillBroker:
    name = "sim"
    live = False

    def __init__(self, price):
        self.price = price

    async def account(self):
        return {
            "equity": 10_000.0,
            "cash": 10_000.0,
            "buying_power": 10_000.0,
            "last_equity": 10_000.0,
            "blocked": False,
            "shorting_enabled": True,
            "options_level": 0,
        }

    async def positions(self):
        return []

    async def clock(self):
        return True

    async def place(self, order, ref_price, client_order_id):
        return {
            "id": "fill-1",
            "status": "filled",
            "legs_ok": True,
            "fill_price": self.price,
            "filled_at": "2026-01-01T15:00:05+00:00",
        }


def test_submit_order_records_fill_price_and_time(trading_db, monkeypatch):
    async def fake_quote(symbol):
        return {"price": 100.0, "age_seconds": 2, "instrument_type": "EQUITY",
                "symbol": symbol}

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)
    monkeypatch.setattr(trading, "_alert", lambda *args: None)
    monkeypatch.setitem(trading._BROKERS, "sim", FillBroker(100.25))
    monkeypatch.setattr(trading, "_mode", "sim")

    result = asyncio.run(trading.submit_order({
        "symbol": "AAPL", "asset": "stock", "side": "buy", "intent": "open",
        "qty": 1, "type": "market", "limit_price": None, "stop_loss": 95.0,
        "take_profit": None,
    }))

    assert result["status"] == "filled"
    row = trading.list_orders(1)[0]
    assert row["fill_price"] == 100.25
    assert row["filled_at"] == "2026-01-01T15:00:05+00:00"


def test_refresh_ledger_uses_dict_status_fill_details(trading_db, monkeypatch):
    class DetailBroker(trading.AlpacaBroker):
        def __init__(self):
            super().__init__("paper")

        async def order_status(self, order_id):
            return {
                "status": "filled",
                "fill_price": 123.45,
                "filled_at": "2026-01-02T15:00:00+00:00",
            }

    monkeypatch.setitem(trading._BROKERS, "alpaca_paper", DetailBroker())
    monkeypatch.setattr(trading, "_mode", "alpaca_paper")
    monkeypatch.setattr(trading, "_alert", lambda *args: None)

    trading.record_order(
        client_order_id="detail-order",
        broker="alpaca_paper",
        source="manual",
        symbol="AAPL",
        asset="stock",
        side="buy",
        intent="open",
        qty=2,
        order_type="market",
        status="accepted",
        broker_order_id="broker-2",
        ref_price=120.0,
    )

    asyncio.run(trading.refresh_ledger())

    row = trading.list_orders(1)[0]
    assert row["status"] == "filled"
    assert row["fill_price"] == 123.45
    assert row["filled_at"] == "2026-01-02T15:00:00+00:00"

    trades, _open_lots = trade_journal.build_trades("all")
    assert trades == []


def test_sim_close_records_fill_price(trading_db, monkeypatch):
    with db.connection() as conn:
        conn.execute(
            "INSERT INTO trading_sim_positions (symbol, qty, avg_price, stop, target) "
            "VALUES ('AAPL', 5, 100.0, 90.0, 120.0)"
        )

    async def fake_quote(symbol):
        return {"price": 110.0, "age_seconds": 1, "instrument_type": "EQUITY",
                "symbol": symbol}

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)
    monkeypatch.setattr(trading, "_alert", lambda *args: None)
    monkeypatch.setattr(trading, "_mode", "sim")

    result = asyncio.run(trading.close_position("AAPL"))

    assert result["status"] == "filled"
    row = trading.list_orders(1)[0]
    assert row["intent"] == "close"
    assert row["fill_price"] == pytest.approx(110.0 * (1 - trading.SIM_SLIPPAGE))
    assert row["filled_at"]
