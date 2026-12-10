"""Persistence and fail-closed Redis Streams publish worker."""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

from redis.asyncio import Redis

from common.contracts import SentimentScoreEvent, SuggestedAction
from common.leader import LeaderLease
from sentiment.bus.publisher import (
    SymbolCooldownTracker,
    build_sentiment_event,
    publish_sentiment_event,
)
from sentiment.llm.schema import LlmVerificationOutput
from sentiment.models import ScoredDocument, VerificationRecord
from sentiment.persist.repo import SentimentRepo


async def process_publish_item(
    scored: ScoredDocument,
    verification: VerificationRecord,
    *,
    repo: SentimentRepo,
    redis: Redis | None,
    lease: LeaderLease | None,
    cooldown: SymbolCooldownTracker,
    recent_events: deque[SentimentScoreEvent] | None = None,
) -> list[SentimentScoreEvent]:
    """Persist scored rows and fail-closed publish SentimentScoreEvents onto Redis."""
    if not scored.target_symbols:
        return []

    decision = scored.spike_decision
    bert = scored.bert_score
    doc = scored.document

    valid_tier2 = verification.status in {"ok", "cache_hit"} and isinstance(
        verification.output, LlmVerificationOutput
    )

    if decision.needs_llm and not valid_tier2:
        # Fail closed: persist unverified rows locally; NEVER XADD unverified spikes/extremes
        for sym in scored.target_symbols:
            ev = build_sentiment_event(
                source_id=scored.source_id,
                symbol=sym,
                published_at=doc.published_at,
                headline=doc.headline,
                raw_score=bert.polarity,
                llm_verified=False,
                legitimacy_score=0.0,
                urgency_weight=0.0,
                internal_action="NO_TRADE_OVERLAY",
            )
            if ev is not None:
                await repo.upsert_sentiment_score(ev, doc.published_at)
        return []

    if decision.drop_from_publish:
        for sym in scored.target_symbols:
            ev = build_sentiment_event(
                source_id=scored.source_id,
                symbol=sym,
                published_at=doc.published_at,
                headline=doc.headline,
                raw_score=bert.polarity,
                llm_verified=False,
                legitimacy_score=0.0,
                urgency_weight=0.0,
                internal_action="NO_TRADE_OVERLAY",
            )
            if ev is not None:
                await repo.upsert_sentiment_score(ev, doc.published_at)
        return []

    llm_out: LlmVerificationOutput | None = verification.output if valid_tier2 else None
    internal_action = llm_out.suggested_action if llm_out is not None else "NO_TRADE_OVERLAY"
    if internal_action == "IGNORE":
        return []

    published: list[SentimentScoreEvent] = []
    for sym in scored.target_symbols:
        ev = build_sentiment_event(
            source_id=scored.source_id,
            symbol=sym,
            published_at=doc.published_at,
            headline=doc.headline,
            raw_score=bert.polarity,
            llm_verified=valid_tier2,
            legitimacy_score=llm_out.legitimacy_score if llm_out is not None else 0.0,
            urgency_weight=llm_out.urgency_weight if llm_out is not None else 0.0,
            internal_action=internal_action,
        )
        if ev is None:
            continue

        adjusted_action = cooldown.apply(ev.symbol, ev.suggested_action)
        if adjusted_action != ev.suggested_action:
            ev = ev.model_copy(update={"suggested_action": SuggestedAction(adjusted_action)})

        await repo.upsert_sentiment_score(ev, doc.published_at)
        if redis is not None and lease is not None and lease.is_leader:
            msg_id = await publish_sentiment_event(
                redis,
                lease,
                ev,
                is_extreme=decision.is_extreme,
                needs_llm=decision.needs_llm,
            )
            if msg_id is not None:
                published.append(ev)
                if recent_events is not None:
                    recent_events.appendleft(ev)
        else:
            if recent_events is not None:
                recent_events.appendleft(ev)
    return published


async def run_publish_worker(
    *,
    publish_queue: asyncio.Queue[tuple[ScoredDocument, VerificationRecord]],
    repo: SentimentRepo,
    redis: Redis,
    lease: LeaderLease,
    cooldown: SymbolCooldownTracker,
    stop_event: asyncio.Event,
    app_state: Any | None = None,
) -> None:
    """Consume verified documents, persist to Postgres, and XADD onto sentiment.scores."""
    recent = getattr(app_state, "recent_events", None)
    while not stop_event.is_set():
        if not lease.is_leader:
            await asyncio.sleep(0.5)
            continue
        scored, verification = await publish_queue.get()
        await process_publish_item(
            scored,
            verification,
            repo=repo,
            redis=redis,
            lease=lease,
            cooldown=cooldown,
            recent_events=recent,
        )
