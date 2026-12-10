"""HTTP client for Agent 3 decision engine (/healthz, /admin/lanes) and optional ingest health."""

from __future__ import annotations

from typing import Any

import httpx

from telegram_gw.executors import QUERY_TIMEOUT
from telegram_gw.models import EngineHealthResponse, EngineLanesResponse


class EngineClient:
    """Read-only HTTP client for Agent 3 engine health and lane state inspection."""

    def __init__(
        self,
        base_url: str,
        client: httpx.AsyncClient,
        *,
        ingest_base_url: str = "",
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._ingest_base_url = ingest_base_url.rstrip("/")
        self._client = client

    @property
    def base_url(self) -> str:
        return self._base_url

    async def get_health(self) -> EngineHealthResponse:
        resp = await self._client.get(f"{self._base_url}/healthz", timeout=QUERY_TIMEOUT)
        resp.raise_for_status()
        return EngineHealthResponse.model_validate(resp.json())

    async def get_lanes(self) -> EngineLanesResponse:
        resp = await self._client.get(f"{self._base_url}/admin/lanes", timeout=QUERY_TIMEOUT)
        resp.raise_for_status()
        return EngineLanesResponse.model_validate(resp.json())

    async def get_ingest_health(self) -> dict[str, Any] | None:
        if not self._ingest_base_url:
            return None
        resp = await self._client.get(f"{self._ingest_base_url}/healthz", timeout=QUERY_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {"status": "ok"}
