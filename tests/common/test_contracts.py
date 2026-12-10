"""Offline unit tests for common.contracts."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from pydantic import ValidationError

from common.contracts import (
    CONTENT_TYPE_JSON,
    SCHEMA_VERSION,
    SOURCE_TO_VENUE_MAP,
    SOURCE_WIRE_NAME,
    CommandTarget,
    EmergencyCommand,
    EmergencyCommandEvent,
    EmergencyTarget,
    ExecutionReportEvent,
    MarketDataEvent,
    NotificationEvent,
    NotificationKind,
    NotificationSeverity,
    OrderRequestEvent,
    OrderStatus,
    OrderType,
    RiskParameters,
    SentimentScoreEvent,
    Side,
    SignalDirection,
    Source,
    StreamEnvelope,
    SuggestedAction,
    TimeInForce,
    TradeSignalEvent,
    make_bar_event_id,
    make_flatten_client_order_id,
)


def test_enum_short_aliases_and_wire_names() -> None:
    assert NotificationKind.FILL == NotificationKind.NOTIFICATION_KIND_FILL == 1
    assert NotificationKind.RISK_BREACH == NotificationKind.NOTIFICATION_KIND_RISK_BREACH == 2
    assert NotificationKind.DAILY_PNL == NotificationKind.NOTIFICATION_KIND_DAILY_PNL == 3
    assert NotificationKind.COMMAND_ACK == NotificationKind.NOTIFICATION_KIND_COMMAND_ACK == 4
    assert NotificationKind.SYSTEM == NotificationKind.NOTIFICATION_KIND_SYSTEM == 5
    assert NotificationKind.SENTIMENT == NotificationKind.NOTIFICATION_KIND_SENTIMENT == 6

    assert NotificationSeverity.INFO == NotificationSeverity.NOTIFICATION_SEVERITY_INFO == 1
    assert NotificationSeverity.WARN == NotificationSeverity.NOTIFICATION_SEVERITY_WARN == 2
    assert NotificationSeverity.CRITICAL == NotificationSeverity.NOTIFICATION_SEVERITY_CRITICAL == 3

    assert EmergencyCommand.KILL == 1
    assert EmergencyCommand.PAUSE == 2
    assert EmergencyCommand.RESUME == 3

    assert EmergencyTarget is CommandTarget
    assert EmergencyTarget.EXECUTOR == 1
    assert EmergencyTarget.ENGINE == 2
    assert EmergencyTarget.BOTH == 3

    assert OrderStatus.CREATED == 1
    assert OrderStatus.SUBMITTING == 2
    assert OrderStatus.NEW == 3
    assert OrderStatus.PARTIALLY_FILLED == 4
    assert OrderStatus.FILLED == 5
    assert OrderStatus.CANCELED == 6
    assert OrderStatus.REJECTED == 7
    assert OrderStatus.EXPIRED == 8

    assert SuggestedAction.NONE == 1
    assert SuggestedAction.BULLISH_IMPULSE == 2
    assert SuggestedAction.BEARISH_IMPULSE == 3
    assert SuggestedAction.ATTENUATE == 4

    assert Side.BUY == 1 and Side.SELL == 2
    assert OrderType.MARKET == 1 and OrderType.LIMIT == 2
    assert TimeInForce.DAY == 1 and TimeInForce.GTC == 2 and TimeInForce.IOC == 3 and TimeInForce.FOK == 4
    assert SignalDirection.LONG == 1 and SignalDirection.SHORT == 2 and SignalDirection.FLAT == 3 and SignalDirection.HOLD == 4

    assert SOURCE_WIRE_NAME[Source.SOURCE_ALPACA] == "ALPACA"
    assert SOURCE_WIRE_NAME[Source.SOURCE_BINANCE] == "BINANCE"
    assert SOURCE_WIRE_NAME[Source.SOURCE_BYBIT] == "BYBIT"
    assert SOURCE_WIRE_NAME[Source.SOURCE_OKX] == "OKX"
    assert SOURCE_TO_VENUE_MAP[Source.SOURCE_OKX] == "okx_demo"


def test_deterministic_bar_event_id_and_flatten_client_order_id() -> None:
    id1 = make_bar_event_id("BTC/USDT", 1772668800000, Source.SOURCE_OKX)
    id2 = make_bar_event_id("BTC/USDT", 1772668800000, Source.OKX)
    id3 = make_bar_event_id("BTC/USDT", 1772668800000, Source.SOURCE_BINANCE)
    assert id1 == id2
    assert id1 != id3
    uuid.UUID(id1)

    flat_id = make_flatten_client_order_id(
        "BTC/USDT", "8f3c1a2e-4b55-4c1d-9a10-0c8e2b7d4411", "okx_demo"
    )
    assert flat_id == "kill_btc_usdt_8f3c1a2e_okx"

    with pytest.raises(ValueError):
        make_flatten_client_order_id("BTC/USDT", "bad", "okx_demo")


def test_market_data_event_roundtrip_and_decimal_safety() -> None:
    eid = make_bar_event_id("BTC/USDT", 1772668800000, Source.SOURCE_OKX)
    bar = MarketDataEvent(
        event_id=eid,
        symbol="BTC/USDT",
        timestamp_ms=1772668800000,
        open=Decimal("64250.50"),
        high=Decimal("64300.00"),
        low=Decimal("64200.00"),
        close=Decimal("64280.25"),
        volume=Decimal("12.345"),
        vwap=None,
        exchange="okx",
        source="OKX",
    )
    wire = bar.model_dump_json()
    raw = json.loads(wire)
    assert raw["open"] == "64250.50"
    assert raw["vwap"] == ""
    assert raw["source"] == 7

    parsed = MarketDataEvent.from_json_wire(
        json.dumps({**raw, "future_additive_field": "ignored"})
    )
    assert parsed.close == Decimal("64280.25")
    assert parsed.vwap is None
    assert parsed.source == Source.SOURCE_OKX

    with pytest.raises((TypeError, ValidationError)):
        MarketDataEvent(
            event_id=eid,
            symbol="BTC/USDT",
            timestamp_ms=1772668800000,
            open=64250.5,  # type: ignore[arg-type]
            high=Decimal(64300),
            low=Decimal(64200),
            close=Decimal(64280),
            volume=Decimal(1),
            source=Source.SOURCE_OKX,
        )

    with pytest.raises(ValidationError):
        MarketDataEvent(
            event_id=eid,
            symbol="BTCUSDT",
            timestamp_ms=1772668800000,
            open=Decimal(1),
            high=Decimal(1),
            low=Decimal(1),
            close=Decimal(1),
            volume=Decimal(1),
            source=Source.SOURCE_COINGECKO,
        )


def test_order_request_validation_and_flatten_id() -> None:
    req = OrderRequestEvent(
        event_id=str(uuid.uuid4()),
        client_order_id="kill_btc_usdt_8f3c1a2e_okx",
        symbol="BTC/USDT",
        action=Side.SELL,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.01"),
        timestamp_ms=1772668800100,
        risk_parameters=RiskParameters(max_notional=Decimal(1000), max_deviation_bps=200),
        venue="okx_demo",
    )
    assert req.time_in_force == TimeInForce.GTC

    with pytest.raises(ValidationError):
        OrderRequestEvent(
            event_id=str(uuid.uuid4()),
            client_order_id="kill_btc_usdt_8f3c1a2e",  # retired unsuffixed format
            symbol="BTC/USDT",
            action=Side.SELL,
            order_type=OrderType.MARKET,
            quantity=Decimal("0.01"),
            timestamp_ms=1772668800100,
            risk_parameters=RiskParameters(max_notional=Decimal(1000), max_deviation_bps=200),
            venue="okx_demo",
        )

    with pytest.raises(ValidationError):
        OrderRequestEvent(
            event_id=str(uuid.uuid4()),
            client_order_id=str(uuid.uuid4()),
            symbol="BTC/USDT",
            action=Side.BUY,
            order_type=OrderType.LIMIT,
            notional=Decimal(100),
            timestamp_ms=1772668800100,
            risk_parameters=RiskParameters(max_notional=Decimal(1000), max_deviation_bps=200),
            venue="okx_demo",
        )


def test_notification_payload_dict_and_stream_envelope() -> None:
    notif = NotificationEvent(
        event_id=str(uuid.uuid4()),
        timestamp_ms=1772668800500,
        severity=NotificationSeverity.INFO,
        kind=NotificationKind.FILL,
        title="Order Filled",
        body="Filled 0.01 BTC/USDT",
        symbol="BTC/USDT",
        payload_json={"price": "64280.25", "qty": "0.01"},  # type: ignore[arg-type]
        venue="okx_demo",
    )
    assert isinstance(notif.payload_json, str)
    assert notif.payload_dict == {"price": "64280.25", "qty": "0.01"}

    env = StreamEnvelope.wrap(notif)
    assert env.schema_name == "baturtrade.v1.NotificationEvent"
    assert env.schema_version == SCHEMA_VERSION
    assert env.content_type == CONTENT_TYPE_JSON
    assert env.venue == "okx_demo"
    unwrapped = env.unwrap()
    assert isinstance(unwrapped, NotificationEvent)
    assert unwrapped.payload_dict == {"price": "64280.25", "qty": "0.01"}

    with pytest.raises(ValidationError):
        NotificationEvent(
            event_id=str(uuid.uuid4()),
            timestamp_ms=1772668800500,
            severity=NotificationSeverity.INFO,
            kind=NotificationKind.FILL,
            title="Missing venue",
            body="Should fail",
            venue="",
        )


def test_other_contract_models_wrap_unwrap() -> None:
    sig = TradeSignalEvent(
        event_id=str(uuid.uuid4()),
        strategy_name="symbolic_stub",
        symbol="BTC/USD",
        timestamp_ms=1772668800000,
        direction=SignalDirection.HOLD,
        confidence=0.5,
        venue="alpaca_paper",
    )
    rep = ExecutionReportEvent(
        event_id=str(uuid.uuid4()),
        client_order_id=str(uuid.uuid4()),
        symbol="ETH/USDT",
        status=OrderStatus.FILLED,
        filled_qty=Decimal("1.0"),
        remaining_qty=Decimal(0),
        timestamp_ms=1772668800200,
        venue="binance_testnet",
    )
    sent = SentimentScoreEvent(
        event_id=str(uuid.uuid4()),
        source_id="rss-1",
        symbol="BTC/USDT",
        timestamp_ms=1772668800300,
        raw_score=0.4,
        suggested_action=SuggestedAction.ATTENUATE,
    )
    cmd = EmergencyCommandEvent(
        event_id=str(uuid.uuid4()),
        timestamp_ms=1772668800400,
        command=EmergencyCommand.KILL,
        target=EmergencyTarget.BOTH,
        requested_by_user_id="12345",
        chat_id="12345",
        venue="",
    )
    for model in (sig, rep, sent, cmd):
        env = StreamEnvelope.wrap(model)
        assert env.unwrap() == model
