"""Rate-limited CoinGecko off-bus poller with TTL cache and 429 backoff."""

from __future__ import annotations

import asyncio
import time
from decimal import Decimal
from typing import Any

import httpx
import structlog

from common.paper_gate import guarded_async_client
from ingest.coingecko.limiter import TokenBucket
from ingest.models import MacroSnapshot
from ingest.symbols import COINGECKO_ID_BY_SYMBOL

logger = structlog.get_logger(__name__)


def _opt_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    return Decimal(str(value))


class CoinGeckoPoller:
    """Fetches CoinGecko macro metadata into an in-memory TTL cache (never `market.bars`)."""

    def __init__(
        self,
        ids: list[str],
        period_s: float = 900.0,
        *,
        api_base: str = "https://api.coingecko.com/api/v3",
        api_key: str = "",
    ) -> None:
        self._ids = ids
        self._period_s = period_s
        self._base = api_base.rstrip("/")
        self._key = api_key.strip()
        self._bucket = TokenBucket(rate_per_min=8.0, burst=2)
        self._cache: dict[str, tuple[float, Any]] = {}
        self.snapshots: dict[str, MacroSnapshot] = {}
        self.rate_limit_hits: int = 0

    def enabled(self) -> bool:
        return bool(self._key and self._ids)

    async def run(self, stop: asyncio.Event) -> None:
        if not self.enabled():
            logger.warning("coingecko_poller_disabled_no_key_or_ids")
            await stop.wait()
            return
        while not stop.is_set():
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception(
                    "coingecko_poll_cycle_failed",
                    retry_in_s=self._period_s,
                )
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._period_s)
            except TimeoutError:
                pass

    async def poll_once(self) -> dict[str, MacroSnapshot]:
        """Run one CoinGecko markets + global refresh cycle and update `self.snapshots`."""
        if not self.enabled():
            return {}

        header_name = (
            "x-cg-pro-api-key" if "pro-api.coingecko.com" in self._base else "x-cg-demo-api-key"
        )
        headers = {header_name: self._key}
        async with guarded_async_client("COINGECKO", timeout=20.0) as client:
            markets = await self._get(
                client,
                "/coins/markets",
                {"vs_currency": "usd", "ids": ",".join(self._ids), "per_page": 250},
                headers,
                cache_key=f"markets:{','.join(sorted(self._ids))}",
                ttl=60.0,
            )
            global_body = await self._get(
                client,
                "/global",
                {},
                headers,
                cache_key="global",
                ttl=120.0,
            )

        now_ms = int(time.time() * 1000)
        btc_dom: Decimal | None = None
        if isinstance(global_body, dict):
            mcap_pct = (global_body.get("data") or {}).get("market_cap_percentage") or {}
            btc_dom = _opt_decimal(mcap_pct.get("btc"))

        by_id: dict[str, dict[str, Any]] = {}
        if isinstance(markets, list):
            for entry in markets:
                if isinstance(entry, dict) and entry.get("id"):
                    by_id[str(entry["id"])] = entry

        for sym, cg_id in COINGECKO_ID_BY_SYMBOL.items():
            entry = by_id.get(cg_id)
            if entry is None:
                continue
            rank_raw = entry.get("market_cap_rank")
            self.snapshots[sym] = MacroSnapshot(
                timestamp_ms=now_ms,
                symbol=sym,
                coingecko_id=cg_id,
                market_cap_rank=int(rank_raw) if rank_raw is not None else None,
                market_cap_usd=_opt_decimal(entry.get("market_cap")),
                volume_24h_usd=_opt_decimal(entry.get("total_volume")),
                circulating_supply=_opt_decimal(entry.get("circulating_supply")),
                btc_dominance_pct=btc_dom,
            )

        logger.debug(
            "coingecko_snapshot_refreshed",
            coins=len(by_id),
            snapshots=len(self.snapshots),
        )
        return dict(self.snapshots)

    async def _get(
        self,
        client: httpx.AsyncClient,
        path: str,
        params: dict[str, Any],
        headers: dict[str, str],
        cache_key: str,
        ttl: float,
    ) -> Any:
        now = time.monotonic()
        hit = self._cache.get(cache_key)
        if hit and hit[0] > now:
            return hit[1]

        await self._bucket.acquire()
        resp = await client.get(self._base + path, params=params, headers=headers)
        if resp.status_code == 429:
            self.rate_limit_hits += 1
            retry_raw = resp.headers.get("Retry-After", "5")
            try:
                retry_s = max(0.1, float(retry_raw))
            except ValueError:
                retry_s = 5.0
            logger.warning("coingecko_http_429_backoff", path=path, retry_in_s=retry_s)
            await asyncio.sleep(retry_s)
            await self._bucket.acquire()
            resp = await client.get(self._base + path, params=params, headers=headers)

        resp.raise_for_status()
        body = resp.json()
        self._cache[cache_key] = (time.monotonic() + ttl, body)
        return body
