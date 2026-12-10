"""Offline tests for fail-closed publishing, budget/run caps, and OpenRouter fallback."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import fakeredis.aioredis
import httpx
import pytest

from sentiment.bus.publisher import (
    STREAM_NAME,
    SymbolCooldownTracker,
    build_sentiment_event,
    publish_sentiment_event,
)
from sentiment.llm.budget import CircuitBreaker, LlmBudgetGuard
from sentiment.llm.cache import HeadlineCache
from sentiment.llm.client import LlmClient
from sentiment.llm.verify import Tier2Verifier
from sentiment.models import (
    BertScore,
    CanonicalDocument,
    ScoredDocument,
    SpikeDecision,
    VerificationRecord,
)
from sentiment.persist.repo import SentimentRepo
from sentiment.settings import SentimentSettings
from sentiment.workers.publish import process_publish_item


class _StubLease:
    def __init__(self, is_leader: bool) -> None:
        self.is_leader = is_leader


def _make_scored(*, polarity: float = 0.85, needs_llm: bool = True) -> ScoredDocument:
    doc = CanonicalDocument(
        source="rss",
        source_item_id="coindesk:123",
        symbols=("ETH/USD",),
        headline="SEC approves spot ETH ETFs",
        body="Formal approval.",
        url="https://www.coindesk.com/test",
        published_at=datetime.now(UTC),
    )
    return ScoredDocument(
        document=doc,
        content_hash="abc123",
        source_id="rss:coindesk:123",
        bert_score=BertScore(
            label="Bullish" if polarity > 0 else "Bearish",
            polarity=polarity,
            p_bearish=0.05 if polarity > 0 else 0.90,
            p_neutral=0.05,
            p_bullish=0.90 if polarity > 0 else 0.05,
        ),
        target_symbols=("ETH/USD", "ETH/USDT"),
        spike_decision=SpikeDecision(
            is_extreme=abs(polarity) >= 0.70,
            is_volume_spike=False,
            needs_llm=needs_llm,
            drop_from_publish=False,
            reason="polarity_extreme" if needs_llm else "moderate",
        ),
    )


@pytest.mark.asyncio
async def test_extreme_without_valid_tier2_never_publishes_to_redis() -> None:
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    lease = _StubLease(is_leader=True)
    repo = SentimentRepo(pool=None)
    scored = _make_scored(polarity=0.88, needs_llm=True)
    failed_ver = VerificationRecord(status="error", provider="openrouter", model_name="")

    published = await process_publish_item(
        scored,
        failed_ver,
        repo=repo,
        redis=redis,
        lease=lease,  # type: ignore[arg-type]
        cooldown=SymbolCooldownTracker(),
    )
    assert published == []
    assert await redis.xlen(STREAM_NAME) == 0
    assert repo.spill_count == 2  # persisted locally to repo (spilled since pool=None)
    await redis.aclose()


@pytest.mark.asyncio
async def test_non_leader_never_publishes_to_redis() -> None:
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    lease = _StubLease(is_leader=False)
    ev = build_sentiment_event(
        source_id="rss:coindesk:1",
        symbol="BTC/USD",
        published_at=datetime.now(UTC),
        headline="BTC rises",
        raw_score=0.45,
        llm_verified=False,
        legitimacy_score=0.0,
        urgency_weight=0.0,
        internal_action="NO_TRADE_OVERLAY",
    )
    assert ev is not None
    msg_id = await publish_sentiment_event(redis, lease, ev)  # type: ignore[arg-type]
    assert msg_id is None
    assert await redis.xlen(STREAM_NAME) == 0
    await redis.aclose()


@pytest.mark.asyncio
async def test_openrouter_fallback_chain_and_max_requests_per_run() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        model = body["model"]
        calls.append(model)
        if model == "openrouter/free":
            return httpx.Response(503, json={"error": "upstream unavailable"})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "is_confirmed_development": True,
                                    "is_unverified_fud_or_rumor": False,
                                    "source_credibility": "HIGH",
                                    "expected_duration": "STRUCTURAL",
                                    "legitimacy_score": 0.92,
                                    "urgency_weight": 0.85,
                                    "suggested_action": "BULLISH_IMPULSE",
                                    "rationale_short": "Confirmed SEC approval.",
                                    "entities": ["SEC", "ETH/USD"],
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    transport = httpx.MockTransport(handler)
    async_client = httpx.AsyncClient(transport=transport)
    settings = SentimentSettings(
        OPENROUTER_API_KEY="or-test-key",
        OPENROUTER_MODELS="openrouter/free,google/gemma-4-31b-it:free",
        MAX_LLM_REQUESTS_PER_RUN=2,
        SENTIMENT_LLM_DAILY_BUDGET_USD=Decimal("5.00"),
    )
    llm_client = LlmClient(settings, client=async_client)
    budget = LlmBudgetGuard(max_requests_per_run=2)
    verifier = Tier2Verifier(
        client=llm_client,
        budget=budget,
        breaker=CircuitBreaker(),
        cache=HeadlineCache(),
    )

    scored = _make_scored(polarity=0.88, needs_llm=True)
    res1 = await verifier.verify(scored)
    assert res1.status == "ok"
    assert res1.model_name == "google/gemma-4-31b-it:free"
    assert calls == ["openrouter/free", "google/gemma-4-31b-it:free"]
    assert budget.requests_this_run == 2

    # Second distinct headline hits MAX_LLM_REQUESTS_PER_RUN=2 and fails closed with status='budget'
    doc2 = CanonicalDocument(
        source="rss",
        source_item_id="coindesk:999",
        symbols=("BTC/USD",),
        headline="Another extreme headline",
        body="",
        url="https://www.coindesk.com/2",
        published_at=datetime.now(UTC),
    )
    scored2 = ScoredDocument(
        document=doc2,
        content_hash="def456",
        source_id="rss:coindesk:999",
        bert_score=scored.bert_score,
        target_symbols=("BTC/USD",),
        spike_decision=scored.spike_decision,
    )
    res2: Any = await verifier.verify(scored2)
    assert res2.status == "budget"
    await async_client.aclose()
