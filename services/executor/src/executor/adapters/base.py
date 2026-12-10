"""Pluggable BrokerAdapter protocols."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from common.conncheck import ProbeResult

from executor.adapters.rules import AssetRules
from executor.domain import (
    AccountSummary,
    ActionRecord,
    AssetBalance,
    ClientIDCodec,
    ExecutionReport,
    OrderRequest,
    OrderResponse,
    OrderState,
    Position,
    Venue,
)


@runtime_checkable
class BrokerAdapter(Protocol):
    """Minimal broker adapter interface."""

    venue: Venue

    async def connect(self) -> None: ...
    async def submit_order(self, order: OrderRequest) -> OrderResponse: ...
    async def cancel_order(self, client_order_id: str, symbol: str | None = None) -> None: ...
    async def get_order_status(
        self, client_order_id: str, symbol: str | None = None
    ) -> OrderState | None: ...
    async def get_account(self) -> AccountSummary: ...
    async def get_positions(self) -> list[Position]: ...
    def stream_order_updates(self) -> AsyncIterator[ExecutionReport]: ...
    async def close(self) -> None: ...


@runtime_checkable
class ExtendedBrokerAdapter(BrokerAdapter, Protocol):
    """Full adapter contract used by OMS, Risk, Reconciler, and Admin API."""

    @property
    def candle_source(self) -> str: ...

    @property
    def client_ids(self) -> ClientIDCodec: ...

    async def cancel_all_open_orders(self) -> int: ...
    async def get_asset_rules(self, symbol: str) -> AssetRules: ...
    async def get_assets(self) -> list[AssetBalance]: ...
    async def list_recent_actions(
        self, limit: int = 10, fills_only: bool = False
    ) -> list[ActionRecord]: ...


@runtime_checkable
class SignedProber(Protocol):
    """Read-only signed connectivity probe interface."""

    async def probe_signed_rest(self) -> ProbeResult: ...
    async def probe_private_ws(self) -> ProbeResult: ...
