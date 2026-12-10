"""News and social media ingest adapters with strict forbidden-venue-host guard."""

from sentiment.adapters.base import (
    FORBIDDEN_VENUE_DOMAINS,
    FORBIDDEN_VENUE_HOSTS,
    AsyncTokenBucket,
    NewsAdapter,
    assert_no_venue_host,
    create_sentiment_http_client,
    forbidden_venue_host_hook,
)
from sentiment.adapters.cryptopanic import CryptoPanicAdapter
from sentiment.adapters.reddit import RedditAdapter
from sentiment.adapters.rss import RssAdapter, RssFeedConfig, load_feeds_config
from sentiment.adapters.twitter import TwitterAdapter

__all__ = [
    "FORBIDDEN_VENUE_DOMAINS",
    "FORBIDDEN_VENUE_HOSTS",
    "AsyncTokenBucket",
    "CryptoPanicAdapter",
    "NewsAdapter",
    "RedditAdapter",
    "RssAdapter",
    "RssFeedConfig",
    "TwitterAdapter",
    "assert_no_venue_host",
    "create_sentiment_http_client",
    "forbidden_venue_host_hook",
    "load_feeds_config",
]
