"""Live-path safety tests against a mocked Alpaca API. No network, no real money."""

import asyncio
import json

import httpx
import pytest

from app import marketdata, trading


class Alpaca:
    """Tiny fake Alpaca. Records calls; behaviour is set per test."""

    def __init__(self):
        self.calls = []
        self.equity = "10000"
        self.last_equity = "10000"
        self.positions = []
        self.stop_leg = True
        self.post_timeout = False
        self.lookup_fails = False
        self.cancel_fails = False
        self.delete_position_fails = False
        self.open_orders = [{"id": "stop-1"}]

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        self.calls.append((method, path))

        if path == "/v2/account":
            return httpx.Response(200, json={"equity": self.equity, "cash": self.equity,
                                             "buying_power": self.equity, "last_equity": self.last_equity})
        if path == "/v2/positions" and method == "GET":
            return httpx.Response(200, json=self.positions)
        if path == "/v2/clock":
            return httpx.Response(200, json={"is_open": True})
        if path == "/v2/orders" and method == "POST":
            if self.post_timeout:
                raise httpx.ReadTimeout("timeout", request=request)
            legs = [{"order_type": "stop"}, {"order_type": "limit"}] if self.stop_leg else [{"order_type": "limit"}]
            return httpx.Response(200, json={"id": "ord-1", "status": "accepted", "legs": legs})
        if path == "/v2/orders:by_client_order_id":
            if self.lookup_fails:
                return httpx.Response(404, json={"message": "not found"})
            return httpx.Response(200, json={"id": "ord-1", "status": "accepted", "legs": [{"order_type": "stop"}]})
        if path == "/v2/orders" and method == "GET":
            return httpx.Response(200, json=self.open_orders)
        if path.startswith("/v2/orders/") and method == "DELETE":
            if self.cancel_fails:
                return httpx.Response(500, json={"message": "boom"})
            return httpx.Response(204)
        if path.startswith("/v2/positions/") and method == "DELETE":
            if self.delete_position_fails:
                return httpx.Response(403, json={"message": "insufficient qty"})
            return httpx.Response(200, json={"id": "close-1", "status": "accepted"})
        return httpx.Response(404, json={"message": f"unmocked {method} {path}"})


@pytest.fixture
def alpaca(monkeypatch):
    fake = Alpaca()
    monkeypatch.setattr(trading, "_alpaca_transport", httpx.MockTransport(fake.handler))
    monkeypatch.setenv("TRADING_LIVE_ENABLED", "true")
    monkeypatch.setenv("ALPACA_LIVE_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_LIVE_SECRET", "s")

    async def fake_quote(symbol):
        return {"price": 100.0, "age_seconds": 5, "instrument_type": "EQUITY", "symbol": symbol}

    monkeypatch.setattr(marketdata, "get_quote", fake_quote)
    trading.init_db()
    trading.release_kill()
    trading._mode = "sim"
    trading._auto.update({"enabled": False, "broker": None, "since": None})
    yield fake
    trading.disable_auto("test cleanup")
    trading.release_kill()
    trading._mode = "sim"


def go_live():
    trading.set_mode("alpaca_live", "ENABLE LIVE TRADING")


def order(**kw):
    body = {"symbol": "AAPL", "side": "buy", "intent": "open", "qty": 5, "type": "market",
            "stop_loss": 95.0, "take_profit": 110.0}
    body.update(kw)
    return body


def run(coro):
    return asyncio.run(coro)


def posted(fake):
    return [c for c in fake.calls if c == ("POST", "/v2/orders")]


def test_live_needs_exact_phrase_and_env(alpaca, monkeypatch):
    with pytest.raises(ValueError):
        trading.set_mode("alpaca_live", "enable live trading")

    monkeypatch.setenv("TRADING_LIVE_ENABLED", "false")

    with pytest.raises(ValueError):
        trading.set_mode("alpaca_live", "ENABLE LIVE TRADING")


def test_live_manual_order_needs_LIVE_confirmation(alpaca):
    go_live()

    with pytest.raises(trading.OrderRejected):
        run(trading.submit_order(order(), source="manual", confirm=""))

    assert posted(alpaca) == []


def test_live_entry_with_stop_leg_is_accepted(alpaca):
    go_live()
    result = run(trading.submit_order(order(), source="manual", confirm="LIVE"))
    assert result["status"] == "accepted"
    assert len(posted(alpaca)) == 1


def test_missing_stop_leg_marks_unprotected_kills_and_cancels(alpaca):
    go_live()
    alpaca.stop_leg = False
    run(trading.submit_order(order(), source="manual", confirm="LIVE"))

    assert trading.get_kill()["engaged"]
    assert ("DELETE", "/v2/orders/ord-1") in alpaca.calls
    assert trading.list_orders(1)[0]["status"] == "UNPROTECTED"


def test_failed_cancel_of_unprotected_order_is_logged_critical(alpaca):
    go_live()
    alpaca.stop_leg = False
    alpaca.cancel_fails = True
    run(trading.submit_order(order(), source="manual", confirm="LIVE"))

    events = " ".join(e["message"] for e in trading.list_events(10))
    assert "could not cancel the unprotected order" in events


def test_timeout_never_resends_and_unknown_outcome_is_flagged(alpaca):
    go_live()
    alpaca.post_timeout = True
    alpaca.lookup_fails = True

    with pytest.raises(trading.OrderRejected):
        run(trading.submit_order(order(), source="manual", confirm="LIVE"))

    assert len(posted(alpaca)) == 1
    assert trading.list_orders(1)[0]["status"] == "unknown"


def test_timeout_then_lookup_finds_order_without_resend(alpaca):
    go_live()
    alpaca.post_timeout = True
    result = run(trading.submit_order(order(), source="manual", confirm="LIVE"))

    assert result["broker_order_id"] == "ord-1"
    assert len(posted(alpaca)) == 1


def test_daily_loss_blocks_entry_and_engages_kill(alpaca):
    go_live()
    alpaca.equity, alpaca.last_equity = "9700", "10000"

    with pytest.raises(trading.OrderRejected):
        run(trading.submit_order(order(), source="manual", confirm="LIVE"))

    assert trading.get_kill()["engaged"]
    assert posted(alpaca) == []


def test_order_above_hard_notional_cap_is_rejected(alpaca):
    go_live()

    with pytest.raises(trading.OrderRejected):
        run(trading.submit_order(order(qty=50), source="manual", confirm="LIVE"))

    assert posted(alpaca) == []


def test_failed_close_engages_kill_because_stops_may_be_gone(alpaca):
    go_live()
    alpaca.positions = [{"symbol": "AAPL", "qty": "5", "side": "long", "avg_entry_price": "100",
                         "current_price": "100", "market_value": "500", "unrealized_pl": "0"}]
    alpaca.delete_position_fails = True

    with pytest.raises(trading.OrderRejected):
        run(trading.close_position("AAPL"))

    assert trading.get_kill()["engaged"]


def test_live_auto_needs_exact_phrase_and_dies_with_kill_switch(alpaca):
    go_live()
    trading.set_auto_config({"symbols": ["AAPL"]})

    with pytest.raises(ValueError):
        trading.enable_auto(True, "auto live")

    trading.enable_auto(True, "AUTO LIVE")
    assert trading.auto_state()["enabled"]

    trading.engage_kill("test")
    assert not trading.auto_state()["enabled"]


def test_mode_change_turns_auto_off(alpaca):
    go_live()
    trading.set_auto_config({"symbols": ["AAPL"]})
    trading.enable_auto(True, "AUTO LIVE")
    trading.set_mode("sim")
    assert not trading.auto_state()["enabled"]


def test_auto_tick_places_nothing_when_daily_loss_hit(alpaca, monkeypatch):
    go_live()
    trading.set_auto_config({"symbols": ["AAPL"]})
    trading.enable_auto(True, "AUTO LIVE")
    alpaca.equity, alpaca.last_equity = "9700", "10000"
    run(trading.auto_tick())

    assert posted(alpaca) == []
    assert not trading.auto_state()["enabled"]


def test_auto_runs_at_most_once_per_symbol_per_day(alpaca, monkeypatch):
    go_live()
    trading.set_auto_config({"symbols": ["AAPL"]})
    trading.enable_auto(True, "AUTO LIVE")
    monkeypatch.setattr(trading, "dtime", trading.dtime)  # keep real time import

    async def plan(symbol, config, positions, market_open):
        return {"symbol": symbol, "target": 1, "held": 0.0, "action": "open_long", "reason": "t"}

    async def sizing(symbol, side, atr_mult=2.0, reward_risk=2.0):
        return {"qty": 5, "stop_loss": 95.0, "take_profit": 110.0, "limited_by": "risk"}

    monkeypatch.setattr(trading, "_plan_symbol", plan)
    monkeypatch.setattr(trading, "suggest_order", sizing)
    monkeypatch.setattr(trading, "datetime", type("D", (), {"now": staticmethod(
        lambda tz=None: __import__("datetime").datetime(2026, 12, 14, 11, 0, tzinfo=tz))}))

    run(trading.auto_tick())
    run(trading.auto_tick())

    assert len(posted(alpaca)) == 1
