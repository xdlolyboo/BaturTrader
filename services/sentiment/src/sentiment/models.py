"""Internal domain dataclasses for the sentiment pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

QualityFlag = Literal["ok", "low", "stale"]
VerificationStatus = Literal[
    "ok",
    "invalid",
    "error",
    "budget",
    "circuit_open",
    "cache_hit",
    "skipped",
]


@dataclass(frozen=True, slots=True)
class CanonicalDocument:
    """Normalized ingest document produced by all news/social adapters."""

    source: str  # rss | cryptopanic | reddit | twitter
    source_item_id: str  # stable vendor/feed item identifier
    symbols: tuple[str, ...]  # canonical BASE/QUOTE or raw hints prior to tagger
    headline: str
    body: str
    url: str
    published_at: datetime  # UTC
    author: str | None = None
    language: str = "en"
    raw_payload: dict[str, Any] = field(default_factory=dict)
    quality_flag: QualityFlag = "ok"
    priority: int = 1  # 0=important, 1=rss, 2=social (shed highest number first)


@dataclass(frozen=True, slots=True)
class BertScore:
    """Three-way CryptoBERT softmax output and continuous polarity."""

    label: Literal["Bearish", "Neutral", "Bullish"]
    polarity: float
    p_bearish: float
    p_neutral: float
    p_bullish: float


@dataclass(frozen=True, slots=True)
class SpikeDecision:
    """Outcome of Tier 1 neutral drop and spike-gate evaluation."""

    is_extreme: bool
    is_volume_spike: bool
    needs_llm: bool
    drop_from_publish: bool
    reason: str = "ok"


@dataclass(frozen=True, slots=True)
class ScoredDocument:
    """Document enriched with hash, canonical target symbols, BERT score, and spike decision."""

    document: CanonicalDocument
    content_hash: str
    source_id: str
    bert_score: BertScore
    target_symbols: tuple[str, ...]
    spike_decision: SpikeDecision


@dataclass(frozen=True, slots=True)
class VerificationRecord:
    """Result of Tier 2 LLM verification (or fail-closed skip/error)."""

    status: VerificationStatus
    provider: str
    model_name: str
    output: Any | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: Decimal = Decimal(0)
    raw_response: dict[str, Any] = field(default_factory=dict)
    error_detail: str = ""
