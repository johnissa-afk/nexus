"""Broker adapters for the NEXUS trading engine.

SimBroker is the local paper simulator; AlpacaBroker talks to Alpaca's paper
and live REST APIs. Extracted from trading.py so the engine stays focused on
risk, orders, and automation. State shared with trading.py (alerts, ledger,
mock transport, exceptions) is looked up at call time so tests that monkeypatch
trading.* keep working.
"""

import asyncio
import os
import uuid

import httpx

from . import alerts, marketdata
from .db import connection


def _trading():
    from . import trading

    return trading


class OrderRejected(Exception):
    def __init__(self, reasons: list[str], ledger_id: int | None = None):
        super().__init__("; ".join(reasons))
        self.reasons = reasons
        self.ledger_id = ledger_id


class BrokerError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class BrokerTimeout(BrokerError):
    pass


class OutcomeUnknown(BrokerError):
    pass


SIM_SLIPPAGE = 0.0005


def _f(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _px(value: float) -> str:
    return f"{value:.2f}" if value >= 1 else f"{value:.4f}"


class SimBroker:
    """Local paper engine. Fills at the latest delayed quote plus slippage."""

    name = "sim"
    live = False

    async def positions(self) -> list[dict]:
        with connection() as conn:
            rows = [dict(row) for row in conn.execute("SELECT * FROM trading_sim_positions")]

        out = []

        for row in rows:
            try:
                price = (await marketdata.get_quote(row["symbol"]))["price"]
            except Exception:
                price = row["avg_price"]

            out.append({
                "symbol": row["symbol"], "qty": row["qty"], "avg_price": row["avg_price"],
                "current_price": price, "market_value": row["qty"] * price,
                "unrealized_pl": (price - row["avg_price"]) * row["qty"],
                "asset": "stock", "stop": row["stop"], "target": row["target"],
            })

        return out

    async def account(self) -> dict:
        with connection() as conn:
            cash = conn.execute("SELECT cash FROM trading_sim_account WHERE id = 1").fetchone()["cash"]

        positions = await self.positions()
        equity = cash + sum(p["market_value"] for p in positions)
        return {"equity": equity, "cash": cash, "buying_power": max(cash, 0.0), "last_equity": None,
                "blocked": False, "shorting_enabled": True, "options_level": 0}

    async def clock(self) -> bool:
        return _trading()._ny_market_open()

    def _fill(self, symbol: str, side: str, qty: float, price: float, stop, target, opening: bool) -> None:
        signed = qty if side == "buy" else -qty

        with connection() as conn:
            row = conn.execute("SELECT * FROM trading_sim_positions WHERE symbol = ?", (symbol,)).fetchone()
            current = row["qty"] if row else 0.0
            avg = row["avg_price"] if row else price
            new_qty = round(current + signed, 6)
            cash = conn.execute("SELECT cash FROM trading_sim_account WHERE id = 1").fetchone()["cash"] - signed * price
            conn.execute("UPDATE trading_sim_account SET cash = ? WHERE id = 1", (cash,))

            if new_qty == 0:
                conn.execute("DELETE FROM trading_sim_positions WHERE symbol = ?", (symbol,))
                return

            if current == 0 or (current > 0) != (new_qty > 0):
                avg = price
            elif abs(new_qty) > abs(current):
                avg = (current * avg + signed * price) / new_qty

            stop_value = stop if opening else (row["stop"] if row else None)
            target_value = target if opening else (row["target"] if row else None)
            conn.execute(
                "INSERT INTO trading_sim_positions (symbol, qty, avg_price, stop, target) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(symbol) DO UPDATE SET qty = excluded.qty, avg_price = excluded.avg_price, "
                "stop = excluded.stop, target = excluded.target",
                (symbol, new_qty, avg, stop_value, target_value),
            )

    async def place(self, order: dict, ref_price: float, client_order_id: str) -> dict:
        if order["asset"] != "stock":
            raise BrokerError("The simulator trades stocks only. Use Alpaca paper for options.")

        slip = SIM_SLIPPAGE if order["side"] == "buy" else -SIM_SLIPPAGE
        price = ref_price * (1 + slip)

        if order["type"] == "limit":
            limit = order["limit_price"]

            if (order["side"] == "buy" and limit < price) or (order["side"] == "sell" and limit > price):
                raise BrokerError("Limit order is not marketable; the simulator does not keep resting orders.")

            price = limit

        self._fill(order["symbol"], order["side"], order["qty"], price,
                   order.get("stop_loss"), order.get("take_profit"), order["intent"] == "open")
        return {"id": f"sim-{uuid.uuid4().hex[:12]}", "status": "filled", "legs_ok": True, "fill_price": price}

    async def close_position(self, symbol: str) -> dict:
        positions = {p["symbol"]: p for p in await self.positions()}
        position = positions.get(symbol)

        if not position:
            raise BrokerError(f"No open position in {symbol}.")

        side = "sell" if position["qty"] > 0 else "buy"
        slip = -SIM_SLIPPAGE if side == "sell" else SIM_SLIPPAGE
        price = position["current_price"] * (1 + slip)
        self._fill(symbol, side, abs(position["qty"]), price, None, None, False)
        return {"id": f"sim-{uuid.uuid4().hex[:12]}", "status": "filled", "side": side,
                "qty": abs(position["qty"]), "price": price}

    async def flatten(self) -> list[dict]:
        return [await self.close_position(p["symbol"]) for p in await self.positions()]

    async def check_exits(self) -> list[str]:
        """Simulated stops and targets. Only evaluated while NEXUS is running."""
        triggered = []

        for position in await self.positions():
            stop, target, price, qty = position["stop"], position["target"], position["current_price"], position["qty"]
            exit_price, why = None, None

            if qty > 0:
                if stop and price <= stop:
                    exit_price, why = price, "stop"
                elif target and price >= target:
                    exit_price, why = target, "target"
            else:
                if stop and price >= stop:
                    exit_price, why = price, "stop"
                elif target and price <= target:
                    exit_price, why = target, "target"

            if exit_price is None:
                continue

            side = "sell" if qty > 0 else "buy"
            self._fill(position["symbol"], side, abs(qty), exit_price, None, None, False)
            _trading().record_order(
                client_order_id=f"nx-sim-{uuid.uuid4().hex[:20]}", broker="sim", source="sim-exit",
                symbol=position["symbol"], asset="stock", side=side, intent="close", qty=abs(qty),
                order_type="market", ref_price=exit_price, status="filled",
                fill_price=exit_price, filled_at=_trading()._now(),
                message=f"Simulated {why} hit at {exit_price:.2f}",
            )
            _trading().log_event("info", f"Sim {why} closed {position['symbol']} at {exit_price:.2f}")
            _trading()._alert(
                "Simulator exit",
                f"{position['symbol']} closed at {exit_price:.2f} ({why}).",
            )

            if why == "stop":
                asyncio.create_task(
                    alerts.fire_event(
                        "stop_loss_hit",
                        f"{position['symbol']} stop hit at {exit_price:.2f}.",
                        exit_price,
                    )
                )

            triggered.append(position["symbol"])

        return triggered

    def reset(self, cash: float) -> None:
        with connection() as conn:
            conn.execute("DELETE FROM trading_sim_positions")
            conn.execute("UPDATE trading_sim_account SET cash = ? WHERE id = 1", (cash,))


class AlpacaBroker:
    BASES = {"paper": "https://paper-api.alpaca.markets", "live": "https://api.alpaca.markets"}

    def __init__(self, env: str):
        self.env = env
        self.name = f"alpaca_{env}"
        self.live = env == "live"

    def _creds(self) -> tuple[str, str] | None:
        key = os.getenv(f"ALPACA_{self.env.upper()}_KEY_ID", "").strip()
        secret = os.getenv(f"ALPACA_{self.env.upper()}_SECRET", "").strip()
        return (key, secret) if key and secret else None

    @property
    def configured(self) -> bool:
        return self._creds() is not None

    async def _request(self, method: str, path: str, *, params=None, body=None):
        creds = self._creds()

        if creds is None:
            raise BrokerError(f"Alpaca {self.env} keys are not set in backend/.env")

        headers = {"APCA-API-KEY-ID": creds[0], "APCA-API-SECRET-KEY": creds[1]}

        try:
            async with httpx.AsyncClient(base_url=self.BASES[self.env], timeout=10, headers=headers,
                                         transport=_trading()._alpaca_transport) as client:
                response = await client.request(method, path, params=params, json=body)
        except httpx.TimeoutException as error:
            raise BrokerTimeout("Broker request timed out") from error
        except httpx.HTTPError as error:
            raise BrokerError(f"Could not reach Alpaca: {type(error).__name__}") from error

        if response.status_code >= 400:
            try:
                message = response.json().get("message") or response.text
            except ValueError:
                message = response.text

            raise BrokerError(f"Alpaca: {str(message)[:200]}", response.status_code)

        return response.json() if response.content else None

    async def account(self) -> dict:
        data = await self._request("GET", "/v2/account")
        return {
            "equity": _f(data.get("equity")), "cash": _f(data.get("cash")),
            "buying_power": _f(data.get("buying_power")), "last_equity": _f(data.get("last_equity")) or None,
            "blocked": bool(data.get("trading_blocked") or data.get("account_blocked")),
            "shorting_enabled": bool(data.get("shorting_enabled")),
            "options_level": int(_f(data.get("options_trading_level") or data.get("options_approved_level"))),
        }

    async def positions(self) -> list[dict]:
        rows = await self._request("GET", "/v2/positions") or []
        out = []

        for row in rows:
            qty = _f(row.get("qty"))

            if row.get("side") == "short":
                qty = -abs(qty)

            out.append({
                "symbol": row["symbol"], "qty": qty, "avg_price": _f(row.get("avg_entry_price")),
                "current_price": _f(row.get("current_price")), "market_value": _f(row.get("market_value")),
                "unrealized_pl": _f(row.get("unrealized_pl")),
                "asset": "option" if row.get("asset_class") == "us_option" else "stock",
                "stop": None, "target": None,
            })

        return out

    async def clock(self) -> bool | None:
        try:
            return bool((await self._request("GET", "/v2/clock")).get("is_open"))
        except BrokerError:
            return None

    async def place(self, order: dict, ref_price: float, client_order_id: str) -> dict:
        option = order["asset"] == "option"
        needs_stop = order["intent"] == "open" and not option
        body = {
            "symbol": order["symbol"], "qty": str(int(order["qty"])), "side": order["side"],
            "type": order["type"], "client_order_id": client_order_id,
            "time_in_force": "gtc" if needs_stop else "day",
        }

        if order["type"] == "limit":
            body["limit_price"] = _px(order["limit_price"])

        if option:
            body["position_intent"] = "buy_to_open" if order["intent"] == "open" else "sell_to_close"

        if needs_stop:
            body["stop_loss"] = {"stop_price": _px(order["stop_loss"])}

            if order.get("take_profit"):
                body["order_class"] = "bracket"
                body["take_profit"] = {"limit_price": _px(order["take_profit"])}
            else:
                body["order_class"] = "oto"

        try:
            data = await self._request("POST", "/v2/orders", body=body)
        except BrokerTimeout:
            # The order may or may not exist. Look it up; never blindly resend.
            try:
                data = await self._request("GET", "/v2/orders:by_client_order_id",
                                           params={"client_order_id": client_order_id, "nested": "true"})
            except BrokerError as error:
                raise OutcomeUnknown("Order outcome unknown after a timeout. Check Alpaca before retrying.") from error

        legs = data.get("legs") or []
        legs_ok = (not needs_stop) or any((leg.get("order_type") or leg.get("type")) == "stop" for leg in legs)
        filled = data.get("filled_avg_price")
        return {
            "id": data.get("id"),
            "status": data.get("status", "submitted"),
            "legs_ok": legs_ok,
            "fill_price": _f(filled) if filled not in (None, "") else None,
            "filled_at": data.get("filled_at") or None,
        }

    async def cancel_order(self, order_id: str) -> bool:
        try:
            await self._request("DELETE", f"/v2/orders/{order_id}")
            return True
        except BrokerError as error:
            _trading().log_event("critical", f"Cancel of order {order_id} failed: {error}")
            return False

    async def close_position(self, symbol: str) -> dict:
        open_orders = await self._request("GET", "/v2/orders", params={"status": "open", "symbols": symbol, "limit": 50}) or []

        for item in open_orders:
            await self.cancel_order(item["id"])

        data = await self._request("DELETE", f"/v2/positions/{symbol}") or {}
        price = data.get("filled_avg_price")
        return {
            "id": data.get("id"),
            "status": data.get("status", "submitted"),
            "price": _f(price) if price not in (None, "") else None,
            "filled_at": data.get("filled_at") or None,
        }

    async def flatten(self) -> list[dict]:
        data = await self._request("DELETE", "/v2/positions", params={"cancel_orders": "true"})
        return data or []

    async def order_status(self, order_id: str) -> dict | None:
        try:
            data = await self._request("GET", f"/v2/orders/{order_id}")
        except BrokerError:
            return None

        price = data.get("filled_avg_price")
        return {
            "status": data.get("status"),
            "fill_price": _f(price) if price not in (None, "") else None,
            "filled_at": data.get("filled_at") or None,
        }
