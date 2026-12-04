"""Risk engine, order validation, and order-status alerting."""

import asyncio

import pytest

from app import marketdata, trading


class FakeBroker:
    name = "sim"

    def __init__(self, equity=10_000.0, positions=None, blocked=False):
        self._equity = equity
        self._positions = positions or []
        self._blocked = blocked

    async def account(self):
        return {
            "equity": self._equity,
            "cash": self._equity,
            "buying_power": self._equity,
            "last_equity": self._equity,
            "blocked": self._blocked,
            "shorting_enabled": True,
            "options_level": 1,
        }

    async def positions(self):
        return self._positions

    async def clock(self):
        return False


@pytest.fixture(autouse=True)
def trading_db():
    trading.init_db()
    trading.release_kill()
    yield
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
