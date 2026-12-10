"""Text normalization, content hashing, language filtering, and timestamp clamping."""

from __future__ import annotations

import hashlib
import html
import re
from datetime import UTC, datetime

_WS_RE = re.compile(r"\s+")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def collapse_ws(text: str) -> str:
    """Collapse arbitrary whitespace runs into single spaces."""
    return _WS_RE.sub(" ", text).strip()


def strip_html(text: str) -> str:
    """Strip HTML tags and unescape entities from RSS descriptions."""
    if not text:
        return ""
    unescaped = html.unescape(text)
    cleaned = _HTML_TAG_RE.sub(" ", unescaped)
    return collapse_ws(cleaned)


def normalize_for_bert(headline: str, body: str = "") -> str:
    """Collapse whitespace while preserving cashtags and emojis for BERTweet."""
    clean_head = collapse_ws(headline)
    clean_body = strip_html(body)
    if clean_body:
        return f"{clean_head} {clean_body[:500]}".strip()
    return clean_head


def compute_content_hash(headline: str, body: str = "") -> str:
    """Compute SHA-256 hash over normalized lowercase headline + bounded body excerpt."""
    normalized = collapse_ws(headline.strip().lower())
    clean_body = strip_html(body)
    if clean_body:
        normalized += "\n" + collapse_ws(clean_body.strip().lower())[:2000]
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def normalize_headline_for_cache(headline: str) -> str:
    """Normalize headline text for exact Tier 2 LLM cache keying."""
    return collapse_ws(headline.strip().lower())


def headline_cache_hash(headline: str) -> str:
    """SHA-256 hex digest for `sentiment:llm_cache:{hash}`."""
    return hashlib.sha256(normalize_headline_for_cache(headline).encode("utf-8")).hexdigest()


def is_english_text(text: str, explicit_lang: str = "en") -> bool:
    """Lightweight v1 English check (skip non-Latin / non-English items before BERT)."""
    lang = explicit_lang.strip().lower()
    if lang and not lang.startswith("en"):
        return False
    stripped = collapse_ws(text)
    if not stripped:
        return False
    letters = [ch for ch in stripped if ch.isalpha()]
    if not letters:
        return False
    latin_letters = sum(1 for ch in letters if ord(ch) < 0x0250)
    return (latin_letters / len(letters)) >= 0.75


def is_stale_news(
    published_at: datetime,
    *,
    stale_sec: int = 21600,
    now: datetime | None = None,
) -> bool:
    """Return True if published_at is older than `stale_sec` (default 6 h)."""
    ref = now or datetime.now(UTC)
    pub_utc = (
        published_at.astimezone(UTC)
        if published_at.tzinfo is not None
        else published_at.replace(tzinfo=UTC)
    )
    return (ref - pub_utc).total_seconds() > stale_sec


def clamp_timestamp_ms(published_at: datetime, *, now_ms: int | None = None) -> int:
    """Convert UTC datetime to epoch milliseconds and clamp future clock skew to now_ms."""
    pub_utc = (
        published_at.astimezone(UTC)
        if published_at.tzinfo is not None
        else published_at.replace(tzinfo=UTC)
    )
    current_ms = now_ms if now_ms is not None else int(datetime.now(UTC).timestamp() * 1000)
    ts_ms = int(pub_utc.timestamp() * 1000)
    if ts_ms <= 0:
        return current_ms
    return min(ts_ms, current_ms)
