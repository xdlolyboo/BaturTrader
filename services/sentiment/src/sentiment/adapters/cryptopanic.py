"""Configurable CryptoPanic REST adapter (disabled by default in v1 free-RSS launch)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog

from sentiment.adapters.base import AsyncTokenBucket, create_sentiment_http_client
from sentiment.models import CanonicalDocument

logger = structlog.get_logger(__name__)


def _parse_iso_utc(raw: str | None) -> datetime:
    if not raw:
        return datetime.now(UTC)
    try:
        dt = datetime.fromisoformat(raw)
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return datetime.now(UTC)


class CryptoPanicAdapter:
    """Optional CryptoPanic REST poller supporting /api/v1/posts/ or /api/developer/v2/posts/."""

    source_key = "cryptopanic"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://cryptopanic.com/api/v1/posts/",
        enabled: bool = False,
        client: httpx.AsyncClient | None = None,
        rate_per_minute: float = 10.0,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.strip()
        self.enabled = enabled
        self._owns_client = client is None
        self._client = client or create_sentiment_http_client(timeout=10.0)
        self._limiter = AsyncTokenBucket(rate_per_minute=rate_per_minute)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def fetch_once(self) -> list[CanonicalDocument]:
        if not self.enabled or not self.api_key:
            return []

        await self._limiter.acquire()
        params = {
            "auth_token": self.api_key,
            "kind": "news",
            "public": "true",
        }
        resp = await self._client.get(self.base_url, params=params)
        if resp.status_code == 429:
            retry_after = float(resp.headers.get("retry-after", "5") or "5")
            logger.warning("cryptopanic_rate_limited", retry_after=retry_after)
            await asyncio.sleep(min(retry_after, 60.0))
            return []
        resp.raise_for_status()

        payload: dict[str, Any] = resp.json()
        docs: list[CanonicalDocument] = []
        for item in payload.get("results", []):
            title = str(item.get("title") or "").strip()
            item_id = str(item.get("id") or "").strip()
            if not title or not item_id:
                continue
            currencies = tuple(
                str(c.get("code")).strip().upper()
                for c in (item.get("currencies") or [])
                if isinstance(c, dict) and c.get("code")
            )
            votes = item.get("votes") or {}
            important = bool(votes.get("important", 0))
            docs.append(
                CanonicalDocument(
                    source="cryptopanic",
                    source_item_id=item_id,
                    symbols=currencies,
                    headline=title,
                    body="",
                    url=str(item.get("url") or ""),
                    published_at=_parse_iso_utc(item.get("published_at")),
                    author=(item.get("source") or {}).get("title"),
                    language="en",
                    raw_payload=dict(item),
                    quality_flag="ok",
                    priority=0 if important else 1,
                )
            )
        return docs
