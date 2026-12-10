"""Shared httpx.AsyncClient pool for all four executor admin URLs."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel

from telegram_gw.models import (
    AdminAccountResponse,
    AdminActionsResponse,
    AdminAssetsResponse,
    AdminHealthResponse,
    AdminKillRequest,
    AdminKillResponse,
    AdminKillSwitchResponse,
    AdminOrdersResponse,
    AdminPositionsResponse,
)
from telegram_gw.venue import CANONICAL_VENUES, VenueId

T = TypeVar("T", bound=BaseModel)

QUERY_TIMEOUT = httpx.Timeout(connect=2.0, read=3.0, write=3.0, pool=2.0)
KILL_TIMEOUT = httpx.Timeout(connect=3.0, read=10.0, write=5.0, pool=2.0)


class ExecutorClientPool:
    """Strictly read-only GET inspect calls + POST /admin/kill. Never exposes order submission."""

    def __init__(self, base_urls: dict[VenueId, str], client: httpx.AsyncClient) -> None:
        self._urls: dict[VenueId, str] = {v: url.rstrip("/") for v, url in base_urls.items()}
        self._client = client

    def base_url(self, venue: VenueId) -> str:
        return self._urls[venue]

    async def _get_model(
        self,
        venue: VenueId,
        path: str,
        model_cls: type[T],
        params: dict[str, Any] | None = None,
    ) -> T:
        url = f"{self._urls[venue]}{path}"
        resp = await self._client.get(url, params=params, timeout=QUERY_TIMEOUT)
        resp.raise_for_status()
        return model_cls.model_validate(resp.json())

    async def get_health(self, venue: VenueId) -> AdminHealthResponse:
        return await self._get_model(venue, "/healthz", AdminHealthResponse)

    async def get_kill_switch(self, venue: VenueId) -> AdminKillSwitchResponse:
        return await self._get_model(venue, "/admin/kill-switch", AdminKillSwitchResponse)

    async def get_account(self, venue: VenueId) -> AdminAccountResponse:
        return await self._get_model(venue, "/admin/account", AdminAccountResponse)

    async def get_assets(self, venue: VenueId) -> AdminAssetsResponse:
        return await self._get_model(venue, "/admin/assets", AdminAssetsResponse)

    async def get_positions(self, venue: VenueId) -> AdminPositionsResponse:
        return await self._get_model(venue, "/admin/positions", AdminPositionsResponse)

    async def get_orders(self, venue: VenueId) -> AdminOrdersResponse:
        return await self._get_model(venue, "/admin/orders", AdminOrdersResponse)

    async def get_actions(self, venue: VenueId, limit: int = 10) -> AdminActionsResponse:
        return await self._get_model(
            venue,
            "/admin/actions",
            AdminActionsResponse,
            params={"limit": min(max(limit, 1), 50)},
        )

    async def post_kill(self, venue: VenueId, req: AdminKillRequest) -> AdminKillResponse:
        url = f"{self._urls[venue]}/admin/kill"
        resp = await self._client.post(
            url, json=req.model_dump(mode="json"), timeout=KILL_TIMEOUT
        )
        resp.raise_for_status()
        return AdminKillResponse.model_validate(resp.json())

    async def fanout(
        self, fn: Callable[[VenueId], Coroutine[Any, Any, T]]
    ) -> dict[VenueId, T | BaseException]:
        results = await asyncio.gather(
            *(fn(v) for v in CANONICAL_VENUES), return_exceptions=True
        )
        return dict(zip(CANONICAL_VENUES, results, strict=True))
