"""Offline tests for vendor WS frame decoding, contracts, and IngestSettings aliases."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from common.contracts import MarketDataEvent, Source, StreamEnvelope, make_bar_event_id
from ingest.alpaca.decode import decode_bar as decode_alpaca_bar
from ingest.alpaca.decode import decode_quote as decode_alpaca_quote
from ingest.alpaca.decode import decode_trade as decode_alpaca_trade
from ingest.binance.decode import decode_closed_kline as decode_binance_kline
from ingest.binance.decode import decode_trade as decode_binance_trade
from ingest.bybit.decode import decode_confirmed_klines as decode_bybit_klines
from ingest.bybit.decode import decode_trades as decode_bybit_trades
from ingest.config import IngestSettings
from ingest.okx.decode import decode_confirmed_candles as decode_okx_candles
from ingest.okx.decode import decode_trades as decode_okx_trades

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "ws"


def _load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def test_alpaca_decode_and_contract() -> None:
    fx = _load_fixture("alpaca.json")
    assert decode_alpaca_bar(fx["unclosed_u"]) is None
    assert decode_alpaca_bar(fx["daily_d"]) is None

    bar = decode_alpaca_bar(fx["closed_b"])
    assert bar is not None
    assert bar.symbol == "BTC/USD"
    assert bar.timeframe == "1Min"
    assert bar.source == Source.SOURCE_ALPACA
    assert bar.event_id == make_bar_event_id("BTC/USD", bar.timestamp_ms, Source.SOURCE_ALPACA)

    contract = bar.to_contract()
    assert isinstance(contract, MarketDataEvent)
    wire = json.loads(contract.model_dump_json())
    assert wire["open"] == "64250.50"
    assert wire["volume"] == "12.45"
    assert wire["timeframe"] == "1Min"
    assert wire["source"] == int(Source.SOURCE_ALPACA)

    env = StreamEnvelope.wrap(contract)
    fields = env.to_redis_fields()
    assert fields["source"] == "ALPACA"
    assert fields["symbol"] == "BTC/USD"
    assert isinstance(env.unwrap(), MarketDataEvent)

    trade = decode_alpaca_trade(fx["trade_t"])
    quote = decode_alpaca_quote(fx["quote_q"])
    assert trade is not None and trade.kind == "trade" and trade.price == Decimal("3450.25")
    assert quote is not None and quote.kind == "quote" and quote.ask_price == Decimal("3450.50")


def test_binance_decode_closed_and_zero_volume() -> None:
    fx = _load_fixture("binance.json")
    assert decode_binance_kline(fx["unclosed_kline"]) is None

    bar = decode_binance_kline(fx["closed_kline"])
    assert bar is not None
    assert bar.symbol == "BTC/USDT"
    assert bar.timeframe == "1Min"
    assert bar.source == Source.SOURCE_BINANCE
    assert bar.event_id == make_bar_event_id("BTC/USDT", 1772668800000, Source.SOURCE_BINANCE)

    zero_bar = decode_binance_kline(fx["closed_zero_volume"])
    assert zero_bar is not None
    assert zero_bar.symbol == "ETH/USDT"
    assert zero_bar.volume == Decimal(0)
    assert zero_bar.vwap is None
    assert zero_bar.to_contract().volume == Decimal(0)

    trade = decode_binance_trade(fx["trade"])
    assert trade is not None and trade.taker_side == "buy"


def test_bybit_decode_confirmed_only() -> None:
    fx = _load_fixture("bybit.json")
    assert decode_bybit_klines(fx["subscribe_ack"]) == []
    assert decode_bybit_klines(fx["unconfirmed_kline"]) == []

    bars = decode_bybit_klines(fx["confirmed_kline"])
    assert len(bars) == 1
    bar = bars[0]
    assert bar.symbol == "BTC/USDT"
    assert bar.timeframe == "1Min"
    assert bar.source == Source.SOURCE_BYBIT
    assert bar.event_id == make_bar_event_id("BTC/USDT", 1772668800000, Source.SOURCE_BYBIT)

    ticks = decode_bybit_trades(fx["trade"])
    assert len(ticks) == 1
    assert ticks[0].symbol == "ETH/USDT"
    assert ticks[0].taker_side == "buy"


def test_okx_decode_confirmed_only_and_distinct_event_ids() -> None:
    fx_okx = _load_fixture("okx.json")
    fx_bin = _load_fixture("binance.json")
    fx_byb = _load_fixture("bybit.json")

    assert decode_okx_candles(fx_okx["subscribe_ack"]) == []
    assert decode_okx_candles(fx_okx["unconfirmed_candle"]) == []

    okx_bars = decode_okx_candles(fx_okx["confirmed_candle"])
    assert len(okx_bars) == 1
    okx_bar = okx_bars[0]
    assert okx_bar.symbol == "BTC/USDT"
    assert okx_bar.timeframe == "1Min"
    assert okx_bar.source == Source.SOURCE_OKX

    bin_bar = decode_binance_kline(fx_bin["closed_kline"])
    byb_bar = decode_bybit_klines(fx_byb["confirmed_kline"])[0]
    assert bin_bar is not None
    assert len({okx_bar.event_id, bin_bar.event_id, byb_bar.event_id}) == 3

    ticks = decode_okx_trades(fx_okx["trade"])
    assert len(ticks) == 1
    assert ticks[0].symbol == "ETH/USDT"
    assert ticks[0].taker_side == "sell"


def test_ingest_settings_canonical_and_alias_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRADING_MODE", "paper")
    for key in (
        "INGEST_SYMBOLS_ALPACA_PAPER",
        "INGEST_SYMBOLS_ALPACA",
        "INGEST_SYMBOLS",
        "INGEST_SYMBOLS_BINANCE_TESTNET",
        "INGEST_SYMBOLS_BINANCE",
        "INGEST_SYMBOLS_BYBIT_TESTNET",
        "INGEST_SYMBOLS_BYBIT",
        "INGEST_SYMBOLS_OKX_DEMO",
        "INGEST_SYMBOLS_OKX",
        "DATABASE_URL",
        "POSTGRES_DSN",
    ):
        monkeypatch.delenv(key, raising=False)

    # Fallback to aliases when canonical names are unset
    monkeypatch.setenv("INGEST_SYMBOLS", "ETH/USD")
    monkeypatch.setenv("INGEST_SYMBOLS_BINANCE", "BTC/USDT")
    monkeypatch.setenv("POSTGRES_DSN", "postgresql://alias:pass@localhost:5432/db")
    alias_cfg = IngestSettings(_env_file=None)
    assert alias_cfg.symbols_alpaca_paper == ["ETH/USD"]
    assert alias_cfg.symbols_binance_testnet == ["BTC/USDT"]
    assert alias_cfg.database_url == "postgresql://alias:pass@localhost:5432/db"

    # Canonical names override aliases
    monkeypatch.setenv("INGEST_SYMBOLS_ALPACA_PAPER", "BTC/USD,ETH/USD")
    monkeypatch.setenv("INGEST_SYMBOLS_BINANCE_TESTNET", "ETH/USDT")
    monkeypatch.setenv("INGEST_SYMBOLS_BYBIT_TESTNET", "BTC/USDT")
    monkeypatch.setenv("INGEST_SYMBOLS_OKX_DEMO", "BTC/USDT,ETH/USDT")
    monkeypatch.setenv("DATABASE_URL", "postgresql://canon:pass@pooler.supabase.com:6543/postgres")
    canon_cfg = IngestSettings(_env_file=None)
    assert canon_cfg.symbols_alpaca_paper == ["BTC/USD", "ETH/USD"]
    assert canon_cfg.symbols_binance_testnet == ["ETH/USDT"]
    assert canon_cfg.symbols_bybit_testnet == ["BTC/USDT"]
    assert canon_cfg.symbols_okx_demo == ["BTC/USDT", "ETH/USDT"]
    assert canon_cfg.database_url == "postgresql://canon:pass@pooler.supabase.com:6543/postgres"
    assert canon_cfg.okx_ws_business_url == "wss://wspap.okx.com:8443/ws/v5/business"
