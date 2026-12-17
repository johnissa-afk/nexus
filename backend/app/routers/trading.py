"""Trading status, orders, risk limits, watchlist, backtest, and auto-trader routes."""

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .. import marketdata, trade_journal, trading

router = APIRouter(tags=["trading"])


def _bad_request(error: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(error))


class OrderBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=24)
    asset: Literal["stock", "option"] = "stock"
    side: Literal["buy", "sell"]
    intent: Literal["open", "close"] = "open"
    qty: int = Field(gt=0, le=100000)
    type: Literal["market", "limit"] = "market"
    limit_price: float | None = Field(default=None, gt=0)
    stop_loss: float | None = Field(default=None, gt=0)
    take_profit: float | None = Field(default=None, gt=0)
    confirm: str = Field(default="", max_length=40)


class ModeBody(BaseModel):
    mode: Literal["sim", "alpaca_paper", "alpaca_live"]
    confirm: str = Field(default="", max_length=40)


class TestConnectionBody(BaseModel):
    mode: Literal["sim", "alpaca_paper", "alpaca_live"] = "alpaca_paper"


class KillBody(BaseModel):
    engaged: bool
    confirm: str = Field(default="", max_length=40)


class LimitsBody(BaseModel):
    max_position_pct: float | None = None
    risk_per_trade_pct: float | None = None
    daily_loss_pct: float | None = None
    max_open_positions: int | None = None
    max_order_notional: float | None = None
    max_orders_per_day: int | None = None
    max_option_premium_pct: float | None = None
    allow_short: bool | None = None
    allow_options: bool | None = None


class SizeBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    side: Literal["buy", "sell"]
    atr_mult: float = Field(default=2.0, ge=0.5, le=6.0)
    reward_risk: float = Field(default=2.0, ge=0.5, le=6.0)


class BacktestBody(BaseModel):
    strategy: Literal["sma_cross", "sma_trend", "rsi_reversion"]
    params: dict[str, float] = Field(default_factory=dict)
    symbols: list[str] = Field(min_length=1, max_length=10)
    range: Literal["1y", "2y", "5y", "10y"] = "5y"
    allow_short: bool = False
    cost_pct: float = Field(default=0.30, ge=0, le=5)
    market_filter: bool = False
    market_symbol: str = Field(default="SPY", max_length=20)
    market_sma: int = 200


class AutoConfigBody(BaseModel):
    strategy: Literal["sma_cross", "sma_trend", "rsi_reversion"] | None = None
    params: dict[str, float] | None = None
    symbols: list[str] | None = Field(default=None, max_length=10)
    allow_short: bool | None = None
    atr_mult: float | None = None
    reward_risk: float | None = None
    market_filter: bool | None = None
    market_symbol: str | None = Field(default=None, max_length=20)
    market_sma: int | None = None


class AutoEnableBody(BaseModel):
    authorized: bool = False
    confirm: str = Field(default="", max_length=40)


class JournalBody(BaseModel):
    note: str = Field(default="", max_length=trade_journal.MAX_NOTE)
    tags: list[str] = Field(default_factory=list, max_length=trade_journal.MAX_TAGS)
    rating: int | None = Field(default=None, ge=1, le=5)


@router.get("/api/trading/orders")
async def trading_orders(limit: int = 20):
    return {
        "orders": await asyncio.to_thread(
            trading.list_orders, max(1, min(limit, 100))
        )
    }


@router.get("/api/trading/status")
async def trading_status():
    return await trading.status()


@router.post("/api/trading/mode")
async def trading_mode(request: ModeBody):
    try:
        return {"mode": trading.set_mode(request.mode, request.confirm)}
    except ValueError as error:
        raise _bad_request(error)


@router.post("/api/trading/test-connection")
async def trading_test_connection(request: TestConnectionBody):
    try:
        return await trading.test_connection(request.mode)
    except ValueError as error:
        raise _bad_request(error)


@router.post("/api/trading/kill")
async def trading_kill(request: KillBody):
    if request.engaged:
        trading.engage_kill("Engaged by user")
    elif request.confirm == "RELEASE":
        trading.release_kill()
    else:
        raise HTTPException(
            status_code=422,
            detail='Type "RELEASE" to release the kill switch.',
        )

    return trading.get_kill()


@router.put("/api/trading/limits")
async def trading_limits(request: LimitsBody):
    try:
        return trading.set_limits(request.model_dump(exclude_none=True))
    except ValueError as error:
        raise _bad_request(error)


@router.get("/api/trading/watchlist")
async def trading_watchlist():
    return {"quotes": await trading.watchlist_quotes()}


@router.post("/api/trading/watchlist/{symbol}")
async def trading_watch_add(symbol: str):
    try:
        return await trading.add_watch(symbol)
    except ValueError as error:
        raise _bad_request(error)


@router.delete("/api/trading/watchlist/{symbol}")
async def trading_watch_remove(symbol: str):
    return {"symbols": await asyncio.to_thread(trading.remove_watch, symbol)}


@router.get("/api/trading/chart/{symbol}")
async def trading_chart(
    symbol: str,
    range: Literal["1mo", "3mo", "6mo", "1y", "2y"] = "6mo",
):
    try:
        return await trading.chart(symbol, range)
    except ValueError as error:
        raise _bad_request(error)
    except marketdata.MarketDataError as error:
        raise HTTPException(status_code=502, detail=str(error))


@router.post("/api/trading/size")
async def trading_size(request: SizeBody):
    try:
        return await trading.suggest_order(
            request.symbol, request.side, request.atr_mult, request.reward_risk
        )
    except ValueError as error:
        raise _bad_request(error)
    except (marketdata.MarketDataError, trading.BrokerError) as error:
        raise HTTPException(status_code=502, detail=str(error))


@router.post("/api/trading/orders/preview")
async def trading_preview(request: OrderBody):
    return await trading.preview_order(request.model_dump(exclude={"confirm"}))


@router.post("/api/trading/orders")
async def trading_order(request: OrderBody):
    try:
        return await trading.submit_order(
            request.model_dump(exclude={"confirm"}), "manual", request.confirm
        )
    except ValueError as error:
        raise _bad_request(error)
    except trading.OrderRejected as error:
        raise HTTPException(status_code=422, detail="; ".join(error.reasons))


@router.post("/api/trading/positions/{symbol}/close")
async def trading_close(symbol: str):
    try:
        return await trading.close_position(symbol)
    except trading.OrderRejected as error:
        raise HTTPException(status_code=422, detail="; ".join(error.reasons))


@router.post("/api/trading/flatten")
async def trading_flatten():
    try:
        return await trading.flatten_all()
    except trading.OrderRejected as error:
        raise HTTPException(status_code=502, detail="; ".join(error.reasons))


@router.post("/api/trading/backtest")
async def trading_backtest(request: BacktestBody):
    try:
        return await trading.run_backtest(
            request.strategy, request.params, request.symbols, request.range,
            request.allow_short, request.cost_pct,
            request.market_filter, request.market_symbol, request.market_sma,
        )
    except ValueError as error:
        raise _bad_request(error)
    except marketdata.MarketDataError as error:
        raise HTTPException(status_code=502, detail=str(error))


@router.get("/api/trading/auto")
async def trading_auto():
    return {
        "auto": trading.auto_state(),
        "log": await asyncio.to_thread(trading.auto_log),
    }


@router.put("/api/trading/auto/config")
async def trading_auto_config(request: AutoConfigBody):
    try:
        return trading.set_auto_config(request.model_dump(exclude_none=True))
    except ValueError as error:
        raise _bad_request(error)


@router.get("/api/trading/auto/preview")
async def trading_auto_preview():
    try:
        return {"plans": await trading.auto_preview()}
    except trading.BrokerError as error:
        raise HTTPException(status_code=502, detail=str(error))


@router.post("/api/trading/auto/enable")
async def trading_auto_enable(request: AutoEnableBody):
    try:
        return trading.enable_auto(request.authorized, request.confirm)
    except ValueError as error:
        raise _bad_request(error)


@router.post("/api/trading/auto/disable")
async def trading_auto_disable():
    trading.disable_auto("user request")
    return trading.auto_state()


@router.get("/api/trading/analytics")
async def trading_analytics(
    broker: Literal["all", "sim", "alpaca_paper", "alpaca_live"] = "all",
    days: int = Query(default=0, ge=0, le=3650),
):
    return await asyncio.to_thread(trade_journal.analytics, broker, days)


@router.get("/api/trading/journal")
async def trading_journal(
    broker: Literal["all", "sim", "alpaca_paper", "alpaca_live"] = "all",
    days: int = Query(default=0, ge=0, le=3650),
    symbol: str | None = None,
    tag: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
):
    return await asyncio.to_thread(
        trade_journal.journal, broker, days, symbol, tag, limit
    )


@router.put("/api/trading/journal/{trade_key}")
async def trading_journal_save(trade_key: str, request: JournalBody):
    try:
        return await asyncio.to_thread(
            trade_journal.save_journal_entry,
            trade_key,
            request.note,
            request.tags,
            request.rating,
        )
    except ValueError as error:
        raise _bad_request(error)


@router.delete("/api/trading/journal/{trade_key}")
async def trading_journal_delete(trade_key: str):
    removed = await asyncio.to_thread(trade_journal.delete_journal_entry, trade_key)
    return {"ok": True, "removed": removed}
