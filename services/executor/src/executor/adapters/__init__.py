"""Broker adapter factory enforcing paper-only sandbox instantiation."""

from __future__ import annotations

from typing import Any

import httpx

from common.paper_gate import assert_paper_trading_mode
from executor.adapters.alpaca import AlpacaPaperAdapter
from executor.adapters.base import BrokerAdapter, ExtendedBrokerAdapter, SignedProber
from executor.adapters.binance import BinanceTestnetAdapter
from executor.adapters.bybit import BybitTestnetAdapter
from executor.adapters.okx import OkxDemoAdapter
from executor.config import ExecutorSettings
from executor.domain import PaperGateViolationError, Venue


def build_adapter(
    settings: ExecutorSettings,
    *,
    price_repo: Any,
    order_store: Any,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> ExtendedBrokerAdapter:
    """Build the single venue-isolated paper adapter for EXECUTOR_BROKER."""
    assert_paper_trading_mode(settings.trading_mode)

    raw_broker = (
        settings.executor_broker.value
        if isinstance(settings.executor_broker, Venue)
        else str(settings.executor_broker)
    )
    if raw_broker.endswith("_live"):
        raise PaperGateViolationError(
            f"P0 SAFETY GATE: Refusing live broker factory {raw_broker!r}"
        )

    if settings.executor_broker == Venue.ALPACA_PAPER:
        return AlpacaPaperAdapter(
            settings, price_repo, order_store, http_transport=http_transport
        )
    if settings.executor_broker == Venue.BINANCE_TESTNET:
        return BinanceTestnetAdapter(
            settings, price_repo, order_store, http_transport=http_transport
        )
    if settings.executor_broker == Venue.BYBIT_TESTNET:
        return BybitTestnetAdapter(
            settings, price_repo, order_store, http_transport=http_transport
        )
    if settings.executor_broker == Venue.OKX_DEMO:
        return OkxDemoAdapter(
            settings, price_repo, order_store, http_transport=http_transport
        )
    raise PaperGateViolationError(f"Unsupported broker: {raw_broker!r}")


def build_adapter_by_name(
    broker_name: str,
    settings: ExecutorSettings,
    *,
    price_repo: Any,
    order_store: Any,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> ExtendedBrokerAdapter:
    """Explicit string-keyed adapter builder that refuses *_live and unknown venues."""
    if broker_name.strip().lower().endswith("_live"):
        raise PaperGateViolationError(
            f"P0 SAFETY GATE: Refusing live broker factory {broker_name!r}"
        )
    try:
        venue = Venue(broker_name.strip().lower())
    except ValueError as exc:
        raise PaperGateViolationError(f"Unknown or non-sandbox broker {broker_name!r}") from exc
    copied = settings.model_copy(update={"executor_broker": venue})
    return build_adapter(
        copied, price_repo=price_repo, order_store=order_store, http_transport=http_transport
    )


__all__ = [
    "AlpacaPaperAdapter",
    "BinanceTestnetAdapter",
    "BrokerAdapter",
    "BybitTestnetAdapter",
    "ExtendedBrokerAdapter",
    "OkxDemoAdapter",
    "SignedProber",
    "build_adapter",
    "build_adapter_by_name",
]
