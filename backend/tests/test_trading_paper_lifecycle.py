"""Paper-trading safeguard validation: simulator lifecycle and Alpaca paper."""

import asyncio

import httpx
import pytest

from app import db, marketdata, trading

SYMBOLS = {"AAPL": 100.0, "MSFT": 200.0}


class Quotes:
    def __init__(self):
        self.prices = dict(SYMBOLS)

    async def get_quote(self, symbol):
        price = self.prices[symbol]
        return {
            "price": price,
            "age_seconds": 5,
            "instrument_type": "EQUITY",
            "symbol": symbol,
        }


@pytest.fixture
def quotes():
    return Quotes()


@pytest.fixture(autouse=True)
def paper_state(monkeypatch, quotes):
    monkeypatch.delenv("TRADING_LIVE_ENABLED", raising=False)
    monkeypatch.delenv("ALPACA_LIVE_KEY_ID", raising=False)
    monkeypatch.delenv("ALPACA_LIVE_SECRET", raising=False)
    trading.init_db()

    with db.connection() as conn:
        conn.execute("DELETE FROM trading_orders")
        conn.execute("DELETE FROM trading_events")
        conn.execute("DELETE FROM trading_sim_positions")
        conn.execute("DELETE FROM trading_auto_runs")
        conn.execute("DELETE FROM trading_state")
        conn.execute("UPDATE trading_sim_account SET cash = 10000 WHERE id = 1")

    trading._mode = "sim"
    trading._auto.update({"enabled": False, "broker": None, "since": None})
    trading._release_lock()

    monkeypatch.setattr(marketdata, "get_quote", quotes.get_quote)
    yield

    trading.disable_auto("test cleanup")
    trading._auto.update({"enabled": False, "broker": None, "since": None})
    trading._release_lock()
    trading._mode = "sim"


def run(coro):
    return asyncio.run(coro)


def order(**overrides):
    body = {
        "symbol": "AAPL",
        "side": "buy",
        "intent": "open",
        "qty": 10,
        "type": "market",
        "stop_loss": 95.0,
        "take_profit": 110.0,
    }
    body.update(overrides)
    return body


def test_sim_long_stop_loss_closes_position_on_next_tick(quotes):
    result = run(trading.submit_order(order()))

    assert result["status"] == "filled"
    positions = run(trading.current_broker().positions())
    assert len(positions) == 1
    position = positions[0]
    assert position["qty"] == 10
    assert position["stop"] == 95.0
    assert position["target"] == 110.0
    assert position["avg_price"] == pytest.approx(100.0 * (1 + trading.SIM_SLIPPAGE))

    quotes.prices["AAPL"] = 94.0
    run(trading.auto_tick())

    assert run(trading.current_broker().positions()) == []
    exit_order = trading.list_orders(1)[0]
    assert exit_order["source"] == "sim-exit"
    assert exit_order["intent"] == "close"
    assert exit_order["side"] == "sell"
    assert exit_order["status"] == "filled"
    assert exit_order["fill_price"] == 94.0
    assert "stop" in exit_order["message"]

    # No kill switch is needed: the simulated stop did its job.
    assert trading.get_kill()["engaged"] is False


def test_sim_long_take_profit_exits_at_the_target(quotes):
    run(trading.submit_order(order()))
    quotes.prices["AAPL"] = 112.0

    run(trading.auto_tick())

    assert run(trading.current_broker().positions()) == []
    exit_order = trading.list_orders(1)[0]
    assert exit_order["fill_price"] == 110.0
    assert "target" in exit_order["message"]


def test_sim_short_stop_loss_closes_short_position(quotes):
    trading.set_limits({"allow_short": True})
    result = run(trading.submit_order(order(side="sell", qty=5, stop_loss=105.0, take_profit=90.0)))

    assert result["status"] == "filled"
    held = run(trading.current_broker().positions())[0]
    assert held["qty"] == -5
    assert held["stop"] == 105.0

    quotes.prices["AAPL"] = 106.0
    run(trading.auto_tick())

    assert run(trading.current_broker().positions()) == []
    exit_order = trading.list_orders(1)[0]
    assert exit_order["side"] == "buy"
    assert exit_order["fill_price"] == 106.0
    assert "stop" in exit_order["message"]


def test_sim_target_holds_position_until_price_reaches_it(quotes):
    run(trading.submit_order(order()))
    quotes.prices["AAPL"] = 109.0

    run(trading.auto_tick())

    assert len(run(trading.current_broker().positions())) == 1


def test_kill_switch_blocks_paper_entry_but_still_allows_exits(quotes):
    run(trading.submit_order(order()))
    trading.engage_kill("manual test")

    with pytest.raises(trading.OrderRejected) as rejected:
        run(trading.submit_order(order(symbol="MSFT", stop_loss=190.0, take_profit=220.0)))

    assert any("Kill switch" in reason for reason in rejected.value.reasons)
    rejected_order = trading.list_orders(1)[0]
    assert rejected_order["status"] == "rejected"
    assert rejected_order["intent"] == "open"

    assert run(trading.close_position("AAPL"))["status"] == "filled"
    assert run(trading.current_broker().positions()) == []
    assert trading.get_kill()["engaged"] is True


def test_flatten_all_closes_every_paper_position_and_arms_kill(quotes):
    run(trading.submit_order(order()))
    run(trading.submit_order(order(symbol="MSFT", qty=2, stop_loss=190.0, take_profit=220.0)))
    assert len(run(trading.current_broker().positions())) == 2

    assert run(trading.flatten_all()) == {"status": "submitted"}

    assert run(trading.current_broker().positions()) == []
    assert trading.get_kill()["engaged"] is True


def test_daily_loss_check_engages_kill_and_disables_auto_on_sim(quotes):
    # First observation fixes the day's starting equity at 10,000.
    assert trading._day_baseline("sim", 10000.0, None) == 10000.0
    trading.set_auto_config({"symbols": ["AAPL"]})
    trading.enable_auto(True)
    assert trading.auto_state()["enabled"] is True

    with db.connection() as conn:
        conn.execute("UPDATE trading_sim_account SET cash = 9700 WHERE id = 1")

    run(trading.check_daily_loss(trading.current_broker()))

    assert trading.get_kill()["engaged"] is True
    assert "Daily loss" in trading.get_kill()["reason"]
    assert trading.auto_state()["enabled"] is False

    with pytest.raises(trading.OrderRejected):
        run(trading.submit_order(order()))


class PaperAlpaca:
    """Paper-only Alpaca stub; the live base URL is never contacted."""

    def __init__(self):
        self.calls = []
        self.bodies = []
        self.stop_leg = True
        self.equity = "10000"
        self.positions = []
        self.cancelled = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        self.calls.append((method, path))

        if path == "/v2/account":
            return httpx.Response(200, json={
                "equity": self.equity, "cash": self.equity,
                "buying_power": self.equity, "last_equity": self.equity,
            })
        if path == "/v2/positions" and method == "GET":
            return httpx.Response(200, json=self.positions)
        if path == "/v2/clock":
            return httpx.Response(200, json={"is_open": True})
        if path == "/v2/orders" and method == "GET":
            return httpx.Response(200, json=[])
        if path == "/v2/orders" and method == "POST":
            import json

            self.bodies.append(json.loads(request.content))
            legs = [{"order_type": "stop"}, {"order_type": "limit"}] if self.stop_leg else [{"order_type": "limit"}]
            return httpx.Response(200, json={"id": "paper-1", "status": "accepted", "legs": legs})
        if path.startswith("/v2/orders/") and method == "DELETE":
            self.cancelled.append(path.rsplit("/", 1)[-1])
            return httpx.Response(204)
        return httpx.Response(404, json={"message": f"unmocked {method} {path}"})


@pytest.fixture
def paper_alpaca(monkeypatch):
    fake = PaperAlpaca()
    monkeypatch.setenv("ALPACA_PAPER_KEY_ID", "paper-key")
    monkeypatch.setenv("ALPACA_PAPER_SECRET", "paper-secret")
    monkeypatch.setattr(trading, "_alpaca_transport", httpx.MockTransport(fake.handler))

    assert trading.set_mode("alpaca_paper") == "alpaca_paper"
    return fake


def test_alpaca_paper_entry_needs_no_live_phrase_and_sends_bracket_stop(paper_alpaca, monkeypatch):
    monkeypatch.setenv("TRADING_LIVE_ENABLED", "false")

    result = run(trading.submit_order(order(), source="manual", confirm=""))

    assert result["status"] == "accepted"
    assert result["broker_order_id"] == "paper-1"
    assert ("POST", "/v2/orders") in paper_alpaca.calls
    body = paper_alpaca.bodies[0]
    assert body["side"] == "buy"
    assert body["time_in_force"] == "gtc"
    assert body["order_class"] == "bracket"
    assert body["stop_loss"] == {"stop_price": "95.00"}
    assert body["take_profit"] == {"limit_price": "110.00"}
    assert trading.get_kill()["engaged"] is False


def test_alpaca_paper_missing_stop_leg_marks_unprotected_and_kills(paper_alpaca):
    paper_alpaca.stop_leg = False

    result = run(trading.submit_order(order(), source="manual", confirm=""))

    assert result["status"] == "accepted"
    assert trading.get_kill()["engaged"] is True
    assert paper_alpaca.cancelled == ["paper-1"]
    ledger = trading.list_orders(1)[0]
    assert ledger["status"] == "UNPROTECTED"
    assert ledger["broker"] == "alpaca_paper"


def test_alpaca_paper_without_stop_is_rejected_before_reaching_broker(paper_alpaca):
    with pytest.raises(trading.OrderRejected) as rejected:
        run(trading.submit_order(order(stop_loss=None)))

    assert any("stop-loss" in reason for reason in rejected.value.reasons)
    assert paper_alpaca.bodies == []


def test_alpaca_paper_failed_close_engages_kill(paper_alpaca, monkeypatch):
    paper_alpaca.positions = [{
        "symbol": "AAPL", "qty": "10", "side": "long", "avg_entry_price": "100",
        "current_price": "100", "market_value": "1000", "unrealized_pl": "0",
    }]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE" and request.url.path == "/v2/positions/AAPL":
            return httpx.Response(403, json={"message": "insufficient qty"})
        return paper_alpaca.handler(request)

    monkeypatch.setattr(trading, "_alpaca_transport", httpx.MockTransport(handler))

    with pytest.raises(trading.OrderRejected):
        run(trading.close_position("AAPL"))

    assert trading.get_kill()["engaged"] is True
