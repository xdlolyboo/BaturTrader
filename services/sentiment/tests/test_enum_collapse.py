"""Offline tests for internal SuggestedAction -> common.contracts.SuggestedAction collapse."""

from __future__ import annotations

from datetime import UTC, datetime

from common.contracts import SuggestedAction
from sentiment.bus.publisher import build_sentiment_event
from sentiment.llm.schema import collapse_suggested_action


def test_enum_collapse_mapping() -> None:
    assert (
        collapse_suggested_action("BULLISH_IMPULSE")
        == SuggestedAction.SUGGESTED_ACTION_BULLISH_IMPULSE
    )
    assert (
        collapse_suggested_action("BEARISH_IMPULSE")
        == SuggestedAction.SUGGESTED_ACTION_BEARISH_IMPULSE
    )
    assert collapse_suggested_action("ATTENUATE_LONG") == SuggestedAction.SUGGESTED_ACTION_ATTENUATE
    assert collapse_suggested_action("ATTENUATE_SHORT") == SuggestedAction.SUGGESTED_ACTION_ATTENUATE
    assert collapse_suggested_action("NO_TRADE_OVERLAY") == SuggestedAction.SUGGESTED_ACTION_NONE
    assert collapse_suggested_action("IGNORE") is None


def test_ignore_never_builds_publish_event() -> None:
    ev = build_sentiment_event(
        source_id="reddit:1",
        symbol="ETH/USD",
        published_at=datetime.now(UTC),
        headline="meme rumor",
        raw_score=-0.85,
        llm_verified=True,
        legitimacy_score=0.10,
        urgency_weight=0.05,
        internal_action="IGNORE",
    )
    assert ev is None
