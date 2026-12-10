"""Optional v1.1 Reddit adapter (disabled by default; meme/shitpost pre-drop)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import structlog

from sentiment.adapters.base import AsyncTokenBucket, create_sentiment_http_client
from sentiment.models import CanonicalDocument

logger = structlog.get_logger(__name__)

DEFAULT_SUBREDDITS: tuple[str, ...] = ("CryptoCurrency", "Bitcoin", "ethereum", "ethtrader")
_LOW_QUALITY_FLAIRS: frozenset[str] = frozenset({"meme", "memes", "shitpost", "comedy", "satire"})


def is_low_quality_reddit_post(flair: str | None) -> bool:
    """Return True if a Reddit post flair denotes meme/shitpost noise."""
    if not flair:
        return False
    norm = flair.strip().lower().strip("[]")
    return any(tok in norm for tok in _LOW_QUALITY_FLAIRS)


class RedditAdapter:
    """Async Reddit new-post adapter respecting 60 req/min + 2s floor."""

    source_key = "reddit"

    def __init__(
        self,
        *,
        enabled: bool = False,
        subreddits: tuple[str, ...] = DEFAULT_SUBREDDITS,
        user_agent: str = "baturtrade-sentiment/0.1",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.enabled = enabled
        self.subreddits = subreddits
        self.user_agent = user_agent
        self._owns_client = client is None
        self._client = client or create_sentiment_http_client(timeout=10.0)
        self._limiter = AsyncTokenBucket(rate_per_minute=60.0, min_interval_sec=2.0)

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def fetch_once(self) -> list[CanonicalDocument]:
        if not self.enabled:
            return []

        docs: list[CanonicalDocument] = []
        headers = {"User-Agent": self.user_agent}
        for sub in self.subreddits:
            await self._limiter.acquire()
            url = f"https://www.reddit.com/r/{sub}/new.json?limit=25"
            try:
                resp = await self._client.get(url, headers=headers)
                if resp.status_code == 429:
                    logger.warning("reddit_rate_limited", subreddit=sub)
                    continue
                resp.raise_for_status()
                data: dict[str, Any] = resp.json()
            except PermissionError:
                raise
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("reddit_fetch_failed", subreddit=sub, error=str(exc))
                continue

            children = (data.get("data") or {}).get("children") or []
            for child in children:
                post = child.get("data") or {}
                post_id = str(post.get("id") or "").strip()
                title = str(post.get("title") or "").strip()
                if not post_id or not title:
                    continue
                flair = post.get("link_flair_text")
                low_q = is_low_quality_reddit_post(flair)
                created_utc = float(post.get("created_utc") or 0.0)
                published = (
                    datetime.fromtimestamp(created_utc, tz=UTC)
                    if created_utc > 0
                    else datetime.now(UTC)
                )
                docs.append(
                    CanonicalDocument(
                        source="reddit",
                        source_item_id=f"{sub}:{post_id}",
                        symbols=(),
                        headline=title,
                        body=str(post.get("selftext") or "").strip(),
                        url=f"https://www.reddit.com{post.get('permalink', '')}",
                        published_at=published,
                        author=post.get("author"),
                        language="en",
                        raw_payload={"subreddit": sub, "flair": flair},
                        quality_flag="low" if low_q else "ok",
                        priority=2,
                    )
                )
        return docs
