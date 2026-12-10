"""Neutral/noise drop and rolling-window cluster spike gate."""

from __future__ import annotations

import time
from collections import defaultdict, deque

from sentiment.models import BertScore, SpikeDecision


class RollingVolumeTracker:
    """In-memory sliding window counting same-direction events per canonical BASE."""

    def __init__(self, window_sec: int = 300) -> None:
        self.window_sec = window_sec
        self._buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_sec
        while bucket and bucket[0] < cutoff:
            bucket.popleft()

    def record_and_count(
        self,
        base: str,
        direction: str,
        *,
        now: float | None = None,
    ) -> int:
        """Record a directional observation for `base` and return current window count."""
        ts = time.monotonic() if now is None else now
        key = (base.upper(), direction)
        bucket = self._buckets[key]
        self._prune(bucket, ts)
        bucket.append(ts)
        return len(bucket)

    def count(self, base: str, direction: str, *, now: float | None = None) -> int:
        """Return current count inside window without adding a new observation."""
        ts = time.monotonic() if now is None else now
        key = (base.upper(), direction)
        bucket = self._buckets.get(key)
        if bucket is None:
            return 0
        self._prune(bucket, ts)
        return len(bucket)


class SpikeGate:
    """Evaluates whether a scored document is dropped, non-extreme publishable, or needs Tier 2."""

    def __init__(
        self,
        *,
        min_abs_polarity: float = 0.25,
        llm_polarity_threshold: float = 0.70,
        volume_window_sec: int = 300,
        volume_spike_n: int = 5,
        always_verify_sources: frozenset[str] = frozenset(),
        tracker: RollingVolumeTracker | None = None,
    ) -> None:
        self.min_abs_polarity = min_abs_polarity
        self.llm_polarity_threshold = llm_polarity_threshold
        self.volume_spike_n = volume_spike_n
        self.always_verify_sources = frozenset(s.lower() for s in always_verify_sources)
        self.tracker = tracker or RollingVolumeTracker(window_sec=volume_window_sec)

    def evaluate(
        self,
        score: BertScore,
        *,
        bases: tuple[str, ...],
        source: str,
        quality_flag: str = "ok",
        now: float | None = None,
    ) -> SpikeDecision:
        """Classify a Tier 1 score into drop / moderate publish / Tier 2 spike verification."""
        if quality_flag == "low":
            return SpikeDecision(
                is_extreme=False,
                is_volume_spike=False,
                needs_llm=False,
                drop_from_publish=True,
                reason="low_quality_pre_drop",
            )

        abs_pol = abs(score.polarity)
        is_extreme = abs_pol >= self.llm_polarity_threshold

        direction = "bullish" if score.polarity > 0 else ("bearish" if score.polarity < 0 else "flat")
        max_cluster_count = 0
        if direction != "flat" and abs_pol >= self.min_abs_polarity:
            for base in bases:
                cnt = self.tracker.record_and_count(base, direction, now=now)
                max_cluster_count = max(max_cluster_count, cnt)

        is_volume_spike = max_cluster_count >= self.volume_spike_n
        always_verify = source.strip().lower() in self.always_verify_sources
        needs_llm = is_extreme or is_volume_spike or always_verify

        # §4.3 Neutral / noise drop: drop when (Neutral argmax OR |pol| < min_abs) AND no spike
        is_neutral_or_weak = score.label == "Neutral" or abs_pol < self.min_abs_polarity
        drop_from_publish = is_neutral_or_weak and not is_volume_spike and not is_extreme

        if is_extreme:
            reason = "polarity_extreme"
        elif is_volume_spike:
            reason = "volume_cluster_spike"
        elif always_verify:
            reason = "always_verify_source"
        elif drop_from_publish:
            reason = "neutral_or_low_signal"
        else:
            reason = "moderate_directional"

        return SpikeDecision(
            is_extreme=is_extreme,
            is_volume_spike=is_volume_spike,
            needs_llm=needs_llm,
            drop_from_publish=drop_from_publish,
            reason=reason,
        )
