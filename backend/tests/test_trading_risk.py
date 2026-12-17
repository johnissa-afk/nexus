"""Risk engine, order validation, and order-status alerting."""

import asyncio
from datetime import datetime

import pytest

from app import marketdata, trading


class FakeBroker:
    name = "sim"
    live = False

    def __init__(self, equity=10_000.0, positions=None, blocked=False,
                 last_equity=None, buying_power=None, shorting_enabled=True):
        self._equity = equity
        self._positions = positions or []
        self._blocked = blocked
        self._last_equity = equity if last_equity is None else last_equity
        self._buying_power = equity if buying_power is None else buying_power
        self._shorting_enabled = shorting_enabled

    async def account(self):
        return {
            "equity": self._equity,
            "cash": self._equity,
            "buying_power": self._buying_power,
            "last_equity": self._last_equity,
            "blocked": self._blocked,
            "shorting_enabled": self._shorting_enabled,
            "options_level": 1,
        }

    async def positions(self):
        return self._positions

    async def clock(self):
        return False


@pytest.fixture(autouse=True)
def trading_db(monkeypatch):
    monkeypatch.delenv("TRADING_LIVE_ENABLED", raising=False)
    monkeypatch.delenv("ALPACA_LIVE_KEY_ID", raising=False)
    monkeypatch.delenv("ALPACA_LIVE_SECRET", raising=False)
    trading.init_db()
    trading.release_kill()
    yield
    trading.disable_auto("test cleanup")
    trading.release_kill()


def stock_order(**overrides):
    order = {
        "symbol": "AAPL",
        "asset": "stock",
        "side": "buy",
        "intent": "open",
        "qty": 10,
        "type": "market",
        "limit_price": None,
        "stop_loss": 95.0,
        "take_profit": 110.0,
    }
    order.update(overrides)
    return order


def quote(price=100.0, instrument_type="EQUITY", age=5):
    return {
        "price": price,
        "age_seconds": age,
        "instrument_type": instrument_type,
        "symbol": "AAPL",
    }


def test_normalize_order_upper_cases_and_validates():
    order = trading.normalize_order({
        "symbol": " aapl ", "side": "buy", "qty": 2, "type": "market",
    })
    assert order["symbol"] == "AAPL"
    assert order["qty"] == 2

    with pytest.raises(ValueError):
        trading.normalize_order({"symbol": "AAPL", "side": "hold", "qty": 1})

    with pytest.raises(ValueError):
        trading.normalize_order({"symbol": "AAPL", "side": "buy", "qty": 0})

    with pytest.raises(ValueError):
        trading.normalize_order({
            "symbol": "AAPL", "side": "buy", "qty": 1, "type": "limit",
        })


def test_normalize_order_accepts_occ_option_symbols():
    order = trading.normalize_order({
        "symbol": "aapl261218c00200000",
        "asset": "option",
        "side": "buy",
        "qty": 1,
        "type": "limit",
        "limit_price": 2.5,
    })
    assert order["symbol"] == "AAPL261218C00200000"


def test_valid_entry_passes(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)

    verdict = asyncio.run(trading.evaluate(stock_order(), FakeBroker()))

    assert verdict["ok"], verdict["reasons"]
    assert verdict["estimate"]["risk_dollars"] == 50.0


def test_entry_without_stop_is_blocked(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)

    verdict = asyncio.run(
        trading.evaluate(stock_order(stop_loss=None), FakeBroker())
    )

    assert not verdict["ok"]
    assert any("stop-loss" in reason for reason in verdict["reasons"])


def test_entry_over_risk_limit_is_blocked(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)

    verdict = asyncio.run(
        trading.evaluate(stock_order(stop_loss=80.0, take_profit=None), FakeBroker())
    )

    assert not verdict["ok"]
    assert any("exceeds" in reason for reason in verdict["reasons"])


def test_kill_switch_blocks_new_risk(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)
    trading.engage_kill("test")

    verdict = asyncio.run(trading.evaluate(stock_order(), FakeBroker()))

    assert not verdict["ok"]
    assert any("Kill switch" in reason for reason in verdict["reasons"])


def test_order_notional_has_a_code_level_ceiling():
    ceiling = trading.HARD_CEILINGS["max_order_notional"]

    with pytest.raises(ValueError):
        trading.set_limits({"max_order_notional": ceiling + 1})

    limits = trading.set_limits({"max_order_notional": ceiling})
    assert limits["max_order_notional"] == ceiling


class BrokenSimulator:
    async def check_exits(self):
        error = RuntimeError("broker timed out")
        error.symbol = "AAPL"
        raise error


def test_simulator_exit_failure_is_reported(monkeypatch):
    alerts = []
    events = []
    monkeypatch.setattr(
        trading, "_alert", lambda title, message: alerts.append((title, message))
    )
    monkeypatch.setattr(
        trading, "log_event", lambda level, message: events.append((level, message))
    )

    asyncio.run(trading._check_simulator_exits(BrokenSimulator()))

    assert events
    assert events[0][0] == "error"
    assert "AAPL" in events[0][1]
    assert alerts and alerts[0][0] == "Exit protection failed"
    assert "stop-loss" in alerts[0][1]


def test_closing_without_position_is_blocked():
    verdict = asyncio.run(
        trading.evaluate(stock_order(intent="close", side="sell"), FakeBroker())
    )

    assert not verdict["ok"]
    assert any("no open position" in reason for reason in verdict["reasons"])


def test_connection_test_for_simulator():
    result = asyncio.run(trading.test_connection("sim"))
    assert result["ok"]
    assert result["equity"] == 10_000.0


class FakeAlpaca(trading.AlpacaBroker):
    def __init__(self):
        super().__init__("paper")
        self.status = "accepted"

    async def order_status(self, order_id):
        return self.status


def test_refresh_ledger_alerts_once_on_terminal_status(monkeypatch):
    fake = FakeAlpaca()
    monkeypatch.setitem(trading._BROKERS, "alpaca_paper", fake)
    monkeypatch.setattr(trading, "_mode", "alpaca_paper")

    alerts = []
    monkeypatch.setattr(
        trading, "_alert", lambda title, message: alerts.append((title, message))
    )

    trading.record_order(
        client_order_id="test-order",
        broker="alpaca_paper",
        source="manual",
        symbol="AAPL",
        asset="stock",
        side="buy",
        intent="open",
        qty=2,
        order_type="market",
        status="accepted",
        broker_order_id="broker-1",
    )

    asyncio.run(trading.refresh_ledger())
    assert trading.list_orders(1)[0]["status"] == "accepted"
    assert alerts == []

    fake.status = "filled"
    asyncio.run(trading.refresh_ledger())
    assert trading.list_orders(1)[0]["status"] == "filled"
    assert alerts == [("Order filled", "AAPL: BUY 2 (open) - filled")]

    # A second poll sees the same terminal status and must stay quiet.
    asyncio.run(trading.refresh_ledger())
    assert len(alerts) == 1


# ------------------------------------------------------- safety guard tests


class FakeLiveBroker(FakeBroker):
    name = "alpaca_live"
    live = True
    configured = True


def position(symbol="AAPL", qty=10, value=1_000.0):
    return {"symbol": symbol, "qty": qty, "market_value": value, "asset": "stock"}


def test_live_mode_requires_flag_keys_and_phrase(monkeypatch):
    with pytest.raises(ValueError, match="TRADING_LIVE_ENABLED"):
        trading.set_mode("alpaca_live", "ENABLE LIVE TRADING")

    monkeypatch.setenv("TRADING_LIVE_ENABLED", "true")

    with pytest.raises(ValueError, match="ALPACA_LIVE"):
        trading.set_mode("alpaca_live", "ENABLE LIVE TRADING")

    monkeypatch.setenv("ALPACA_LIVE_KEY_ID", "key")
    monkeypatch.setenv("ALPACA_LIVE_SECRET", "secret")

    with pytest.raises(ValueError, match="ENABLE LIVE TRADING"):
        trading.set_mode("alpaca_live", "yes")

    assert trading.set_mode("alpaca_live", "ENABLE LIVE TRADING") == "alpaca_live"
    assert not trading.auto_state()["enabled"]


def test_live_order_requires_typed_confirmation(monkeypatch):
    monkeypatch.setenv("TRADING_LIVE_ENABLED", "true")
    monkeypatch.setitem(trading._BROKERS, "alpaca_live", FakeLiveBroker())
    monkeypatch.setattr(trading, "_mode", "alpaca_live")
    monkeypatch.setattr(trading, "_alert", lambda *args: None)

    with pytest.raises(trading.OrderRejected) as blocked:
        asyncio.run(trading.submit_order(stock_order(), "manual", ""))

    assert any('"LIVE"' in reason for reason in blocked.value.reasons)
    assert trading.list_orders(1)[0]["status"] == "rejected"


def test_live_order_blocked_when_live_flag_is_off(monkeypatch):
    monkeypatch.setitem(trading._BROKERS, "alpaca_live", FakeLiveBroker())
    monkeypatch.setattr(trading, "_mode", "alpaca_live")
    monkeypatch.setattr(trading, "_alert", lambda *args: None)

    with pytest.raises(trading.OrderRejected) as blocked:
        asyncio.run(trading.submit_order(stock_order(), "manual", "LIVE"))

    assert any("not enabled" in reason for reason in blocked.value.reasons)
    assert trading.list_orders(1)[0]["status"] == "rejected"


def test_auto_order_requires_enabled_auto_trading(monkeypatch):
    monkeypatch.setattr(trading, "_alert", lambda *args: None)

    with pytest.raises(trading.OrderRejected) as blocked:
        asyncio.run(trading.submit_order(stock_order(), "auto"))

    assert any("Auto-trading is not enabled" in reason for reason in blocked.value.reasons)


def test_daily_loss_engages_kill_and_blocks_new_entries(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)

    verdict = asyncio.run(
        trading.evaluate(stock_order(), FakeBroker(equity=9_000, last_equity=10_000))
    )

    assert not verdict["ok"]
    assert any("Daily loss" in reason for reason in verdict["reasons"])
    assert trading.get_kill()["engaged"]


def test_kill_switch_still_allows_closing(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)
    trading.engage_kill("test")

    verdict = asyncio.run(trading.evaluate(
        stock_order(intent="close", side="sell", qty=10),
        FakeBroker(positions=[position()]),
    ))

    assert verdict["ok"], verdict["reasons"]


def test_stale_quote_blocks_entries(monkeypatch):
    class OpenBroker(FakeBroker):
        async def clock(self):
            return True

    async def fake_quote(symbol):
        return quote(age=trading.STALE_QUOTE_SECONDS + 1)

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)

    verdict = asyncio.run(trading.evaluate(stock_order(), OpenBroker()))

    assert not verdict["ok"]
    assert any("old" in reason for reason in verdict["reasons"])


def test_daily_order_cap_blocks_entries(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)
    trading.set_limits({"max_orders_per_day": 1})
    trading.record_order(
        client_order_id="used-cap", broker="sim", source="manual", symbol="MSFT",
        asset="stock", side="buy", intent="open", qty=1, order_type="market",
        status="accepted",
    )

    verdict = asyncio.run(trading.evaluate(stock_order(), FakeBroker()))

    assert not verdict["ok"]
    assert any("Daily order cap" in reason for reason in verdict["reasons"])


def test_position_size_cap_blocks_entries(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)
    trading.set_limits({"max_position_pct": 5})

    verdict = asyncio.run(trading.evaluate(stock_order(qty=10), FakeBroker()))

    assert not verdict["ok"]
    assert any("exceed 5.0% of equity" in reason for reason in verdict["reasons"])


def test_max_open_positions_blocks_entries(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)
    others = [position(symbol=name, value=100.0) for name in ("MSFT", "NVDA", "AMZN", "META", "GOOG")]

    verdict = asyncio.run(trading.evaluate(stock_order(qty=1, stop_loss=99.0), FakeBroker(positions=others)))

    assert not verdict["ok"]
    assert any("Already holding 5 positions" in reason for reason in verdict["reasons"])


def test_buying_power_blocks_entries(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)

    verdict = asyncio.run(trading.evaluate(stock_order(qty=10), FakeBroker(buying_power=100)))

    assert not verdict["ok"]
    assert any("buying power" in reason for reason in verdict["reasons"])


def test_blocked_account_blocks_entries(monkeypatch):
    async def fake_quote(symbol):
        return quote()

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)

    verdict = asyncio.run(trading.evaluate(stock_order(), FakeBroker(blocked=True)))

    assert not verdict["ok"]
    assert any("blocked" in reason for reason in verdict["reasons"])


@pytest.mark.parametrize("key,ceiling", sorted(trading.HARD_CEILINGS.items()))
def test_limits_stay_under_hard_ceilings(key, ceiling):
    with pytest.raises(ValueError, match="hard ceiling"):
        trading.set_limits({key: ceiling + 1})

    limits = trading.set_limits({key: ceiling})
    assert limits[key] == ceiling


@pytest.mark.parametrize("value", [0, -5, "ten"])
def test_limits_reject_bad_values(value):
    with pytest.raises(ValueError):
        trading.set_limits({"max_position_pct": value})


def test_auto_enable_requires_authorization_and_symbols(monkeypatch):
    monkeypatch.setattr(trading, "_alert", lambda *args: None)

    with pytest.raises(ValueError, match="authorize"):
        trading.enable_auto(False)

    with pytest.raises(ValueError, match="at least one symbol"):
        trading.enable_auto(True)

    trading.set_auto_config({"symbols": ["AAPL"]})
    assert trading.enable_auto(True)["enabled"]


def test_auto_enable_blocked_by_kill_switch(monkeypatch):
    monkeypatch.setattr(trading, "_alert", lambda *args: None)
    trading.set_auto_config({"symbols": ["AAPL"]})
    trading.engage_kill("test")

    with pytest.raises(ValueError, match="Kill switch"):
        trading.enable_auto(True)


def test_live_auto_enable_requires_phrase(monkeypatch):
    monkeypatch.setattr(trading, "_alert", lambda *args: None)
    monkeypatch.setenv("TRADING_LIVE_ENABLED", "true")
    monkeypatch.setenv("ALPACA_LIVE_KEY_ID", "key")
    monkeypatch.setenv("ALPACA_LIVE_SECRET", "secret")
    monkeypatch.setitem(trading._BROKERS, "alpaca_live", FakeLiveBroker())
    monkeypatch.setattr(trading, "_mode", "alpaca_live")
    trading.set_auto_config({"symbols": ["AAPL"]})

    with pytest.raises(ValueError, match="AUTO LIVE"):
        trading.enable_auto(True)

    assert trading.enable_auto(True, "AUTO LIVE")["enabled"]


def test_guard_report_lists_blockers(monkeypatch):
    trading.engage_kill("manual")

    report = trading.guard_report()

    assert not report["orders"]["allowed"]
    assert any("Kill switch" in reason for reason in report["orders"]["blockers"])
    assert not report["auto"]["allowed"]
    assert not report["live"]["ready"]
    assert [check["key"] for check in report["live"]["checks"]] == ["flag", "keys"]
    assert report["live"]["confirmation"] == "ENABLE LIVE TRADING"


def test_guard_report_clear_when_safe(monkeypatch):
    monkeypatch.setattr(trading, "_orders_today", lambda broker: 0)

    report = trading.guard_report(
        {"equity": 10_000, "blocked": False, "day_pnl_pct": -0.5}
    )

    assert report["orders"]["allowed"]
    assert report["orders"]["blockers"] == []
    # Auto-trading is still blocked until it has symbols.
    assert not report["auto"]["allowed"]
    assert report["auto"]["blockers"] == ["Add at least one symbol to the auto-trader."]


def test_guard_report_uses_account_state(monkeypatch):
    monkeypatch.setattr(trading, "_orders_today", lambda broker: 0)

    report = trading.guard_report(
        {"equity": 9_700, "blocked": True, "day_pnl_pct": -3.0}
    )

    blockers = " ".join(report["orders"]["blockers"])
    assert "blocked" in blockers
    assert "3.00%" in blockers


def test_auto_config_supports_sma_trend():
    config = trading.set_auto_config({"strategy": "sma_trend", "symbols": ["SPY"]})

    assert config["strategy"] == "sma_trend"
    assert config["params"] == {"fast": 20, "slow": 50, "trend": 200}

    with pytest.raises(ValueError, match="Trend filter"):
        trading.set_auto_config({"params": {"trend": 10}})

    with pytest.raises(ValueError, match="SMA needs"):
        trading.set_auto_config({"params": {"fast": 60, "slow": 50}})


def test_auto_config_api_accepts_sma_trend():
    from app.routers.trading import AutoConfigBody

    assert AutoConfigBody(strategy="sma_trend").strategy == "sma_trend"


def price_bars(closes):
    return [{"t": f"2026-01-{i + 1:02d}", "o": c, "h": c, "l": c, "c": c} for i, c in enumerate(closes)]


def install_bars(monkeypatch, mapping):
    async def fake_get_bars(symbol, range_="1y"):
        value = mapping[symbol]

        if isinstance(value, Exception):
            raise value

        return value

    monkeypatch.setattr(marketdata, "get_bars", fake_get_bars)


def market_filter_config(**extra):
    return trading.set_auto_config({
        "strategy": "sma_cross", "params": {"fast": 2, "slow": 3}, "symbols": ["AAPL"], **extra,
    })


def test_auto_config_market_filter_defaults_and_validation():
    defaults = trading.get_auto_config()
    assert defaults["market_filter"] is False
    assert defaults["market_symbol"] == "SPY" and defaults["market_sma"] == 200

    config = trading.set_auto_config({"market_filter": True, "market_symbol": " qqq ", "market_sma": 150})
    assert config["market_filter"] is True
    assert config["market_symbol"] == "QQQ" and config["market_sma"] == 150

    with pytest.raises(ValueError, match="US stock or ETF"):
        trading.set_auto_config({"market_symbol": "BTC-USD"})

    with pytest.raises(ValueError, match="Market filter SMA"):
        trading.set_auto_config({"market_sma": 5})

    with pytest.raises(ValueError, match="Invalid symbol"):
        trading.set_auto_config({"market_symbol": "not a symbol"})

    assert trading.get_auto_config()["market_symbol"] == "QQQ"


def test_plan_symbol_blocks_new_long_when_market_risk_off(monkeypatch):
    install_bars(monkeypatch, {"AAPL": price_bars(range(1, 27)), "SPY": price_bars(range(26, 1, -1))})
    config = market_filter_config(market_filter=True, market_symbol="SPY", market_sma=20)

    plan = asyncio.run(trading._plan_symbol("AAPL", config, [], False))

    assert plan["target"] == 1
    assert plan["action"] == "blocked"
    assert plan["reason"].startswith("Market risk-off: SPY")
    assert "20-day SMA" in plan["reason"] and "New longs are blocked." in plan["reason"]
    assert plan["market"]["risk_on"] is False


def test_plan_symbol_allows_new_long_when_market_risk_on(monkeypatch):
    install_bars(monkeypatch, {"AAPL": price_bars(range(1, 27)), "SPY": price_bars(range(1, 27))})
    config = market_filter_config(market_filter=True, market_symbol="SPY", market_sma=20)

    plan = asyncio.run(trading._plan_symbol("AAPL", config, [], False))

    assert plan["target"] == 1
    assert plan["action"] == "open_long"
    assert plan["market"]["risk_on"] is True
    assert plan["reason"] == "Bullish signal, no position."


@pytest.mark.parametrize("market_data,expected", [
    (marketdata.MarketDataError("feed down"), "data unavailable"),
    (price_bars([1, 2, 3]), "Not enough SPY history"),
])
def test_plan_symbol_blocks_long_when_market_data_unusable(monkeypatch, market_data, expected):
    install_bars(monkeypatch, {"AAPL": price_bars(range(1, 27)), "SPY": market_data})
    config = market_filter_config(market_filter=True, market_symbol="SPY", market_sma=20)

    plan = asyncio.run(trading._plan_symbol("AAPL", config, [], False))

    assert plan["target"] == 1
    assert plan["action"] == "blocked"
    assert expected in plan["reason"] and plan["reason"].endswith("New longs are blocked.")
    assert plan["market"]["risk_on"] is False


def test_market_filter_does_not_block_exits_or_new_shorts(monkeypatch):
    install_bars(monkeypatch, {"AAPL": price_bars(range(26, 0, -1)), "SPY": price_bars(range(26, 1, -1))})
    trading.set_limits({"allow_short": True})
    config = market_filter_config(market_filter=True, market_symbol="SPY", market_sma=20, allow_short=True)

    closing = asyncio.run(trading._plan_symbol("AAPL", config, [{"symbol": "AAPL", "qty": 5}], False))
    shorting = asyncio.run(trading._plan_symbol("AAPL", config, [], False))

    assert closing["target"] == -1 and closing["action"] == "close"
    assert shorting["target"] == -1 and shorting["action"] == "open_short"


def test_auto_tick_records_market_block_without_placing_order(monkeypatch):
    broker = FakeBroker()

    async def clock():
        return True

    broker.clock = clock
    monkeypatch.setattr(trading, "current_broker", lambda: broker)
    monkeypatch.setattr(trading, "_alert", lambda *args: None)

    async def plan(symbol, config, positions, market_open):
        return {"symbol": symbol, "target": 1, "held": 0.0, "action": "blocked",
                "reason": "Market risk-off: SPY 100.00 is at or below its 200-day SMA 120.00. New longs are blocked."}

    async def should_not_submit(*args, **kwargs):
        raise AssertionError("a blocked plan must never submit an order")

    class FixedDateTime:
        @staticmethod
        def now(tz=None):
            return datetime(2026, 12, 14, 11, 0, tzinfo=tz)

    monkeypatch.setattr(trading, "_plan_symbol", plan)
    monkeypatch.setattr(trading, "submit_order", should_not_submit)
    monkeypatch.setattr(trading, "datetime", FixedDateTime)
    trading.set_auto_config({"symbols": ["AAPL"], "market_filter": True})
    trading.enable_auto(True)

    asyncio.run(trading.auto_tick())

    log = trading.auto_log()
    assert log[0]["action"] == "blocked"
    assert "Market risk-off" in log[0]["detail"]
    assert trading.auto_state()["enabled"]


def test_auto_and_backtest_api_accept_market_filter():
    from app.routers.trading import AutoConfigBody, BacktestBody

    auto = AutoConfigBody(market_filter=True, market_symbol="QQQ", market_sma=150)
    assert (auto.market_filter, auto.market_symbol, auto.market_sma) == (True, "QQQ", 150)

    backtest = BacktestBody(strategy="sma_cross", symbols=["AAPL"], market_filter=True,
                            market_symbol="qqq", market_sma=150)
    assert (backtest.market_filter, backtest.market_symbol, backtest.market_sma) == (True, "qqq", 150)


def test_trading_run_backtest_forwards_market_filter(monkeypatch):
    calls = []

    async def fake_get_bars(symbol, range_="1y"):
        return [{"t": "2026-01-01", "o": 1, "h": 1, "l": 1, "c": 1}] * 2

    def fake_run_backtest(*args, **kwargs):
        calls.append((args, kwargs))
        return {"ok": True}

    monkeypatch.setattr(marketdata, "get_bars", fake_get_bars)
    monkeypatch.setattr(trading.backtest, "run_backtest", fake_run_backtest)

    result = asyncio.run(trading.run_backtest(
        "sma_cross", {"fast": 20, "slow": 50}, ["aapl"], "2y", False, 0.3, True, "qqq", 150,
    ))

    assert result == {"ok": True}
    args, kwargs = calls[0]
    assert list(args[0]) == ["AAPL"]
    assert kwargs["market_filter"] is True
    assert kwargs["market_symbol"] == "QQQ" and kwargs["market_sma"] == 150
    assert len(kwargs["market_bars"]) == 2

    with pytest.raises(ValueError, match="US stock or ETF"):
        asyncio.run(trading.run_backtest(
            "sma_cross", {}, ["AAPL"], "2y", False, 0.3, True, "BTC-USD", 200,
        ))

    with pytest.raises(ValueError, match="Market filter SMA"):
        asyncio.run(trading.run_backtest(
            "sma_cross", {}, ["AAPL"], "2y", False, 0.3, True, "SPY", 5,
        ))

