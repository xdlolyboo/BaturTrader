"""Tier 2 LLM verification worker."""

from __future__ import annotations

import asyncio

from common.leader import LeaderLease

from sentiment.llm.verify import Tier2Verifier
from sentiment.models import ScoredDocument, VerificationRecord


async def verify_scored_document(
    scored: ScoredDocument,
    *,
    verifier: Tier2Verifier,
) -> tuple[ScoredDocument, VerificationRecord]:
    """Run Tier 2 LLM verification if SpikeGate flagged `needs_llm`."""
    if not scored.target_symbols or not scored.spike_decision.needs_llm:
        return (
            scored,
            VerificationRecord(
                status="skipped",
                provider="",
                model_name="",
                output=None,
            ),
        )
    record = await verifier.verify(scored)
    return (scored, record)


async def run_verify_worker(
    *,
    verify_queue: asyncio.Queue[ScoredDocument],
    publish_queue: asyncio.Queue[tuple[ScoredDocument, VerificationRecord]],
    verifier: Tier2Verifier,
    lease: LeaderLease,
    stop_event: asyncio.Event,
) -> None:
    """Consume scored documents, invoke Tier 2 verifier on spikes, and forward to publish."""
    while not stop_event.is_set():
        if not lease.is_leader:
            await asyncio.sleep(0.5)
            continue
        scored = await verify_queue.get()
        result = await verify_scored_document(scored, verifier=verifier)
        await publish_queue.put(result)
