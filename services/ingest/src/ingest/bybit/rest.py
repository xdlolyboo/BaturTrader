"""Guarded Bybit V5 Testnet Spot REST klines gap-filler."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from common.paper_gate import guarded_async_client

from ingest.bybit.decode import decode_rest_kline
from ingest.models import CanonicalBar
from ingest.symbols import to_vendor


async def iter_klines(
    rest_base_url: str,
    vendor_symbol: str,
    start_ms: int,
    end_ms: int,
) -> AsyncIterator[list[str]]:
    """Iterate closed 1Min klines in ascending timestamp order (reversing Bybit newest-first)."""
    url = f"{rest_base_url.rstrip('/')}/v5/market/kline"
    params: dict[str, Any] = {
        "category": "spot",
        "symbol": vendor_symbol,
        "interval": "1",
        "start": start_ms,
        "end": end_ms,
        "limit": 1000,
    }
    async with guarded_async_client("BYBIT", timeout=30.0) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        body = resp.json()
        if body.get("retCode") != 0:
            raise RuntimeError(f"bybit kline error: {body!r}")
        rows = list(body.get("result", {}).get("list") or [])
        rows.reverse()  # Bybit returns newest-first
        for row in rows:
            if int(row[0]) + 60_000 <= end_ms:
                yield row


async def fetch_gap_bars(
    rest_base_url: str,
    canonical_symbols: list[str],
    start_ms: int,
    end_ms: int,
) -> list[CanonicalBar]:
    """Fetch and decode missing Bybit V5 testnet spot 1Min bars over `(start_ms, end_ms]`."""
    if not canonical_symbols or end_ms <= start_ms:
        return []
    allowed = set(canonical_symbols)
    out: list[CanonicalBar] = []
    for sym in canonical_symbols:
        vendor = to_vendor("BYBIT", sym)
        async for row in iter_klines(rest_base_url, vendor, start_ms, end_ms):
            bar = decode_rest_kline(vendor, row, allowed_symbols=allowed)
            if bar is not None and start_ms < bar.timestamp_ms <= end_ms:
                out.append(bar)
    out.sort(key=lambda bar: (bar.symbol, bar.timestamp_ms))
    return out
