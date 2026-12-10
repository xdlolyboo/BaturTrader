"""NLP normalization, symbol canonicalization, CryptoBERT scoring, and spike gating."""

from sentiment.nlp.cryptobert import (
    LABELS,
    CryptoBertScorer,
    HfEndpointScorer,
    OnnxInt8Scorer,
    create_scorer,
    polarity_from_probs,
    run_startup_self_test,
    score_from_probs,
)
from sentiment.nlp.normalize import (
    clamp_timestamp_ms,
    collapse_ws,
    compute_content_hash,
    headline_cache_hash,
    is_english_text,
    is_stale_news,
    normalize_for_bert,
    normalize_headline_for_cache,
    strip_html,
)
from sentiment.nlp.spike_gate import RollingVolumeTracker, SpikeGate
from sentiment.nlp.symbol_tagger import (
    V1_PRIMARY_PAIR,
    V1_QUOTE_FAMILIES,
    canonicalize_token,
    expand_publish_symbols,
    extract_symbols_from_doc,
    load_symbol_map,
)

__all__ = [
    "LABELS",
    "V1_PRIMARY_PAIR",
    "V1_QUOTE_FAMILIES",
    "CryptoBertScorer",
    "HfEndpointScorer",
    "OnnxInt8Scorer",
    "RollingVolumeTracker",
    "SpikeGate",
    "canonicalize_token",
    "clamp_timestamp_ms",
    "collapse_ws",
    "compute_content_hash",
    "create_scorer",
    "expand_publish_symbols",
    "extract_symbols_from_doc",
    "headline_cache_hash",
    "is_english_text",
    "is_stale_news",
    "load_symbol_map",
    "normalize_for_bert",
    "normalize_headline_for_cache",
    "polarity_from_probs",
    "run_startup_self_test",
    "score_from_probs",
    "strip_html",
]
