"""Symbol handling: plain crypto names are distinct from Yahoo -USD pairs."""

import pytest

from app import marketdata


@pytest.mark.parametrize("raw", ["btc", " BTC ", "btc-usd", "eth-usd"])
def test_symbols_are_upper_cased_and_trimmed(raw):
    assert marketdata.clean_symbol(raw) == raw.strip().upper()


def test_plain_crypto_ticker_is_not_rewritten_to_a_usd_pair():
    assert marketdata.clean_symbol("BTC") == "BTC"
    assert marketdata.is_crypto_pair("BTC") is False
    assert "BTC" in marketdata.CRYPTO_NAMES


def test_usd_pair_is_recognised_as_crypto():
    assert marketdata.clean_symbol("btc-usd") == "BTC-USD"
    assert marketdata.is_crypto_pair("BTC-USD") is True


def test_invalid_symbol_is_rejected():
    for value in ("", "TOO-LONG-SYMBOL", "BTC/USD", "$$$"):
        with pytest.raises(ValueError):
            marketdata.clean_symbol(value)
