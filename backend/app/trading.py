"""Trading engine for NEXUS: simulator, Alpaca paper/live, risk engine, auto-trader.

Safety model (read this before changing anything):
- Fail closed. Any error, missing price, or ambiguous state blocks NEW risk.
  Closing positions is always allowed.
- Three brokers: `sim` (local, no keys), `alpaca_paper`, `alpaca_live`.
  The mode ALWAYS resets to `sim` and auto-trading to OFF on server restart.
- Live needs: TRADING_LIVE_ENABLED=true and live keys in backend/.env, a typed
  phrase to switch mode, and a typed "LIVE" on every manual order.
- Keys live only in environment variables. They are never stored in the
  database, logged, or sent to the browser. Paper and live use different
  variables so they cannot be confused. Create keys with trading permission
  only, never withdrawal/transfer permission.
- Every entry needs a stop. On Alpaca the stop is exchange-native (bracket or
  OTO order). If the stop is not confirmed, the kill switch engages.
- One order at a time (lock), unique client order IDs, and every attempt,
  including rejected ones, is written to the ledger.
- Options: long calls/puts only (max loss = premium). No naked short options.
"""

import asyncio
import json
import math
import os
import re
import threading
import time
import uuid
from datetime import datetime, time as dtime, timezone
from zoneinfo import ZoneInfo

import httpx
import psutil

from . import alerts, backtest, marketdata, notifications, trade_journal
from .db import DB_PATH, connection

NY = ZoneInfo("America/New_York")
MODES = ("sim", "alpaca_paper", "alpaca_live")
TERMINAL_ORDER_STATUSES = {
    "filled", "canceled", "cancelled", "expired", "rejected", "done_for_day",
}
OCC_RE = re.compile(r"^[A-Z]{1,6}\d{6}[CP]\d{8}$")
MAX_AUTO_SYMBOLS = 10
STALE_QUOTE_SECONDS = 300
SIM_SLIPPAGE = 0.0005
TRADING_NOTIFICATIONS = os.getenv(
    "TRADING_NOTIFICATIONS", "true"
).strip().lower() not in {"0", "false", "no", "off"}

DEFAULT_LIMITS = {
    "max_position_pct": 10.0,
    "risk_per_trade_pct": 1.0,
    "daily_loss_pct": 2.0,
    "max_open_positions": 5,
    "max_order_notional": 1000.0,
    "max_orders_per_day": 20,
    "max_option_premium_pct": 2.0,
    "allow_short": False,
    "allow_options": False,
}
# Code-level ceilings. The UI cannot raise limits above these.
try:
    _HARD_MAX_ORDER_NOTIONAL = float(
        os.getenv("NEXUS_HARD_MAX_ORDER_NOTIONAL", str(DEFAULT_LIMITS["max_order_notional"]))
    )
except ValueError:
    _HARD_MAX_ORDER_NOTIONAL = DEFAULT_LIMITS["max_order_notional"]

HARD_CEILINGS = {
    "max_position_pct": 25.0,
    "risk_per_trade_pct": 2.0,
    "daily_loss_pct": 5.0,
    "max_open_positions": 20,
    "max_orders_per_day": 100,
    "max_order_notional": max(1.0, _HARD_MAX_ORDER_NOTIONAL),
    "max_option_premium_pct": 10.0,
}
DEFAULT_AUTO = {
    "strategy": "sma_cross",
    "params": {"fast": 20, "slow": 50},
    "symbols": [],
    "allow_short": False,
    "atr_mult": 2.0,
    "reward_risk": 2.0,
    "market_filter": False,
    "market_symbol": "SPY",
    "market_sma": 200,
}
MARKET_FILTER_ERROR = "Market filter symbol must be a US stock or ETF (for example SPY)."

SCHEMA = """
CREATE TABLE IF NOT EXISTS trading_watchlist (
    symbol   TEXT PRIMARY KEY,
    added_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trading_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trading_orders (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    client_order_id TEXT NOT NULL UNIQUE,
    broker          TEXT NOT NULL,
    source          TEXT NOT NULL,
    symbol          TEXT NOT NULL,
    asset           TEXT NOT NULL,
    side            TEXT NOT NULL,
    intent          TEXT NOT NULL,
    qty             REAL NOT NULL,
    order_type      TEXT NOT NULL,
    limit_price     REAL,
    stop_loss       REAL,
    take_profit     REAL,
    ref_price       REAL,
    status          TEXT NOT NULL,
    broker_order_id TEXT,
    message         TEXT,
    created_at      TEXT NOT NULL,
    fill_price      REAL,
    filled_at       TEXT
);

CREATE INDEX IF NOT EXISTS idx_trading_orders_day ON trading_orders (broker, created_at);

CREATE TABLE IF NOT EXISTS trading_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    level      TEXT NOT NULL,
    message    TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trading_sim_account (
    id   INTEGER PRIMARY KEY CHECK (id = 1),
    cash REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS trading_sim_positions (
    symbol    TEXT PRIMARY KEY,
    qty       REAL NOT NULL,
    avg_price REAL NOT NULL,
    stop      REAL,
    target    REAL
);

CREATE TABLE IF NOT EXISTS trading_auto_runs (
    symbol     TEXT NOT NULL,
    day        TEXT NOT NULL,
    broker     TEXT NOT NULL,
    action     TEXT NOT NULL,
    detail     TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (symbol, day, broker)
);
"""

_order_lock = asyncio.Lock()
_mode = "sim"
_auto = {"enabled": False, "broker": None, "since": None, "last_tick": None}
_alpaca_transport: httpx.AsyncBaseTransport | None = None  # tests inject a mock
LOCK_PATH = DB_PATH.parent / "trading.lock"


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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today() -> str:
    return datetime.now(NY).date().isoformat()


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)
        conn.executescript(trade_journal.SCHEMA)
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(trading_orders)")
        }

        for name, column_type in (("fill_price", "REAL"), ("filled_at", "TEXT")):
            if name not in columns:
                conn.execute(
                    f"ALTER TABLE trading_orders ADD COLUMN {name} {column_type}"
                )

        conn.execute(
            "INSERT OR IGNORE INTO trading_sim_account (id, cash) VALUES (1, ?)",
            (float(os.getenv("SIM_STARTING_CASH", "10000")),),
        )

    global _mode
    _mode = "sim"
    _auto.update({"enabled": False, "broker": None, "since": None})
    _release_lock()


# ----------------------------------------------------------------- storage


def _get(key: str, default=None):
    with connection() as conn:
        row = conn.execute("SELECT value FROM trading_state WHERE key = ?", (key,)).fetchone()

    return json.loads(row["value"]) if row else default


def _set(key: str, value) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO trading_state (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )


def log_event(level: str, message: str) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO trading_events (level, message, created_at) VALUES (?, ?, ?)",
            (level, message[:500], _now()),
        )
        conn.execute(
            "DELETE FROM trading_events WHERE id NOT IN (SELECT id FROM trading_events ORDER BY id DESC LIMIT 200)"
        )


def _alert(title: str, message: str) -> None:
    """Best-effort desktop toast that never blocks trading code.

    Called from both sync and async paths, so the PowerShell call runs on a
    daemon thread. Failures are swallowed by notifications.notify.
    """
    if not TRADING_NOTIFICATIONS:
        return

    try:
        level = "warning" if any(
            word in title.lower() for word in ("rejected", "failed", "unknown", "disabled", "engaged")
        ) else "info"
        threading.Thread(
            target=notifications.notify,
            args=(title, message, "trading", level),
            daemon=True,
        ).start()
    except RuntimeError:
        pass


def list_events(limit: int = 20) -> list[dict]:
    with connection() as conn:
        rows = conn.execute("SELECT * FROM trading_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    return [dict(row) for row in rows]


def record_order(**fields) -> int:
    fields.setdefault("created_at", _now())
    columns = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)

    with connection() as conn:
        cursor = conn.execute(f"INSERT INTO trading_orders ({columns}) VALUES ({marks})", tuple(fields.values()))
        return cursor.lastrowid


def update_order(order_id: int, **fields) -> None:
    sets = ", ".join(f"{name} = ?" for name in fields)

    with connection() as conn:
        conn.execute(f"UPDATE trading_orders SET {sets} WHERE id = ?", (*fields.values(), order_id))


def list_orders(limit: int = 30) -> list[dict]:
    with connection() as conn:
        rows = conn.execute("SELECT * FROM trading_orders ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    return [dict(row) for row in rows]


def _orders_today(broker: str) -> int:
    start = datetime.now(NY).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)

    with connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM trading_orders WHERE broker = ? AND created_at >= ? "
            "AND intent = 'open' AND status NOT IN ('rejected')",
            (broker, start.isoformat(timespec="seconds")),
        ).fetchone()[0]


# ----------------------------------------------------------- limits / kill


def get_limits() -> dict:
    return {**DEFAULT_LIMITS, **(_get("limits") or {})}


def set_limits(patch: dict) -> dict:
    limits = get_limits()

    for key, value in patch.items():
        if key not in DEFAULT_LIMITS or value is None:
            continue

        if isinstance(DEFAULT_LIMITS[key], bool):
            limits[key] = bool(value)
            continue

        if not isinstance(value, (int, float)) or value <= 0:
            raise ValueError(f"{key} must be a positive number.")

        ceiling = HARD_CEILINGS.get(key)

        if ceiling is not None and value > ceiling:
            raise ValueError(f"{key} cannot exceed {ceiling} (hard ceiling in code).")

        limits[key] = int(value) if isinstance(DEFAULT_LIMITS[key], int) else float(value)

    _set("limits", limits)
    log_event("info", "Risk limits updated.")
    return limits


def get_kill() -> dict:
    return _get("kill_switch") or {"engaged": False, "reason": None, "at": None}


def engage_kill(reason: str) -> None:
    if get_kill()["engaged"]:
        return

    _set("kill_switch", {"engaged": True, "reason": reason, "at": _now()})
    log_event("critical", f"KILL SWITCH ENGAGED: {reason}")
    _alert("Kill switch engaged", reason)

    if _auto["enabled"]:
        disable_auto("kill switch engaged")


def release_kill() -> None:
    _set("kill_switch", {"engaged": False, "reason": None, "at": None})
    log_event("warning", "Kill switch released by user.")
    _alert(
        "Kill switch released",
        "Risk controls are active again. Auto-trading stays off until you enable it.",
    )


# ------------------------------------------------------------------ brokers


def _f(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _px(value: float) -> str:
    return f"{value:.2f}" if value >= 1 else f"{value:.4f}"


def _ny_market_open(now: datetime | None = None) -> bool:
    now = (now or datetime.now(NY)).astimezone(NY)
    return now.weekday() < 5 and dtime(9, 30) <= now.time() < dtime(16, 0)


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
        return _ny_market_open()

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
            record_order(
                client_order_id=f"nx-sim-{uuid.uuid4().hex[:20]}", broker="sim", source="sim-exit",
                symbol=position["symbol"], asset="stock", side=side, intent="close", qty=abs(qty),
                order_type="market", ref_price=exit_price, status="filled",
                fill_price=exit_price, filled_at=_now(),
                message=f"Simulated {why} hit at {exit_price:.2f}",
            )
            log_event("info", f"Sim {why} closed {position['symbol']} at {exit_price:.2f}")
            _alert(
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
                                         transport=_alpaca_transport) as client:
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
            log_event("critical", f"Cancel of order {order_id} failed: {error}")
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


_BROKERS = {"sim": SimBroker(), "alpaca_paper": AlpacaBroker("paper"), "alpaca_live": AlpacaBroker("live")}


def live_enabled() -> bool:
    return os.getenv("TRADING_LIVE_ENABLED", "").strip().lower() == "true"


def current_broker():
    return _BROKERS[_mode]


def current_mode() -> str:
    return _mode


def availability() -> dict:
    return {
        "sim": {"available": True, "note": "Local simulator, no keys"},
        "alpaca_paper": {"available": _BROKERS["alpaca_paper"].configured,
                         "note": "Alpaca paper account" if _BROKERS["alpaca_paper"].configured else "Set ALPACA_PAPER_KEY_ID and ALPACA_PAPER_SECRET in backend/.env"},
        "alpaca_live": {"available": live_enabled() and _BROKERS["alpaca_live"].configured,
                        "note": "REAL MONEY" if live_enabled() and _BROKERS["alpaca_live"].configured
                        else "Needs TRADING_LIVE_ENABLED=true plus ALPACA_LIVE_KEY_ID and ALPACA_LIVE_SECRET in backend/.env"},
    }


async def test_connection(mode: str = "alpaca_paper") -> dict:
    """Read-only broker check: credentials, account, and market clock."""
    if mode not in MODES:
        raise ValueError("Unknown mode.")

    broker = _BROKERS[mode]

    if mode == "sim":
        account = await broker.account()
        return {
            "ok": True,
            "mode": mode,
            "detail": "Local simulator is ready. No keys or network needed.",
            "equity": account["equity"],
            "cash": account["cash"],
            "buying_power": account["buying_power"],
            "market_open": await broker.clock(),
            "blocked": False,
        }

    if not broker.configured:
        raise ValueError(availability()[mode]["note"])

    started = time.perf_counter()

    try:
        account = await broker.account()
        market_open = await broker.clock()
    except BrokerError as error:
        raise ValueError(f"Could not connect: {error}") from error

    latency = round((time.perf_counter() - started) * 1000)
    return {
        "ok": True,
        "mode": mode,
        "detail": f"Connected to Alpaca {broker.env} in {latency} ms.",
        "latency_ms": latency,
        "equity": account["equity"],
        "cash": account["cash"],
        "buying_power": account["buying_power"],
        "blocked": account["blocked"],
        "market_open": market_open,
    }


def set_mode(mode: str, confirm: str = "") -> str:
    global _mode

    if mode not in MODES:
        raise ValueError("Unknown mode.")

    if not availability()[mode]["available"]:
        raise ValueError(availability()[mode]["note"])

    if mode == "alpaca_live" and confirm != "ENABLE LIVE TRADING":
        raise ValueError('Type exactly "ENABLE LIVE TRADING" to switch to live trading.')

    if mode != _mode:
        disable_auto("mode changed")
        _mode = mode
        log_event("warning" if mode == "alpaca_live" else "info", f"Trading mode set to {mode}.")

        if mode == "alpaca_live":
            _alert(
                "LIVE trading enabled",
                "Real-money mode is active. Auto-trading stays off until you enable it.",
            )
        else:
            label = "Alpaca paper" if mode == "alpaca_paper" else "Simulator"
            _alert("Trading mode changed", f"Now using the {label}.")

    return _mode


# ------------------------------------------------------------- risk engine


def normalize_order(body: dict) -> dict:
    asset = body.get("asset", "stock")
    symbol = str(body.get("symbol", "")).strip().upper()

    if asset == "option":
        if not OCC_RE.match(symbol):
            raise ValueError("Option symbol must be OCC format, e.g. AAPL261218C00200000.")
    else:
        symbol = marketdata.clean_symbol(symbol)

    order = {
        "symbol": symbol, "asset": asset, "side": body.get("side"), "intent": body.get("intent", "open"),
        "qty": int(body.get("qty") or 0), "type": body.get("type", "market"),
        "limit_price": body.get("limit_price"), "stop_loss": body.get("stop_loss"),
        "take_profit": body.get("take_profit"),
    }

    if order["side"] not in ("buy", "sell") or order["intent"] not in ("open", "close"):
        raise ValueError("Invalid side or intent.")

    if order["qty"] <= 0:
        raise ValueError("Quantity must be a positive whole number.")

    if order["type"] not in ("market", "limit"):
        raise ValueError("Order type must be market or limit.")

    if order["type"] == "limit" and not (order["limit_price"] and order["limit_price"] > 0):
        raise ValueError("A limit order needs a limit price.")

    return order


def _day_baseline(broker_name: str, equity: float, last_equity: float | None) -> float:
    if last_equity:
        return last_equity

    key = f"day_start:{broker_name}:{_today()}"
    start = _get(key)

    if start is None:
        _set(key, equity)
        return equity

    return float(start)


async def evaluate(order: dict, broker, source: str = "manual") -> dict:
    reasons: list[str] = []
    warnings: list[str] = []
    estimate: dict = {}

    try:
        limits = get_limits()
        account = await broker.account()
        positions = await broker.positions()
        equity = account["equity"]
        opening = order["intent"] == "open"
        position = next((p for p in positions if p["symbol"] == order["symbol"]), None)
        held = position["qty"] if position else 0.0
        estimate["equity"] = round(equity, 2)

        if not equity or equity <= 0:
            reasons.append("Account equity is unavailable.")

        if account.get("blocked"):
            reasons.append("The broker reports trading is blocked on this account.")

        baseline = _day_baseline(broker.name, equity, account.get("last_equity"))
        day_pct = (equity - baseline) / baseline * 100 if baseline else 0.0
        estimate["day_pnl_pct"] = round(day_pct, 2)

        if opening and day_pct <= -limits["daily_loss_pct"]:
            engage_kill(f"Daily loss limit reached ({day_pct:.2f}%).")
            reasons.append(f"Daily loss limit of {limits['daily_loss_pct']}% reached.")

        if opening and get_kill()["engaged"]:
            reasons.append("Kill switch is engaged. New positions are blocked.")

        if opening and _orders_today(broker.name) >= limits["max_orders_per_day"]:
            reasons.append(f"Daily order cap of {limits['max_orders_per_day']} reached.")

        if not opening:
            if not position:
                reasons.append("There is no open position in this symbol to close.")
            elif (held > 0) != (order["side"] == "sell"):
                reasons.append("A closing order must be on the opposite side of the position.")
            elif order["qty"] > abs(held):
                reasons.append(f"Cannot close more than the {abs(held):g} held.")

            return _verdict(reasons, warnings, estimate)

        if order["asset"] == "option":
            _evaluate_option(order, account, limits, broker, reasons, estimate, equity)
            return _verdict(reasons, warnings, estimate)

        # ---- stock entry
        direction = 1 if order["side"] == "buy" else -1

        if direction == -1:
            if not limits["allow_short"]:
                reasons.append("Shorting is disabled in the risk limits.")
            if not account.get("shorting_enabled"):
                reasons.append("Shorting is not enabled on this account.")

        if position and (held > 0) != (direction > 0):
            reasons.append("An opposite position is open. Close it first.")

        quote = await marketdata.get_quote(order["symbol"])
        clock = await broker.clock()
        age = quote.get("age_seconds")

        if clock and age is not None and age > STALE_QUOTE_SECONDS:
            reasons.append(f"Price is {age}s old while the market is open.")

        kind = quote.get("instrument_type")

        if kind not in marketdata.TRADABLE_TYPES:
            reasons.append(f"{order['symbol']} is {('a ' + kind) if kind else 'an unrecognised instrument'}. "
                           "NEXUS only trades US stocks and ETFs; other assets are analysis-only.")

        reference = quote["price"]
        entry = order["limit_price"] or reference
        estimate.update({"ref_price": reference, "entry": entry})

        if order["limit_price"] and abs(order["limit_price"] / reference - 1) > 0.05:
            warnings.append("Limit price is more than 5% away from the last price.")

        stop, target = order.get("stop_loss"), order.get("take_profit")

        if not stop:
            reasons.append("Every entry needs a stop-loss.")
        else:
            distance = (entry - stop) * direction

            if distance <= 0:
                reasons.append("Stop must be below entry for a long, above entry for a short.")
            else:
                max_risk = equity * limits["risk_per_trade_pct"] / 100
                risk = order["qty"] * distance
                max_qty = math.floor(max_risk / distance)
                estimate.update({"risk_dollars": round(risk, 2), "risk_pct": round(risk / equity * 100, 2) if equity else None,
                                 "max_qty_by_risk": max_qty})

                if risk > max_risk:
                    reasons.append(f"Risk ${risk:.2f} exceeds the {limits['risk_per_trade_pct']}% limit (max {max_qty} shares at this stop).")

        if target and (target - entry) * direction <= 0:
            reasons.append("Take-profit must be beyond entry in the trade direction.")

        notional = order["qty"] * entry
        existing = abs(position["market_value"]) if position else 0.0
        estimate["notional"] = round(notional, 2)

        if notional > limits["max_order_notional"]:
            reasons.append(f"Order value ${notional:,.0f} exceeds the ${limits['max_order_notional']:,.0f} per-order cap.")

        if equity and (existing + notional) / equity * 100 > limits["max_position_pct"]:
            reasons.append(f"Position would exceed {limits['max_position_pct']}% of equity.")

        others = [p for p in positions if p["symbol"] != order["symbol"]]

        if len(others) >= limits["max_open_positions"]:
            reasons.append(f"Already holding {len(others)} positions (limit {limits['max_open_positions']}).")

        if direction == 1 and notional > account.get("buying_power", 0):
            reasons.append("Not enough buying power.")

        if clock is False:
            warnings.append("Market is closed. The order will wait for the next open." if broker.name != "sim"
                            else "Market is closed. The simulator fills at the last price.")

    except marketdata.MarketDataError as error:
        reasons.append(f"No reliable price ({error}). Order blocked.")
    except Exception as error:
        reasons.append(f"Risk check could not complete ({type(error).__name__}: {error}). Order blocked.")

    return _verdict(reasons, warnings, estimate)


def _evaluate_option(order, account, limits, broker, reasons, estimate, equity) -> None:
    if not limits["allow_options"]:
        reasons.append("Options are disabled in the risk limits.")

    if broker.name == "sim":
        reasons.append("The simulator does not support options. Use Alpaca paper.")

    if account.get("options_level", 1) < 1 and broker.name != "sim":
        reasons.append("Options trading is not approved on this account.")

    if order["side"] != "buy":
        reasons.append("Only buying options is allowed. Selling to open (naked/short options) is blocked.")

    if order["type"] != "limit":
        reasons.append("Option orders must be limit orders.")
        return

    premium = order["qty"] * order["limit_price"] * 100
    estimate.update({"notional": round(premium, 2), "risk_dollars": round(premium, 2),
                     "risk_pct": round(premium / equity * 100, 2) if equity else None})

    if equity and premium / equity * 100 > limits["max_option_premium_pct"]:
        reasons.append(f"Premium ${premium:,.0f} exceeds {limits['max_option_premium_pct']}% of equity.")

    if premium > limits["max_order_notional"]:
        reasons.append(f"Premium exceeds the ${limits['max_order_notional']:,.0f} per-order cap.")

    if premium > account.get("buying_power", 0):
        reasons.append("Not enough buying power.")


def _verdict(reasons, warnings, estimate) -> dict:
    return {"ok": not reasons, "reasons": reasons, "warnings": warnings, "estimate": estimate}


def _live_checks() -> list[dict]:
    configured = _BROKERS["alpaca_live"].configured
    flag = live_enabled()

    return [
        {"key": "flag", "label": "TRADING_LIVE_ENABLED=true in backend/.env",
         "ok": flag,
         "detail": "Real-money switch is on." if flag
         else "Set TRADING_LIVE_ENABLED=true and restart the backend."},
        {"key": "keys", "label": "Alpaca live API keys configured",
         "ok": configured,
         "detail": "Live keys are present." if configured
         else "Set ALPACA_LIVE_KEY_ID and ALPACA_LIVE_SECRET in backend/.env."},
    ]


def guard_report(account: dict | None = None, error: str | None = None) -> dict:
    """Plain-language reasons why live trading, new orders, or auto-trading are blocked."""
    limits = get_limits()
    kill = get_kill()
    broker = current_broker()
    checks = _live_checks()
    orders_today = _orders_today(broker.name)

    order_blockers: list[str] = []

    if error:
        order_blockers.append(f"Broker status is unavailable ({error}).")

    if kill["engaged"]:
        order_blockers.append(f"Kill switch is engaged ({kill['reason']}).")

    if account is not None:
        if not account.get("equity") or account["equity"] <= 0:
            order_blockers.append("Account equity is unavailable.")

        if account.get("blocked"):
            order_blockers.append("The broker reports the account is blocked.")

        day_pct = account.get("day_pnl_pct")

        if day_pct is not None and day_pct <= -limits["daily_loss_pct"]:
            order_blockers.append(
                f"Day loss {day_pct:.2f}% has reached the {limits['daily_loss_pct']}% limit."
            )

    if orders_today >= limits["max_orders_per_day"]:
        order_blockers.append(
            f"The {limits['max_orders_per_day']}-order daily cap is used up."
        )

    auto_blockers: list[str] = []
    config = get_auto_config()

    if kill["engaged"]:
        auto_blockers.append("Release the kill switch first.")

    if not config["symbols"]:
        auto_blockers.append("Add at least one symbol to the auto-trader.")

    if broker.live and not all(check["ok"] for check in checks):
        auto_blockers.append("Live trading is not ready (see the live checklist).")

    if _lock_held_elsewhere():
        auto_blockers.append("Another NEXUS process holds the trading lock.")

    return {
        "live": {
            "ready": all(check["ok"] for check in checks),
            "active": _mode == "alpaca_live",
            "confirmation": "ENABLE LIVE TRADING",
            "checks": checks,
        },
        "orders": {
            "allowed": not order_blockers,
            "blockers": order_blockers,
            "orders_today": orders_today,
            "max_orders_per_day": limits["max_orders_per_day"],
            "confirmation": "LIVE" if broker.live else None,
        },
        "auto": {
            "enabled": _auto["enabled"],
            "allowed": not auto_blockers,
            "blockers": auto_blockers,
            "confirmation": "AUTO LIVE" if broker.live else None,
        },
    }



async def check_daily_loss(broker) -> None:
    """Engage the kill switch if today's loss limit is breached, even with no order."""
    if get_kill()["engaged"]:
        return

    try:
        account = await broker.account()
        baseline = _day_baseline(broker.name, account["equity"], account.get("last_equity"))
        pct = (account["equity"] - baseline) / baseline * 100 if baseline else 0.0

        if pct <= -get_limits()["daily_loss_pct"]:
            engage_kill(f"Daily loss limit reached ({pct:.2f}%).")
    except Exception as error:
        log_event("warning", f"Daily loss check could not run: {type(error).__name__}: {error}")


async def suggest_order(symbol: str, side: str, atr_mult: float = 2.0, reward_risk: float = 2.0) -> dict:
    """ATR-based stop, target and the largest size the risk limits allow."""
    symbol = marketdata.clean_symbol(symbol)
    bars, quote = await marketdata.get_bars(symbol, "6mo"), await marketdata.get_quote(symbol)
    atr_value = next((v for v in reversed(marketdata.atr(bars)) if v), None)

    if not atr_value:
        raise marketdata.MarketDataError("Not enough history to compute ATR.")

    direction = 1 if side == "buy" else -1
    entry = quote["price"]
    distance = atr_value * atr_mult
    stop = entry - direction * distance
    target = entry + direction * distance * reward_risk

    broker = current_broker()
    account, limits = await broker.account(), get_limits()
    by_risk = math.floor(account["equity"] * limits["risk_per_trade_pct"] / 100 / distance)
    by_position = math.floor(account["equity"] * limits["max_position_pct"] / 100 / entry)
    by_cap = math.floor(limits["max_order_notional"] / entry)
    qty = max(0, min(by_risk, by_position, by_cap))
    return {"symbol": symbol, "side": side, "price": entry, "atr": round(atr_value, 4),
            "stop_loss": round(stop, 2), "take_profit": round(target, 2), "qty": qty,
            "limited_by": min((("risk", by_risk), ("position size", by_position), ("order cap", by_cap)), key=lambda x: x[1])[0]}


# ------------------------------------------------------------------ orders


async def preview_order(body: dict) -> dict:
    try:
        order = normalize_order(body)
    except ValueError as error:
        return _verdict([str(error)], [], {})

    return {**await evaluate(order, current_broker()), "order": order, "broker": current_mode()}


async def submit_order(body: dict, source: str = "manual", confirm: str = "") -> dict:
    order = normalize_order(body)
    broker = current_broker()

    async with _order_lock:
        client_id = f"nx-{uuid.uuid4().hex[:24]}"
        ledger = dict(client_order_id=client_id, broker=broker.name, source=source, symbol=order["symbol"],
                      asset=order["asset"], side=order["side"], intent=order["intent"], qty=order["qty"],
                      order_type=order["type"], limit_price=order["limit_price"],
                      stop_loss=order["stop_loss"], take_profit=order["take_profit"])

        pre: list[str] = []

        if broker.live and not live_enabled():
            pre.append("Live trading is not enabled in backend/.env.")

        if broker.live and source == "manual" and confirm != "LIVE":
            pre.append('Live order: type "LIVE" to confirm.')

        if source == "auto" and (not _auto["enabled"] or _auto["broker"] != broker.name):
            pre.append("Auto-trading is not enabled for this broker.")

        decision = await evaluate(order, broker, source) if not pre else _verdict(pre, [], {})
        ref = decision["estimate"].get("ref_price")

        if not decision["ok"]:
            ledger_id = record_order(**ledger, ref_price=ref, status="rejected", message="; ".join(decision["reasons"])[:400])

            if source == "auto":
                _alert(
                    "Auto order rejected",
                    f"{order['symbol']}: {'; '.join(decision['reasons'])}",
                )

            raise OrderRejected(decision["reasons"], ledger_id)

        ledger_id = record_order(**ledger, ref_price=ref, status="pending")

        try:
            if ref is None and order["asset"] == "option":
                ref = order["limit_price"]

            result = await broker.place(order, ref or 0.0, client_id)
        except OutcomeUnknown as error:
            update_order(ledger_id, status="unknown", message=str(error))
            log_event("critical", f"{order['symbol']}: {error}")
            _alert("Order outcome unknown", f"{order['symbol']}: {error}")
            raise OrderRejected([str(error)], ledger_id)
        except BrokerError as error:
            update_order(ledger_id, status="rejected", message=str(error)[:400])
            _alert("Order rejected by broker", f"{order['symbol']}: {error}")
            raise OrderRejected([str(error)], ledger_id)

        updates = {"status": result["status"], "broker_order_id": result["id"]}

        if result.get("fill_price") is not None:
            updates["fill_price"] = result["fill_price"]
            updates["filled_at"] = result.get("filled_at") or _now()

        update_order(ledger_id, **updates)
        needs_stop = order["intent"] == "open" and order["asset"] == "stock"

        if needs_stop and not result["legs_ok"]:
            update_order(ledger_id, status="UNPROTECTED", message="Stop-loss leg not confirmed")
            log_event("critical", f"{order['symbol']}: stop-loss was NOT confirmed. Kill switch engaged; check the broker now.")
            engage_kill(f"Stop not confirmed on {order['symbol']}")

            if result["id"] and hasattr(broker, "cancel_order"):
                if not await broker.cancel_order(result["id"]):
                    log_event("critical", f"{order['symbol']}: could not cancel the unprotected order. Cancel it at the broker now.")
                    _alert("UNPROTECTED order not cancelled",
                           f"{order['symbol']}: stop missing and cancel failed. Check the broker immediately.")
        else:
            venue = "LIVE" if broker.live else ("PAPER" if broker.name != "sim" else "SIM")
            _alert(
                f"{venue} {'auto' if source == 'auto' else 'manual'} order",
                f"{order['side'].upper()} {order['qty']} {order['symbol']} "
                f"({order['intent']}) - {result['status']}",
            )

        log_event("info", f"{source} {order['side']} {order['qty']} {order['symbol']} on {broker.name}: {result['status']}")
        return {"ledger_id": ledger_id, "status": result["status"], "broker_order_id": result["id"],
                "warnings": decision["warnings"], "estimate": decision["estimate"]}


async def close_position(symbol: str) -> dict:
    broker = current_broker()
    symbol = symbol.strip().upper()

    async with _order_lock:
        client_id = f"nx-{uuid.uuid4().hex[:24]}"
        held = next((p for p in await broker.positions() if p["symbol"] == symbol), None)

        if not held:
            raise OrderRejected([f"No open position in {symbol}."])

        ledger_id = record_order(client_order_id=client_id, broker=broker.name, source="manual", symbol=symbol,
                                 asset=held["asset"], side="sell" if held["qty"] > 0 else "buy", intent="close",
                                 qty=abs(held["qty"]), order_type="market", status="pending")

        try:
            result = await broker.close_position(symbol)
        except BrokerError as error:
            update_order(ledger_id, status="rejected", message=str(error)[:400])
            log_event("critical", f"Close of {symbol} failed: {error}. Its stop/target orders may already be cancelled.")
            _alert("Close failed", f"{symbol}: {error}. The position may be unprotected. Check the broker now.")
            engage_kill(f"Close of {symbol} failed")
            raise OrderRejected([str(error)], ledger_id)

        updates = {
            "status": result.get("status", "submitted"),
            "broker_order_id": result.get("id"),
        }

        if result.get("price") is not None:
            updates["fill_price"] = result["price"]
            updates["filled_at"] = result.get("filled_at") or _now()

        update_order(ledger_id, **updates)
        log_event("info", f"Closed {symbol} on {broker.name}.")
        _alert(
            "Position closed",
            f"{abs(held['qty']):g} {symbol} on {broker.name} - "
            f"{result.get('status', 'submitted')}.",
        )
        return {"status": result.get("status", "submitted")}


async def flatten_all() -> dict:
    broker = current_broker()

    async with _order_lock:
        try:
            await broker.flatten()
        except BrokerError as error:
            log_event("critical", f"Flatten failed: {error}")
            _alert("Flatten failed", str(error))
            raise OrderRejected([str(error)])

    engage_kill("Flatten all requested")
    log_event("warning", f"Flatten all sent to {broker.name}.")
    return {"status": "submitted"}


async def refresh_ledger() -> None:
    broker = current_broker()

    if not isinstance(broker, AlpacaBroker):
        return

    with connection() as conn:
        rows = conn.execute(
            "SELECT id, broker_order_id, symbol, side, qty, intent, status "
            "FROM trading_orders WHERE broker = ? AND broker_order_id IS NOT NULL "
            "AND status IN ('new','accepted','pending_new','partially_filled','held','pending_cancel') "
            "ORDER BY id DESC LIMIT 10", (broker.name,)).fetchall()

    for row in rows:
        result = await broker.order_status(row["broker_order_id"])

        if isinstance(result, dict):
            status = result.get("status")
            fill_price = result.get("fill_price")
            filled_at = result.get("filled_at")
        else:
            status, fill_price, filled_at = result, None, None

        if not status or status == row["status"]:
            continue

        updates = {"status": status}

        if fill_price is not None:
            updates["fill_price"] = fill_price
            updates["filled_at"] = filled_at or _now()
        elif status == "filled":
            updates["filled_at"] = filled_at or _now()

        update_order(row["id"], **updates)

        if status in TERMINAL_ORDER_STATUSES:
            detail = (
                f"{row['symbol']}: {row['side'].upper()} {row['qty']:g} "
                f"({row['intent']}) - {status}"
            )
            log_event(
                "info" if status == "filled" else "warning",
                f"Order {status} on {broker.name}. {detail}",
            )
            _alert(f"Order {status}", detail)


def _digest_sent_today() -> bool:
    return _get("last_digest_day") == _today()


async def maybe_daily_digest() -> None:
    """One after-close summary per trading day, only if there was activity."""
    now = datetime.now(NY)

    if now.weekday() >= 5 or now.hour < 16 or _digest_sent_today():
        return

    broker = current_broker()

    try:
        account = await broker.account()
        positions = await broker.positions()
    except Exception:
        return

    _set("last_digest_day", _today())

    if not positions and _orders_today(broker.name) == 0:
        return

    equity = _f(account.get("equity"))
    baseline = _day_baseline(broker.name, equity, account.get("last_equity"))
    pnl = equity - baseline
    label = "LIVE" if broker.live else ("PAPER" if broker.name != "sim" else "SIM")
    message = (
        f"{label}: equity ${equity:,.2f}, day P&L {pnl:+,.2f}, "
        f"{len(positions)} open position(s)."
    )
    log_event("info", f"Daily digest sent. {message}")
    _alert("Daily trading digest", message)


# --------------------------------------------------------------- watchlist


def list_watchlist() -> list[str]:
    with connection() as conn:
        return [row["symbol"] for row in conn.execute("SELECT symbol FROM trading_watchlist ORDER BY added_at, symbol")]


async def add_watch(symbol: str) -> dict:
    """Adds a symbol only if market data exists for it, and says what it actually is."""
    symbol = marketdata.clean_symbol(symbol)

    try:
        quote = await marketdata.get_quote(symbol)
    except marketdata.MarketDataError:
        raise ValueError(f"No market data for {symbol}. Check the spelling.")

    warning = None
    kind = quote.get("instrument_type")

    if symbol in marketdata.CRYPTO_NAMES and kind in marketdata.TRADABLE_TYPES:
        warning = (f"{symbol} is the US-listed {kind} \"{quote['name']}\", not the cryptocurrency. "
                   f"For the coin's own price use {symbol}-USD.")
    elif kind not in marketdata.TRADABLE_TYPES:
        warning = f"{symbol} is a {kind or 'non-stock instrument'}: analysis only. NEXUS will not place orders for it."

    with connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM trading_watchlist").fetchone()[0]

        if count >= 30:
            raise ValueError("Watchlist is limited to 30 symbols.")

        conn.execute("INSERT OR IGNORE INTO trading_watchlist (symbol, added_at) VALUES (?, ?)", (symbol, _now()))

    return {"symbols": list_watchlist(), "warning": warning}


def remove_watch(symbol: str) -> list[str]:
    with connection() as conn:
        conn.execute("DELETE FROM trading_watchlist WHERE symbol = ?", (symbol.strip().upper(),))

    return list_watchlist()


async def watchlist_quotes() -> list[dict]:
    symbols = list_watchlist()
    results = await asyncio.gather(*(marketdata.get_quote(s) for s in symbols), return_exceptions=True)
    return [r if isinstance(r, dict) else {"symbol": s, "error": str(r)} for s, r in zip(symbols, results)]


async def chart(symbol: str, range_: str) -> dict:
    bars = await marketdata.get_bars(symbol, range_)
    closes = [b["c"] for b in bars]
    return {"symbol": marketdata.clean_symbol(symbol), "bars": bars,
            "sma20": marketdata.sma(closes, 20), "sma50": marketdata.sma(closes, 50),
            "rsi14": marketdata.rsi(closes, 14), "atr14": marketdata.atr(bars, 14)}


async def run_backtest(strategy, params, symbols, range_, allow_short, cost_pct,
                       market_filter=False, market_symbol="SPY", market_sma=200) -> dict:
    cleaned = list(dict.fromkeys(marketdata.clean_symbol(s) for s in symbols))

    if not 1 <= len(cleaned) <= 10:
        raise ValueError("Backtest 1 to 10 symbols.")

    market_bars = None

    if market_filter:
        market_symbol = marketdata.clean_symbol(market_symbol)

        if marketdata.is_crypto_pair(market_symbol):
            raise ValueError(MARKET_FILTER_ERROR)

        market_sma = backtest.clean_market_sma(market_sma)
        fetched = await asyncio.gather(*(marketdata.get_bars(s, range_) for s in cleaned),
                                       marketdata.get_bars(market_symbol, range_))
        all_bars, market_bars = list(fetched[:-1]), fetched[-1]
    else:
        all_bars = await asyncio.gather(*(marketdata.get_bars(s, range_) for s in cleaned))

    auto, limits = get_auto_config(), get_limits()
    return await asyncio.to_thread(
        backtest.run_backtest, dict(zip(cleaned, all_bars)), strategy, params, allow_short, cost_pct,
        True, auto["atr_mult"], auto["reward_risk"], limits["risk_per_trade_pct"], limits["max_position_pct"],
        market_filter=market_filter, market_symbol=market_symbol, market_sma=market_sma, market_bars=market_bars)


# ------------------------------------------------------------------- status


async def briefing() -> dict:
    """Lightweight snapshot for the Overview briefing (no order activity)."""
    broker = current_broker()
    out = {
        "mode": _mode,
        "equity": None,
        "day_pnl": None,
        "day_pnl_pct": None,
        "open_positions": 0,
        "open_orders": len([
            order for order in list_orders(25)
            if order["status"] in ("new", "accepted", "pending_new", "partially_filled", "held")
        ]),
        "kill_engaged": get_kill()["engaged"],
        "market_open": None,
        "error": None,
    }

    try:
        account = await broker.account()
        positions = await broker.positions()
        equity = account["equity"]
        baseline = _day_baseline(
            broker.name, equity, account.get("last_equity")
        )
        out.update({
            "equity": round(equity, 2),
            "day_pnl": round(equity - baseline, 2),
            "day_pnl_pct": round((equity - baseline) / baseline * 100, 2) if baseline else None,
            "open_positions": len(positions),
            "market_open": await broker.clock(),
        })
    except Exception as error:
        out["error"] = f"{type(error).__name__}: {error}"

    return out


async def status() -> dict:
    broker = current_broker()
    out = {"mode": _mode, "modes": availability(), "live_enabled": live_enabled(), "kill": get_kill(),
           "limits": get_limits(), "ceilings": HARD_CEILINGS, "auto": auto_state(), "account": None,
           "positions": [], "market_open": None, "error": None, "events": list_events(15), "orders": list_orders(25)}

    try:
        if isinstance(broker, SimBroker):
            await broker.check_exits()

        out["account"] = await broker.account()
        out["positions"] = await broker.positions()
        out["market_open"] = await broker.clock()
        baseline = _day_baseline(broker.name, out["account"]["equity"], out["account"].get("last_equity"))
        out["account"]["day_pnl"] = round(out["account"]["equity"] - baseline, 2)
        out["account"]["day_pnl_pct"] = (
            round((out["account"]["equity"] - baseline) / baseline * 100, 2) if baseline else None
        )
        await refresh_ledger()
    except BrokerError as error:
        out["error"] = str(error)
    except Exception as error:
        out["error"] = f"{type(error).__name__}: {error}"

    out["guards"] = guard_report(out.get("account"), out.get("error"))
    return out


# --------------------------------------------------------------- auto-trader


def get_auto_config() -> dict:
    return {**DEFAULT_AUTO, **(_get("auto_config") or {})}


def set_auto_config(patch: dict) -> dict:
    config = get_auto_config()
    strategy = patch.get("strategy", config["strategy"])
    config["params"] = backtest.clean_params(strategy, patch.get("params", config["params"] if strategy == config["strategy"] else None))
    config["strategy"] = strategy
    symbols = [marketdata.clean_symbol(s) for s in patch.get("symbols", config["symbols"])]

    if any(marketdata.is_crypto_pair(symbol) for symbol in symbols):
        raise ValueError("Auto-trading supports US stocks and ETFs only. Crypto pairs are analysis-only.")

    if len(set(symbols)) > MAX_AUTO_SYMBOLS:
        raise ValueError(f"Auto-trading is limited to {MAX_AUTO_SYMBOLS} symbols.")

    config["symbols"] = list(dict.fromkeys(symbols))
    config["allow_short"] = bool(patch.get("allow_short", config["allow_short"]))

    for key, low, high in (("atr_mult", 0.5, 6.0), ("reward_risk", 0.5, 6.0)):
        value = float(patch.get(key, config[key]))

        if not low <= value <= high:
            raise ValueError(f"{key} must be between {low} and {high}.")

        config[key] = value

    market_symbol = marketdata.clean_symbol(patch.get("market_symbol", config["market_symbol"]))

    if marketdata.is_crypto_pair(market_symbol):
        raise ValueError(MARKET_FILTER_ERROR)

    config["market_filter"] = bool(patch.get("market_filter", config["market_filter"]))
    config["market_symbol"] = market_symbol
    config["market_sma"] = backtest.clean_market_sma(patch.get("market_sma", config["market_sma"]))

    if _auto["enabled"]:
        raise ValueError("Disable auto-trading before changing its configuration.")

    _set("auto_config", config)
    return config


def auto_state() -> dict:
    return {**_auto, "config": get_auto_config()}


def _lock_held_elsewhere() -> bool:
    if not LOCK_PATH.exists():
        return False

    try:
        pid = int(LOCK_PATH.read_text().strip())
    except (ValueError, OSError):
        return False

    return pid != os.getpid() and psutil.pid_exists(pid)


def _acquire_lock() -> bool:
    if _lock_held_elsewhere():
        return False

    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOCK_PATH.write_text(str(os.getpid()))
    return True


def _release_lock() -> None:
    try:
        if LOCK_PATH.exists() and LOCK_PATH.read_text().strip() == str(os.getpid()):
            LOCK_PATH.unlink()
    except OSError:
        pass


def enable_auto(authorized: bool, confirm: str = "") -> dict:
    broker = current_broker()
    config = get_auto_config()

    if not authorized:
        raise ValueError("Confirm that you authorize automatic order placement.")

    if not config["symbols"]:
        raise ValueError("Add at least one symbol to the auto-trader first.")

    if get_kill()["engaged"]:
        raise ValueError("Kill switch is engaged. Release it first.")

    if broker.live:
        missing = [check["label"] for check in _live_checks() if not check["ok"]]

        if missing:
            raise ValueError(f"Live trading is not ready: {', '.join(missing)}.")

    if broker.live and confirm != "AUTO LIVE":
        raise ValueError('Live auto-trading needs the exact phrase "AUTO LIVE".')

    if not _acquire_lock():
        raise ValueError("Another NEXUS process holds the trading lock. Stop it first.")

    _auto.update({"enabled": True, "broker": broker.name, "since": _now()})
    log_event("warning", f"Auto-trading ENABLED on {broker.name} for {', '.join(config['symbols'])}.")
    _alert(
        "Auto-trading enabled",
        f"{broker.name}: {', '.join(config['symbols'])}. Orders may be placed automatically.",
    )
    return auto_state()


def disable_auto(reason: str = "user request") -> None:
    if _auto["enabled"]:
        log_event("warning", f"Auto-trading disabled ({reason}).")

        if reason != "kill switch engaged":
            _alert("Auto-trading disabled", reason)

    _auto.update({"enabled": False, "broker": None, "since": None})
    _release_lock()


async def _market_context(config: dict, market_open: bool) -> dict:
    """Latest market-filter reading from completed daily bars. Fails closed."""
    symbol = config.get("market_symbol", "SPY")
    days = config.get("market_sma", 200)
    context = {"symbol": symbol, "sma_days": days, "close": None, "average": None,
               "risk_on": False, "reason": ""}

    try:
        bars = await marketdata.get_bars(symbol, "1y")

        if market_open and bars[-1]["t"] == _today():
            bars = bars[:-1]  # today's bar is still forming

        regime = backtest.market_regime(bars, days)
    except Exception as error:
        context["reason"] = f"Market filter data unavailable: {error}"
        return context

    if regime is None:
        context["reason"] = f"Not enough {symbol} history for its {days}-day SMA."
        return context

    context.update(regime)
    return context


async def _plan_symbol(symbol: str, config: dict, positions: list[dict], market_open: bool) -> dict:
    bars = await marketdata.get_bars(symbol, "1y")

    if market_open and bars[-1]["t"] == _today():
        bars = bars[:-1]  # today's bar is still forming

    target = backtest.current_target(config["strategy"], config["params"], [b["c"] for b in bars], config["allow_short"])
    held = next((p["qty"] for p in positions if p["symbol"] == symbol), 0.0)
    limits = get_limits()
    market = await _market_context(config, market_open) if config.get("market_filter") else None
    plan = {"symbol": symbol, "target": target, "held": held, "action": "hold", "reason": "Position matches signal.",
            "market": market}

    held_sign = (held > 0) - (held < 0)

    if held_sign != 0 and held_sign != target:
        plan.update(action="close", reason="Signal no longer supports the position.")
    elif held == 0 and target == 1:
        if market is not None and not market["risk_on"]:
            if market["reason"]:
                reason = f"{market['reason']} New longs are blocked."
            else:
                reason = (
                    f"Market risk-off: {market['symbol']} {market['close']:.2f} is at or below its "
                    f"{market['sma_days']}-day SMA {market['average']:.2f}. New longs are blocked."
                )
            plan.update(action="blocked", reason=reason)
        else:
            plan.update(action="open_long", reason="Bullish signal, no position.")
    elif held == 0 and target == -1:
        if config["allow_short"] and limits["allow_short"]:
            plan.update(action="open_short", reason="Bearish signal, no position.")
        else:
            plan.update(reason="Bearish signal, shorting disabled.")

    return plan


async def auto_preview() -> list[dict]:
    broker, config = current_broker(), get_auto_config()
    positions = await broker.positions()
    market_open = bool(await broker.clock())
    plans = await asyncio.gather(*(_plan_symbol(s, config, positions, market_open) for s in config["symbols"]),
                                 return_exceptions=True)
    return [p if isinstance(p, dict) else {"symbol": s, "action": "error", "reason": str(p)}
            for s, p in zip(config["symbols"], plans)]


def _auto_ran(symbol: str, broker_name: str) -> bool:
    with connection() as conn:
        return conn.execute("SELECT 1 FROM trading_auto_runs WHERE symbol = ? AND day = ? AND broker = ?",
                            (symbol, _today(), broker_name)).fetchone() is not None


def _auto_record(symbol: str, broker_name: str, action: str, detail: str) -> None:
    with connection() as conn:
        conn.execute("INSERT OR REPLACE INTO trading_auto_runs (symbol, day, broker, action, detail, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (symbol, _today(), broker_name, action, detail[:400], _now()))


def auto_log(limit: int = 30) -> list[dict]:
    with connection() as conn:
        rows = conn.execute("SELECT * FROM trading_auto_runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()

    return [dict(row) for row in rows]


async def _check_simulator_exits(broker) -> None:
    try:
        await broker.check_exits()
    except Exception as error:
        symbol = getattr(error, "symbol", None)
        where = f" on {symbol}" if symbol else ""
        message = (
            f"Simulator exit check failed{where}: "
            f"{type(error).__name__}: {error}"
        )
        log_event("error", message)

        if _auto["enabled"]:
            disable_auto("simulator exit check failed")

        _alert(
            "Exit protection failed",
            f"{message}. Open positions may not be protected by stop-loss or "
            "take-profit until the next successful check.",
        )


async def auto_tick() -> None:
    """Runs about once a minute. At most one action per symbol per day; failures are recorded, not retried."""
    broker = current_broker()

    if isinstance(broker, SimBroker):
        await _check_simulator_exits(broker)

    await check_daily_loss(broker)

    if not _auto["enabled"]:
        return

    if _auto["broker"] != broker.name:
        disable_auto("mode changed")
        return

    if get_kill()["engaged"]:
        disable_auto("kill switch engaged")
        return

    _auto["last_tick"] = _now()
    now = datetime.now(NY)

    if not await broker.clock() or now.time() < dtime(9, 45):
        return

    config = get_auto_config()
    positions = await broker.positions()

    for symbol in config["symbols"]:
        if _auto_ran(symbol, broker.name):
            continue

        try:
            plan = await _plan_symbol(symbol, config, positions, True)

            if plan["action"] in ("hold", "blocked"):
                _auto_record(symbol, broker.name, plan["action"], plan["reason"])
                continue

            if plan["action"] == "close":
                side = "sell" if plan["held"] > 0 else "buy"
                await close_position(symbol)
                _auto_record(symbol, broker.name, "close", f"{side} {abs(plan['held']):g}")
                continue

            side = "buy" if plan["action"] == "open_long" else "sell"
            sizing = await suggest_order(symbol, side, config["atr_mult"], config["reward_risk"])

            if sizing["qty"] < 1:
                _auto_record(symbol, broker.name, "skip", f"Size rounds to 0 (limited by {sizing['limited_by']}).")
                continue

            await submit_order({"symbol": symbol, "side": side, "intent": "open", "qty": sizing["qty"], "type": "market",
                                "stop_loss": sizing["stop_loss"], "take_profit": sizing["take_profit"]}, source="auto")
            _auto_record(symbol, broker.name, plan["action"], f"{side} {sizing['qty']} stop {sizing['stop_loss']}")
        except OrderRejected as error:
            _auto_record(symbol, broker.name, "rejected", str(error))
        except Exception as error:
            _auto_record(symbol, broker.name, "error", f"{type(error).__name__}: {error}")
            log_event("warning", f"Auto-trader error on {symbol}: {error}")
            _alert("Auto-trader error", f"{symbol}: {error}")
