"""Delayed market data from Yahoo Finance's public chart endpoint, plus indicators.

No API key. Data is delayed and unofficial; treat it as informational. Order
execution never relies on it alone: brokers validate orders themselves.
"""

import re
import time

import httpx

YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
HEADERS = {"User-Agent": "Mozilla/5.0 (NEXUS local dashboard)"}
# US stock/ETF tickers (BRK-B, BF.B) or Yahoo crypto pairs (BTC-USD).
SYMBOL_RE = re.compile(r"^([A-Z]{1,5}([.-][A-Z]{1,2})?|[A-Z]{2,6}-USD)$")
# Tickers people often type meaning the coin; on US exchanges they are different instruments.
CRYPTO_NAMES = {"BTC", "ETH", "XRP", "DOGE", "SOL", "ADA", "LTC", "BNB", "DOT", "AVAX", "SHIB", "MATIC", "LINK", "TRX"}
TRADABLE_TYPES = ("EQUITY", "ETF")
RANGES = ("1mo", "3mo", "6mo", "1y", "2y", "5y", "10y")
QUOTE_TTL = 15
BARS_TTL = 600

_transport: httpx.AsyncBaseTransport | None = None  # tests inject a mock here
_cache: dict[tuple, tuple[float, object]] = {}


class MarketDataError(Exception):
    pass


def clean_symbol(value: str) -> str:
    symbol = (value or "").strip().upper()

    if not SYMBOL_RE.match(symbol):
        raise ValueError(f"Invalid symbol: {value!r}")

    return symbol


async def _chart(symbol: str, range_: str, interval: str) -> dict:
    url = YAHOO_URL.format(symbol=symbol)

    try:
        async with httpx.AsyncClient(timeout=10, headers=HEADERS, transport=_transport) as client:
            response = await client.get(url, params={"range": range_, "interval": interval})
    except httpx.HTTPError as error:
        raise MarketDataError(f"Market data request failed: {error}") from error

    if response.status_code != 200:
        raise MarketDataError(f"Market data returned HTTP {response.status_code} for {symbol}")

    try:
        result = response.json()["chart"]["result"][0]
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise MarketDataError(f"No market data for {symbol}") from error

    return result


async def get_bars(symbol: str, range_: str = "1y") -> list[dict]:
    """Daily OHLCV bars, oldest first. Rows with missing prices are dropped."""
    symbol = clean_symbol(symbol)

    if range_ not in RANGES:
        raise ValueError(f"range must be one of {', '.join(RANGES)}")

    key = ("bars", symbol, range_)
    hit = _cache.get(key)

    if hit and time.time() - hit[0] < BARS_TTL:
        return hit[1]

    result = await _chart(symbol, range_, "1d")
    quote = (result.get("indicators", {}).get("quote") or [{}])[0]
    stamps = result.get("timestamp") or []
    bars = []

    for index, stamp in enumerate(stamps):
        try:
            o, h, low, c = (quote[name][index] for name in ("open", "high", "low", "close"))
        except (KeyError, IndexError, TypeError):
            continue

        if None in (o, h, low, c):
            continue

        volume = (quote.get("volume") or [0] * len(stamps))[index] or 0
        day = time.strftime("%Y-%m-%d", time.gmtime(stamp))
        bars.append({"t": day, "o": float(o), "h": float(h), "l": float(low), "c": float(c), "v": int(volume)})

    if len(bars) < 2:
        raise MarketDataError(f"Not enough price history for {symbol}")

    _cache[key] = (time.time(), bars)
    return bars


def is_crypto_pair(symbol: str) -> bool:
    return symbol.endswith("-USD")


async def get_quote(symbol: str) -> dict:
    symbol = clean_symbol(symbol)
    key = ("quote", symbol)
    hit = _cache.get(key)

    if hit and time.time() - hit[0] < QUOTE_TTL:
        return hit[1]

    result = await _chart(symbol, "5d", "1d")
    meta = result.get("meta") or {}
    price = meta.get("regularMarketPrice")

    if not isinstance(price, (int, float)) or price <= 0:
        raise MarketDataError(f"No price for {symbol}")

    previous = meta.get("chartPreviousClose") or meta.get("previousClose") or price
    stamp = meta.get("regularMarketTime") or 0
    quote = {
        "symbol": symbol,
        "name": (meta.get("longName") or meta.get("shortName") or "")[:80],
        "instrument_type": (meta.get("instrumentType") or "").upper() or None,
        "exchange": meta.get("fullExchangeName") or meta.get("exchangeName"),
        "price": float(price),
        "prev_close": float(previous),
        "change_pct": (price / previous - 1) * 100 if previous else 0.0,
        "time": int(stamp),
        "age_seconds": max(0, int(time.time() - stamp)) if stamp else None,
    }
    _cache[key] = (time.time(), quote)
    return quote


# --------------------------------------------------------------- indicators


def sma(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    total = 0.0

    for index, value in enumerate(values):
        total += value

        if index >= period:
            total -= values[index - period]

        if index >= period - 1:
            out[index] = total / period

    return out


def rsi(values: list[float], period: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(values)

    if len(values) <= period:
        return out

    gain = loss = 0.0

    for index in range(1, period + 1):
        change = values[index] - values[index - 1]
        gain += max(change, 0)
        loss += max(-change, 0)

    gain /= period
    loss /= period

    def value(g: float, loss: float) -> float:
        return 100.0 if loss == 0 else 100 - 100 / (1 + g / loss)

    out[period] = value(gain, loss)

    for index in range(period + 1, len(values)):
        change = values[index] - values[index - 1]
        gain = (gain * (period - 1) + max(change, 0)) / period
        loss = (loss * (period - 1) + max(-change, 0)) / period
        out[index] = value(gain, loss)

    return out


def atr(bars: list[dict], period: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(bars)

    if len(bars) <= period:
        return out

    ranges = []

    for index in range(1, len(bars)):
        prev_close = bars[index - 1]["c"]
        ranges.append(max(
            bars[index]["h"] - bars[index]["l"],
            abs(bars[index]["h"] - prev_close),
            abs(bars[index]["l"] - prev_close),
        ))

    current = sum(ranges[:period]) / period
    out[period] = current

    for index in range(period + 1, len(bars)):
        current = (current * (period - 1) + ranges[index - 1]) / period
        out[index] = current

    return out
