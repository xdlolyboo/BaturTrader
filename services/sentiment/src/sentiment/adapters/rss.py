"""Free keyless RSS feed adapter with ETag / If-Modified-Since caching."""

from __future__ import annotations

import calendar
import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import feedparser
import httpx
import structlog
import yaml

from sentiment.adapters.base import create_sentiment_http_client
from sentiment.models import CanonicalDocument
from sentiment.settings import DEFAULT_CONFIG_DIR

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RssFeedConfig:
    """Configuration for a single RSS/Atom feed."""

    name: str
    url: str
    credibility: str = "MEDIUM"
    poll_interval_sec: int = 60
    enabled: bool = True


DEFAULT_FEEDS: tuple[RssFeedConfig, ...] = (
    RssFeedConfig("coindesk", "https://www.coindesk.com/arc/outboundfeeds/rss/", "HIGH", 60, True),
    RssFeedConfig("theblock", "https://www.theblock.co/rss.xml", "HIGH", 60, True),
    RssFeedConfig("cointelegraph", "https://cointelegraph.com/rss", "MEDIUM", 60, True),
    RssFeedConfig("decrypt", "https://decrypt.co/feed", "MEDIUM", 60, True),
    RssFeedConfig("bitcoinmagazine", "https://bitcoinmagazine.com/.rss/full/", "MEDIUM", 60, True),
)


def load_feeds_config(path: Path | None = None) -> list[RssFeedConfig]:
    """Load RSS feeds from YAML configuration, falling back to built-in defaults."""
    target = path or (DEFAULT_CONFIG_DIR / "feeds.yaml")
    if not target.exists():
        return [f for f in DEFAULT_FEEDS if f.enabled]
    raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    entries = raw.get("feeds", [])
    feeds: list[RssFeedConfig] = []
    for item in entries:
        cfg = RssFeedConfig(
            name=str(item["name"]),
            url=str(item["url"]),
            credibility=str(item.get("credibility", "MEDIUM")).upper(),
            poll_interval_sec=int(item.get("poll_interval_sec", 60)),
            enabled=bool(item.get("enabled", True)),
        )
        if cfg.enabled:
            feeds.append(cfg)
    return feeds


def _parse_entry_published(entry: Any) -> datetime:
    parsed_tuple = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed_tuple is not None:
        try:
            ts = calendar.timegm(parsed_tuple)
            return datetime.fromtimestamp(ts, tz=UTC)
        except (TypeError, ValueError, OverflowError):
            pass
    return datetime.now(UTC)


def _entry_item_id(feed_name: str, entry: Any, headline: str, link: str) -> str:
    raw_id = str(entry.get("id") or entry.get("guid") or link or "").strip()
    if raw_id:
        digest = hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:16]
        return f"{feed_name}:{digest}"
    fallback = hashlib.sha256(f"{feed_name}:{headline}".encode()).hexdigest()[:16]
    return f"{feed_name}:{fallback}"


class RssAdapter:
    """Keyless RSS poller sending ETag / If-Modified-Since headers per feed."""

    source_key = "rss"

    def __init__(
        self,
        feeds: list[RssFeedConfig] | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.feeds = feeds if feeds is not None else load_feeds_config()
        self._owns_client = client is None
        self._client = client or create_sentiment_http_client(timeout=timeout)
        self._etags: dict[str, str] = {}
        self._last_modified: dict[str, str] = {}

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def fetch_feed(self, feed: RssFeedConfig) -> list[CanonicalDocument]:
        headers: dict[str, str] = {"User-Agent": "baturtrade-sentiment/0.1"}
        if feed.url in self._etags:
            headers["If-None-Match"] = self._etags[feed.url]
        if feed.url in self._last_modified:
            headers["If-Modified-Since"] = self._last_modified[feed.url]

        resp = await self._client.get(feed.url, headers=headers)
        if resp.status_code == 304:
            return []
        resp.raise_for_status()

        if etag := resp.headers.get("etag"):
            self._etags[feed.url] = etag
        if last_mod := resp.headers.get("last-modified"):
            self._last_modified[feed.url] = last_mod

        parsed = feedparser.parse(resp.text)
        docs: list[CanonicalDocument] = []
        for entry in parsed.entries:
            headline = str(entry.get("title") or "").strip()
            if not headline:
                continue
            body = str(entry.get("summary") or entry.get("description") or "").strip()
            link = str(entry.get("link") or feed.url).strip()
            tags = tuple(
                str(t.get("term")).strip()
                for t in (entry.get("tags") or [])
                if isinstance(t, dict) and t.get("term")
            )
            docs.append(
                CanonicalDocument(
                    source="rss",
                    source_item_id=_entry_item_id(feed.name, entry, headline, link),
                    symbols=tags,
                    headline=headline,
                    body=body,
                    url=link,
                    published_at=_parse_entry_published(entry),
                    author=str(entry.get("author")) if entry.get("author") else None,
                    language="en",
                    raw_payload={
                        "feed": feed.name,
                        "credibility": feed.credibility,
                        "link": link,
                    },
                    quality_flag="ok",
                    priority=1,
                )
            )
        return docs

    async def fetch_once(self) -> list[CanonicalDocument]:
        all_docs: list[CanonicalDocument] = []
        for feed in self.feeds:
            if not feed.enabled:
                continue
            try:
                all_docs.extend(await self.fetch_feed(feed))
            except PermissionError:
                raise
            except (httpx.HTTPError, ValueError, RuntimeError) as exc:
                logger.warning("rss_feed_fetch_failed", feed=feed.name, error=str(exc))
        return all_docs
