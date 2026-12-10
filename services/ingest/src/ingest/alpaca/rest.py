"""Guarded Alpaca historical crypto bars REST gap-filler."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from common.paper_gate import guarded_async_client

from ingest.alpaca.decode import decode_bar
from ingest.models import CanonicalBar


def _bars_endpoint(rest_url: str) -> str:
    base = rest_url.rstrip("/")
    return base if base.endswith("/bars") else f"{base}/bars"


async def iter_historical_bars(
    rest_url: str,
    api_key: str,
    api_secret: str,
    symbols: list[str],
    start: datetime,
    end: datetime,
    timeframe: str = "1Min",
) -> AsyncIterator[dict[str, Any]]:
    """Iterate historical Alpaca crypto bars in ascending `(symbol, t)` order."""
    if not symbols:
        return

    url = _bars_endpoint(rest_url)
    headers: dict[str, str] = {}
    if api_key and api_secret:
        headers["APCA-API-KEY-ID"] = api_key
        headers["APCA-API-SECRET-KEY"] = api_secret

    params: dict[str, Any] = {
        "symbols": ",".join(symbols),
        "timeframe": timeframe,
        "start": start.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "end": end.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "limit": 10000,
        "sort": "asc",
    }

    async with guarded_async_client("ALPACA", timeout=30.0) as client:
        while True:
            resp = await client.get(url, headers=headers, params=params)
            resp.raise_for_status()
            body = resp.json()
            bars_by_sym = body.get("bars") or {}
            rows: list[dict[str, Any]] = []
            for sym, group in bars_by_sym.items():
                for item in group:
                    row = dict(item)
                    row.setdefault("S", sym)
                    rows.append(row)
            rows.sort(key=lambda r: (str(r.get("S") or ""), str(r.get("t") or "")))
            for row in rows:
                yield row
            token = body.get("next_page_token")
            if not token:
                return
            params["page_token"] = token


async def fetch_gap_bars(
    rest_url: str,
    api_key: str,
    api_secret: str,
    symbols: list[str],
    start_ms: int,
    end_ms: int,
) -> list[CanonicalBar]:
    """Fetch and decode missing closed 1Min bars over `(start_ms, end_ms]`."""
    if not symbols or end_ms <= start_ms:
        return []
    start_dt = datetime.fromtimestamp(start_ms / 1000.0, tz=UTC)
    end_dt = datetime.fromtimestamp(end_ms / 1000.0, tz=UTC)
    allowed = set(symbols)
    out: list[CanonicalBar] = []
    async for row in iter_historical_bars(
        rest_url,
        api_key,
        api_secret,
        symbols,
        start_dt,
        end_dt,
    ):
        bar = decode_bar(row, allowed_symbols=allowed)
        if bar is not None and start_ms < bar.timestamp_ms <= end_ms:
            out.append(bar)
    return out
