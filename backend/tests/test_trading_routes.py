"""Trading status, order, risk, watchlist, backtest, and auto routes live in their own router."""

import asyncio

import httpx

from app import main, marketdata, trading
from app.routers import trading as trading_routes

TRADING_PATHS = {
    ("GET", "/api/trading/orders"),
    ("GET", "/api/trading/status"),
    ("POST", "/api/trading/mode"),
    ("POST", "/api/trading/test-connection"),
    ("POST", "/api/trading/kill"),
    ("PUT", "/api/trading/limits"),
    ("GET", "/api/trading/watchlist"),
    ("POST", "/api/trading/watchlist/{symbol}"),
    ("DELETE", "/api/trading/watchlist/{symbol}"),
    ("GET", "/api/trading/chart/{symbol}"),
    ("POST", "/api/trading/size"),
    ("POST", "/api/trading/orders/preview"),
    ("POST", "/api/trading/orders"),
    ("POST", "/api/trading/positions/{symbol}/close"),
    ("POST", "/api/trading/flatten"),
    ("POST", "/api/trading/backtest"),
    ("GET", "/api/trading/auto"),
    ("PUT", "/api/trading/auto/config"),
    ("GET", "/api/trading/auto/preview"),
    ("POST", "/api/trading/auto/enable"),
    ("POST", "/api/trading/auto/disable"),
    ("GET", "/api/trading/analytics"),
    ("GET", "/api/trading/journal"),
    ("PUT", "/api/trading/journal/{trade_key}"),
    ("DELETE", "/api/trading/journal/{trade_key}"),
}


def test_trading_router_owns_trading_endpoints():
    owned = {
        (method, route.path)
        for route in trading_routes.router.routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == TRADING_PATHS


def test_app_mounts_trading_routes():
    paths = main.app.openapi()["paths"]

    for method, path in TRADING_PATHS:
        assert method.lower() in paths[path]


def test_trading_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    state = {
        "kill": {"engaged": False, "reason": None},
        "flatten_rejects": False,
        "auto_preview_fails": False,
    }
    order_limits = []
    preview_calls = []
    submit_calls = []
    backtest_calls = []
    watch_removals = []
    kill_events = []
    auto_disables = []

    monkeypatch.setattr(
        trading,
        "list_orders",
        lambda limit: order_limits.append(limit) or [{"id": 1}],
    )

    async def fake_status():
        return {"mode": "sim", "kill_engaged": False}

    monkeypatch.setattr(trading, "status", fake_status)

    def fake_set_mode(mode, confirm):
        if mode == "alpaca_live":
            raise ValueError("Live mode requires confirmation.")
        return mode

    monkeypatch.setattr(trading, "set_mode", fake_set_mode)

    async def fake_test_connection(mode):
        if mode == "alpaca_live":
            raise ValueError("Missing Alpaca credentials.")
        return {"ok": True, "mode": mode}

    monkeypatch.setattr(trading, "test_connection", fake_test_connection)

    def fake_engage_kill(reason):
        state["kill"] = {"engaged": True, "reason": reason}
        kill_events.append(("engage", reason))

    def fake_release_kill():
        state["kill"] = {"engaged": False, "reason": None}
        kill_events.append(("release", None))

    monkeypatch.setattr(trading, "engage_kill", fake_engage_kill)
    monkeypatch.setattr(trading, "release_kill", fake_release_kill)
    monkeypatch.setattr(trading, "get_kill", lambda: dict(state["kill"]))

    def fake_set_limits(changes):
        if changes.get("max_position_pct", 0) > 100:
            raise ValueError("max_position_pct must be <= 100.")
        return changes

    monkeypatch.setattr(trading, "set_limits", fake_set_limits)

    async def fake_watchlist_quotes():
        return [{"symbol": "AAPL", "price": 190.0}]

    monkeypatch.setattr(trading, "watchlist_quotes", fake_watchlist_quotes)

    async def fake_add_watch(symbol):
        if symbol == "BAD":
            raise ValueError("Invalid symbol.")
        return {"symbols": [symbol]}

    monkeypatch.setattr(trading, "add_watch", fake_add_watch)
    monkeypatch.setattr(
        trading,
        "remove_watch",
        lambda symbol: watch_removals.append(symbol) or ["MSFT"],
    )

    async def fake_chart(symbol, range):
        if symbol == "BAD":
            raise ValueError("Invalid symbol.")
        if symbol == "DOWN":
            raise marketdata.MarketDataError("market data down")
        return {"symbol": symbol, "range": range, "candles": []}

    monkeypatch.setattr(trading, "chart", fake_chart)

    async def fake_suggest_order(symbol, side, atr_mult, reward_risk):
        if symbol == "BAD":
            raise ValueError("Invalid symbol.")
        if symbol == "DOWN":
            raise marketdata.MarketDataError("market data down")
        if symbol == "BROKER":
            raise trading.BrokerError("broker refused")
        return {"qty": 3, "side": side}

    monkeypatch.setattr(trading, "suggest_order", fake_suggest_order)

    async def fake_preview_order(payload):
        preview_calls.append(payload)
        return {"preview": payload}

    monkeypatch.setattr(trading, "preview_order", fake_preview_order)

    async def fake_submit_order(payload, source, confirm):
        submit_calls.append((payload, source, confirm))
        if payload["symbol"] == "BAD":
            raise ValueError("Invalid symbol.")
        if payload["symbol"] == "REJECT":
            raise trading.OrderRejected(["limit price missing", "market closed"])
        return {"order": payload, "source": source, "confirm": confirm}

    monkeypatch.setattr(trading, "submit_order", fake_submit_order)

    async def fake_close_position(symbol):
        if symbol == "BAD":
            raise trading.OrderRejected(["no open position"])
        return {"closed": symbol}

    monkeypatch.setattr(trading, "close_position", fake_close_position)

    async def fake_flatten_all():
        if state["flatten_rejects"]:
            raise trading.OrderRejected(["broker rejected flatten"])
        return {"flattened": True}

    monkeypatch.setattr(trading, "flatten_all", fake_flatten_all)

    async def fake_run_backtest(*args):
        backtest_calls.append(args)
        if args[2] == ["BAD"]:
            raise ValueError("Invalid symbol.")
        if args[2] == ["DOWN"]:
            raise marketdata.MarketDataError("market data down")
        return {"stats": {"trades": 4}}

    monkeypatch.setattr(trading, "run_backtest", fake_run_backtest)

    monkeypatch.setattr(
        trading, "auto_state", lambda: {"enabled": state.get("auto", False)}
    )
    monkeypatch.setattr(trading, "auto_log", lambda: ["line one"])

    def fake_set_auto_config(changes):
        if changes.get("strategy") == "rsi_reversion":
            raise ValueError("Strategy not allowed.")
        return {"config": changes}

    monkeypatch.setattr(trading, "set_auto_config", fake_set_auto_config)

    async def fake_auto_preview():
        if state["auto_preview_fails"]:
            raise trading.BrokerError("broker offline")
        return [{"symbol": "AAPL", "qty": 1}]

    monkeypatch.setattr(trading, "auto_preview", fake_auto_preview)

    def fake_enable_auto(authorized, confirm):
        if not authorized or confirm != "ENABLE AUTO":
            raise ValueError("Type ENABLE AUTO to confirm.")
        state["auto"] = True
        return {"enabled": True}

    monkeypatch.setattr(trading, "enable_auto", fake_enable_auto)

    def fake_disable_auto(reason):
        auto_disables.append(reason)
        state["auto"] = False

    monkeypatch.setattr(trading, "disable_auto", fake_disable_auto)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            results = {}
            results["orders"] = await client.get("/api/trading/orders?limit=500")
            results["status"] = await client.get("/api/trading/status")
            results["mode"] = await client.post(
                "/api/trading/mode", json={"mode": "sim", "confirm": ""}
            )
            results["mode_invalid"] = await client.post(
                "/api/trading/mode",
                json={"mode": "alpaca_live", "confirm": "LIVE"},
            )
            results["connection"] = await client.post(
                "/api/trading/test-connection", json={"mode": "alpaca_paper"}
            )
            results["connection_invalid"] = await client.post(
                "/api/trading/test-connection", json={"mode": "alpaca_live"}
            )
            results["kill_engaged"] = await client.post(
                "/api/trading/kill", json={"engaged": True}
            )
            results["kill_not_released"] = await client.post(
                "/api/trading/kill", json={"engaged": False, "confirm": "yes"}
            )
            results["kill_released"] = await client.post(
                "/api/trading/kill",
                json={"engaged": False, "confirm": "RELEASE"},
            )
            results["limits"] = await client.put(
                "/api/trading/limits", json={"max_position_pct": 10}
            )
            results["limits_invalid"] = await client.put(
                "/api/trading/limits", json={"max_position_pct": 500}
            )
            results["watchlist"] = await client.get("/api/trading/watchlist")
            results["watch_add"] = await client.post(
                "/api/trading/watchlist/aapl"
            )
            results["watch_add_invalid"] = await client.post(
                "/api/trading/watchlist/BAD"
            )
            results["watch_remove"] = await client.delete(
                "/api/trading/watchlist/aapl"
            )
            results["chart"] = await client.get(
                "/api/trading/chart/AAPL?range=1y"
            )
            results["chart_invalid"] = await client.get(
                "/api/trading/chart/BAD"
            )
            results["chart_down"] = await client.get(
                "/api/trading/chart/DOWN"
            )
            results["size"] = await client.post(
                "/api/trading/size",
                json={
                    "symbol": "AAPL",
                    "side": "buy",
                    "atr_mult": 2.5,
                    "reward_risk": 3.0,
                },
            )
            results["size_invalid"] = await client.post(
                "/api/trading/size", json={"symbol": "BAD", "side": "buy"}
            )
            results["size_down"] = await client.post(
                "/api/trading/size", json={"symbol": "DOWN", "side": "buy"}
            )
            results["size_broker"] = await client.post(
                "/api/trading/size", json={"symbol": "BROKER", "side": "sell"}
            )
            results["preview"] = await client.post(
                "/api/trading/orders/preview",
                json={
                    "symbol": "AAPL",
                    "side": "buy",
                    "qty": 2,
                    "confirm": "BUY",
                },
            )
            results["order"] = await client.post(
                "/api/trading/orders",
                json={
                    "symbol": "AAPL",
                    "side": "buy",
                    "qty": 2,
                    "confirm": "BUY",
                },
            )
            results["order_invalid"] = await client.post(
                "/api/trading/orders",
                json={"symbol": "BAD", "side": "buy", "qty": 2},
            )
            results["order_rejected"] = await client.post(
                "/api/trading/orders",
                json={"symbol": "REJECT", "side": "buy", "qty": 2},
            )
            results["position_close"] = await client.post(
                "/api/trading/positions/AAPL/close"
            )
            results["position_close_rejected"] = await client.post(
                "/api/trading/positions/BAD/close"
            )
            results["flatten"] = await client.post("/api/trading/flatten")
            state["flatten_rejects"] = True
            results["flatten_rejected"] = await client.post(
                "/api/trading/flatten"
            )
            state["flatten_rejects"] = False
            backtest_payload = {
                "strategy": "sma_trend",
                "params": {"fast": 10, "slow": 30},
                "symbols": ["AAPL", "MSFT"],
                "range": "2y",
                "allow_short": True,
                "cost_pct": 0.5,
                "market_filter": True,
                "market_symbol": "QQQ",
                "market_sma": 150,
            }
            results["backtest"] = await client.post(
                "/api/trading/backtest", json=backtest_payload
            )
            results["backtest_invalid"] = await client.post(
                "/api/trading/backtest",
                json={**backtest_payload, "symbols": ["BAD"]},
            )
            results["backtest_down"] = await client.post(
                "/api/trading/backtest",
                json={**backtest_payload, "symbols": ["DOWN"]},
            )
            results["auto"] = await client.get("/api/trading/auto")
            results["auto_config"] = await client.put(
                "/api/trading/auto/config",
                json={"market_filter": True, "market_symbol": "QQQ"},
            )
            results["auto_config_invalid"] = await client.put(
                "/api/trading/auto/config",
                json={"strategy": "rsi_reversion"},
            )
            results["auto_preview"] = await client.get(
                "/api/trading/auto/preview"
            )
            state["auto_preview_fails"] = True
            results["auto_preview_failed"] = await client.get(
                "/api/trading/auto/preview"
            )
            state["auto_preview_fails"] = False
            results["auto_enable_invalid"] = await client.post(
                "/api/trading/auto/enable",
                json={"authorized": False, "confirm": ""},
            )
            results["auto_enable"] = await client.post(
                "/api/trading/auto/enable",
                json={"authorized": True, "confirm": "ENABLE AUTO"},
            )
            results["auto_disable"] = await client.post(
                "/api/trading/auto/disable"
            )
            return results

    results = asyncio.run(scenario())

    assert results["orders"].status_code == 200
    assert results["orders"].json() == {"orders": [{"id": 1}]}
    assert order_limits == [100]
    assert results["status"].status_code == 200
    assert results["status"].json() == {"mode": "sim", "kill_engaged": False}

    assert results["mode"].status_code == 200
    assert results["mode"].json() == {"mode": "sim"}
    assert results["mode_invalid"].status_code == 422
    assert (
        results["mode_invalid"].json()["detail"]
        == "Live mode requires confirmation."
    )
    assert results["connection"].status_code == 200
    assert results["connection"].json() == {"ok": True, "mode": "alpaca_paper"}
    assert results["connection_invalid"].status_code == 422
    assert (
        results["connection_invalid"].json()["detail"]
        == "Missing Alpaca credentials."
    )

    assert results["kill_engaged"].status_code == 200
    assert results["kill_engaged"].json() == {
        "engaged": True,
        "reason": "Engaged by user",
    }
    assert results["kill_not_released"].status_code == 422
    assert (
        results["kill_not_released"].json()["detail"]
        == 'Type "RELEASE" to release the kill switch.'
    )
    assert results["kill_released"].status_code == 200
    assert results["kill_released"].json() == {"engaged": False, "reason": None}
    assert kill_events == [("engage", "Engaged by user"), ("release", None)]

    assert results["limits"].status_code == 200
    assert results["limits"].json() == {"max_position_pct": 10}
    assert results["limits_invalid"].status_code == 422
    assert (
        results["limits_invalid"].json()["detail"]
        == "max_position_pct must be <= 100."
    )

    assert results["watchlist"].status_code == 200
    assert results["watchlist"].json() == {
        "quotes": [{"symbol": "AAPL", "price": 190.0}]
    }
    assert results["watch_add"].status_code == 200
    assert results["watch_add"].json() == {"symbols": ["aapl"]}
    assert results["watch_add_invalid"].status_code == 422
    assert results["watch_add_invalid"].json()["detail"] == "Invalid symbol."
    assert results["watch_remove"].status_code == 200
    assert results["watch_remove"].json() == {"symbols": ["MSFT"]}
    assert watch_removals == ["aapl"]

    assert results["chart"].status_code == 200
    assert results["chart"].json() == {
        "symbol": "AAPL",
        "range": "1y",
        "candles": [],
    }
    assert results["chart_invalid"].status_code == 422
    assert results["chart_down"].status_code == 502
    assert results["chart_down"].json()["detail"] == "market data down"

    assert results["size"].status_code == 200
    assert results["size"].json() == {"qty": 3, "side": "buy"}
    assert results["size_invalid"].status_code == 422
    assert results["size_down"].status_code == 502
    assert results["size_broker"].status_code == 502
    assert results["size_broker"].json()["detail"] == "broker refused"

    assert results["preview"].status_code == 200
    assert preview_calls == [
        {
            "symbol": "AAPL",
            "asset": "stock",
            "side": "buy",
            "intent": "open",
            "qty": 2,
            "type": "market",
            "limit_price": None,
            "stop_loss": None,
            "take_profit": None,
        }
    ]
    assert results["order"].status_code == 200
    assert results["order"].json()["source"] == "manual"
    assert results["order"].json()["confirm"] == "BUY"
    assert submit_calls[0][0] == preview_calls[0]
    assert submit_calls[0][1:] == ("manual", "BUY")
    assert results["order_invalid"].status_code == 422
    assert results["order_invalid"].json()["detail"] == "Invalid symbol."
    assert results["order_rejected"].status_code == 422
    assert (
        results["order_rejected"].json()["detail"]
        == "limit price missing; market closed"
    )

    assert results["position_close"].status_code == 200
    assert results["position_close"].json() == {"closed": "AAPL"}
    assert results["position_close_rejected"].status_code == 422
    assert (
        results["position_close_rejected"].json()["detail"]
        == "no open position"
    )
    assert results["flatten"].status_code == 200
    assert results["flatten"].json() == {"flattened": True}
    assert results["flatten_rejected"].status_code == 502
    assert (
        results["flatten_rejected"].json()["detail"]
        == "broker rejected flatten"
    )

    assert results["backtest"].status_code == 200
    assert results["backtest"].json() == {"stats": {"trades": 4}}
    assert backtest_calls[0] == (
        "sma_trend",
        {"fast": 10.0, "slow": 30.0},
        ["AAPL", "MSFT"],
        "2y",
        True,
        0.5,
        True,
        "QQQ",
        150,
    )
    assert results["backtest_invalid"].status_code == 422
    assert results["backtest_down"].status_code == 502
    assert results["backtest_down"].json()["detail"] == "market data down"

    assert results["auto"].status_code == 200
    assert results["auto"].json() == {
        "auto": {"enabled": False},
        "log": ["line one"],
    }
    assert results["auto_config"].status_code == 200
    assert results["auto_config"].json() == {
        "config": {"market_filter": True, "market_symbol": "QQQ"}
    }
    assert results["auto_config_invalid"].status_code == 422
    assert (
        results["auto_config_invalid"].json()["detail"]
        == "Strategy not allowed."
    )
    assert results["auto_preview"].status_code == 200
    assert results["auto_preview"].json() == {
        "plans": [{"symbol": "AAPL", "qty": 1}]
    }
    assert results["auto_preview_failed"].status_code == 502
    assert results["auto_preview_failed"].json()["detail"] == "broker offline"
    assert results["auto_enable_invalid"].status_code == 422
    assert (
        results["auto_enable_invalid"].json()["detail"]
        == "Type ENABLE AUTO to confirm."
    )
    assert results["auto_enable"].status_code == 200
    assert results["auto_enable"].json() == {"enabled": True}
    assert results["auto_disable"].status_code == 200
    assert results["auto_disable"].json() == {"enabled": False}
    assert auto_disables == ["user request"]
