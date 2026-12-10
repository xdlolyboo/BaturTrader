"""Guarded OKX unsigned public REST candle gap-filler."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from common.paper_gate import guarded_async_client

from ingest.models import CanonicalBar
from ingest.okx.decode import decode_rest_candle
from ingest.symbols import to_vendor


async def iter_candles(
    rest_base_url: str,
    inst_id: str,
    after_ms: int | None = None,
    before_ms: int | None = None,
) -> AsyncIterator[list[str]]:
    """Iterate confirmed 1m OKX candles in ascending timestamp order (reversing newest-first)."""
    url = f"{rest_base_url.rstrip('/')}/api/v5/market/history-candles"
    params: dict[str, Any] = {"instId": inst_id, "bar": "1m", "limit": "300"}
    if after_ms is not None:
        params["after"] = str(after_ms)
    if before_ms is not None:
        params["before"] = str(before_ms)

    async with guarded_async_client("OKX", timeout=30.0) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        body = resp.json()
        if str(body.get("code")) != "0":
            raise RuntimeError(f"okx candles error: {body!r}")
        rows = list(body.get("data") or [])
        rows.reverse()  # OKX returns newest-first
        for row in rows:
            if len(row) >= 9 and str(row[8]) == "1":
                yield row


async def fetch_gap_bars(
    rest_base_url: str,
    canonical_symbols: list[str],
    start_ms: int,
    end_ms: int,
) -> list[CanonicalBar]:
    """Fetch and decode missing OKX confirmed 1Min bars over `(start_ms, end_ms]`."""
    if not canonical_symbols or end_ms <= start_ms:
        return []
    allowed = set(canonical_symbols)
    out: list[CanonicalBar] = []
    for sym in canonical_symbols:
        inst_id = to_vendor("OKX", sym)
        async for row in iter_candles(rest_base_url, inst_id, after_ms=end_ms + 60_000):
            bar = decode_rest_candle(inst_id, row, allowed_symbols=allowed)
            if bar is not None and start_ms < bar.timestamp_ms <= end_ms:
                out.append(bar)
    out.sort(key=lambda bar: (bar.symbol, bar.timestamp_ms))
    return out
