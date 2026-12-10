"""Guarded Binance Spot Testnet REST klines gap-filler."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from common.paper_gate import guarded_async_client

from ingest.binance.decode import decode_rest_kline
from ingest.models import CanonicalBar
from ingest.symbols import to_vendor


class GeoBlockError(RuntimeError):
    """Raised on HTTP 451/403/418 or restricted-location responses."""


async def iter_klines(
    rest_base_url: str,
    vendor_symbol: str,
    start_ms: int,
    end_ms: int,
) -> AsyncIterator[list[Any]]:
    """Iterate closed 1m klines from Binance Spot Testnet `/v3/klines`."""
    url = f"{rest_base_url.rstrip('/')}/v3/klines"
    params: dict[str, Any] = {
        "symbol": vendor_symbol,
        "interval": "1m",
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": 1000,
    }
    async with guarded_async_client("BINANCE", timeout=30.0) as client:
        while True:
            resp = await client.get(url, params=params)
            body_low = resp.text.lower()
            if (
                resp.status_code in (403, 418, 451)
                or "restricted location" in body_low
                or "unavailable in your region" in body_low
            ):
                raise GeoBlockError(
                    f"http_451_or_geo: binance status={resp.status_code} body={resp.text[:200]}"
                )
            resp.raise_for_status()
            rows = resp.json()
            if not rows:
                return
            for row in rows:
                if int(row[6]) <= end_ms:
                    yield row
            next_start = int(rows[-1][0]) + 60_000
            if next_start >= end_ms or len(rows) < 1000:
                return
            params["startTime"] = next_start


async def fetch_gap_bars(
    rest_base_url: str,
    canonical_symbols: list[str],
    start_ms: int,
    end_ms: int,
) -> list[CanonicalBar]:
    """Fetch and decode missing Binance Spot Testnet 1Min bars over `(start_ms, end_ms]`."""
    if not canonical_symbols or end_ms <= start_ms:
        return []
    allowed = set(canonical_symbols)
    out: list[CanonicalBar] = []
    for sym in canonical_symbols:
        vendor = to_vendor("BINANCE", sym)
        async for row in iter_klines(rest_base_url, vendor, start_ms, end_ms):
            bar = decode_rest_kline(vendor, row, allowed_symbols=allowed)
            if bar is not None and start_ms < bar.timestamp_ms <= end_ms:
                out.append(bar)
    out.sort(key=lambda bar: (bar.symbol, bar.timestamp_ms))
    return out
