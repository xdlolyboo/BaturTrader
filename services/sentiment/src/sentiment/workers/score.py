"""Tier 1 CryptoBERT micro-batch scoring worker."""

from __future__ import annotations

import asyncio

import httpx
import structlog

from common.leader import LeaderLease
from sentiment.llm.budget import CircuitBreaker
from sentiment.models import CanonicalDocument, ScoredDocument
from sentiment.nlp.cryptobert import CryptoBertScorer
from sentiment.nlp.normalize import is_english_text, normalize_for_bert
from sentiment.nlp.spike_gate import SpikeGate
from sentiment.nlp.symbol_tagger import extract_symbols_from_doc
from sentiment.workers.ingest import PriorityDocQueue

logger = structlog.get_logger(__name__)


async def score_documents(
    items: list[tuple[CanonicalDocument, str]],
    *,
    scorer: CryptoBertScorer,
    spike_gate: SpikeGate,
    expand_quote_family: bool = True,
    bert_breaker: CircuitBreaker | None = None,
) -> list[ScoredDocument]:
    """Filter English docs, tag canonical symbols, run CryptoBERT, and evaluate SpikeGate."""
    if not items:
        return []
    if bert_breaker is not None and bert_breaker.is_open:
        return []

    eligible: list[tuple[CanonicalDocument, str, str, tuple[str, ...]]] = []
    for doc, content_hash in items:
        if not is_english_text(doc.headline, doc.language):
            continue
        target_symbols = extract_symbols_from_doc(
            doc.headline,
            doc.body,
            doc.symbols,
            expand_quote_family=expand_quote_family,
        )
        bert_text = normalize_for_bert(doc.headline, doc.body)
        eligible.append((doc, content_hash, bert_text, target_symbols))

    if not eligible:
        return []

    try:
        scores = await scorer.score_batch([row[2] for row in eligible])
        if bert_breaker is not None:
            bert_breaker.record_success()
    except (httpx.HTTPError, OSError, TimeoutError, RuntimeError, ValueError) as exc:
        if bert_breaker is not None:
            bert_breaker.record_failure()
        logger.warning("cryptobert_batch_failed", error=str(exc), count=len(eligible))
        return []

    out: list[ScoredDocument] = []
    for (doc, content_hash, _bert_text, target_symbols), bert_score in zip(
        eligible, scores, strict=True
    ):
        bases = tuple(dict.fromkeys(sym.split("/", 1)[0] for sym in target_symbols))
        decision = spike_gate.evaluate(
            bert_score,
            bases=bases,
            source=doc.source,
            quality_flag=doc.quality_flag,
        )
        source_id = f"{doc.source}:{doc.source_item_id or content_hash[:16]}"
        out.append(
            ScoredDocument(
                document=doc,
                content_hash=content_hash,
                source_id=source_id,
                bert_score=bert_score,
                target_symbols=target_symbols,
                spike_decision=decision,
            )
        )
    return out


async def run_score_worker(
    *,
    ingest_queue: PriorityDocQueue,
    verify_queue: asyncio.Queue[ScoredDocument],
    scorer: CryptoBertScorer,
    spike_gate: SpikeGate,
    lease: LeaderLease,
    stop_event: asyncio.Event,
    expand_quote_family: bool = True,
    bert_breaker: CircuitBreaker | None = None,
) -> None:
    """Consume ingest micro-batches, score via CryptoBERT, and forward to verify queue."""
    while not stop_event.is_set():
        if not lease.is_leader:
            await asyncio.sleep(0.5)
            continue
        batch = await ingest_queue.get_batch(max_items=8, gather_window_sec=0.05)
        scored_docs = await score_documents(
            batch,
            scorer=scorer,
            spike_gate=spike_gate,
            expand_quote_family=expand_quote_family,
            bert_breaker=bert_breaker,
        )
        for item in scored_docs:
            await verify_queue.put(item)
