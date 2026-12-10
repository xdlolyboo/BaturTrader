"""Optional Twitter/X adapter stub (disabled in v1 unless SENTIMENT_TWITTER_ENABLED=true)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from sentiment.adapters.base import create_sentiment_http_client
from sentiment.models import CanonicalDocument


class TwitterAdapter:
    """Stub Twitter/X adapter gated behind SENTIMENT_TWITTER_ENABLED=true."""

    source_key = "twitter"

    def __init__(
        self,
        *,
        enabled: bool = False,
        bearer_token: str = "",
        min_followers: int = 10_000,
        allowlisted_handles: frozenset[str] = frozenset(),
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.enabled = enabled
        self.bearer_token = bearer_token.strip()
        self.min_followers = min_followers
        self.allowlisted_handles = frozenset(h.lower() for h in allowlisted_handles)
        self._owns_client = client is None
        self._client = client or create_sentiment_http_client(timeout=10.0)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def is_account_eligible(self, handle: str, followers_count: int) -> bool:
        """Apply follower floor unless account is explicitly allowlisted."""
        if handle.strip().lstrip("@").lower() in self.allowlisted_handles:
            return True
        return followers_count >= self.min_followers

    def parse_tweet(self, payload: dict[str, Any]) -> CanonicalDocument | None:
        """Parse a single filtered-stream tweet dict if account passes follower gate."""
        author_info = payload.get("author") or {}
        handle = str(author_info.get("username") or "")
        followers = int(author_info.get("followers_count") or 0)
        if not self.is_account_eligible(handle, followers):
            return None
        tweet_id = str(payload.get("id") or "").strip()
        text = str(payload.get("text") or "").strip()
        if not tweet_id or not text:
            return None
        return CanonicalDocument(
            source="twitter",
            source_item_id=tweet_id,
            symbols=(),
            headline=text[:500],
            body=text,
            url=f"https://x.com/i/web/status/{tweet_id}",
            published_at=datetime.now(UTC),
            author=handle or None,
            language=str(payload.get("lang") or "en"),
            raw_payload=dict(payload),
            quality_flag="ok",
            priority=2,
        )

    async def fetch_once(self) -> list[CanonicalDocument]:
        if not self.enabled or not self.bearer_token:
            return []
        return []
