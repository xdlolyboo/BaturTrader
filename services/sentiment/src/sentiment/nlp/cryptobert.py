"""CryptoBERT Tier 1 scoring backends (ONNX Runtime INT8 primary + HF Endpoint fallback)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx
import numpy as np

from sentiment.adapters.base import create_sentiment_http_client
from sentiment.models import BertScore
from sentiment.settings import DEFAULT_CONFIG_DIR, SentimentSettings, get_secret_value

SentimentLabel = Literal["Bearish", "Neutral", "Bullish"]
LABELS: tuple[SentimentLabel, SentimentLabel, SentimentLabel] = (
    "Bearish",
    "Neutral",
    "Bullish",
)


class CryptoBertScorer(Protocol):
    """Protocol implemented by ONNX INT8 and external HF endpoint scorers."""

    async def score_batch(self, texts: list[str]) -> list[BertScore]: ...


def polarity_from_probs(probs: dict[str, float]) -> float:
    """Compute continuous polarity in [-1.0, +1.0] as p_bullish - p_bearish."""
    p_bull = float(probs.get("Bullish", 0.0))
    p_bear = float(probs.get("Bearish", 0.0))
    return float(max(-1.0, min(1.0, p_bull - p_bear)))


def score_from_probs(probs: dict[str, float]) -> BertScore:
    """Build a BertScore from a Bearish/Neutral/Bullish probability dictionary."""
    p_bear = float(probs.get("Bearish", 0.0))
    p_neut = float(probs.get("Neutral", 0.0))
    p_bull = float(probs.get("Bullish", 0.0))
    best_label = max(LABELS, key=lambda k: probs.get(k, 0.0))
    return BertScore(
        label=best_label,
        polarity=polarity_from_probs(probs),
        p_bearish=p_bear,
        p_neutral=p_neut,
        p_bullish=p_bull,
    )


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exps = np.exp(shifted)
    return exps / np.sum(exps, axis=-1, keepdims=True)


class OnnxInt8Scorer:
    """Lightweight CPU scorer using onnxruntime + tokenizers (< 450 MiB RSS, zero torch)."""

    def __init__(
        self,
        model_dir: str | Path,
        model_filename: str = "model_int8.onnx",
        intra_threads: int = 2,
        max_length: int = 64,
        *,
        lazy_load: bool = False,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.model_filename = model_filename
        self.intra_threads = intra_threads
        self.max_length = max_length
        self._session: Any = None
        self._tokenizer: Any = None
        self._input_names: set[str] = set()
        if not lazy_load:
            self.load()

    def load(self) -> None:
        """Load ONNX session and fast tokenizer into CPU memory."""
        if self._session is not None and self._tokenizer is not None:
            return
        import onnxruntime as ort
        from tokenizers import Tokenizer

        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = self.intra_threads
        sess_opts.inter_op_num_threads = 1
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess_opts.enable_cpu_mem_arena = False

        self._session = ort.InferenceSession(
            str(self.model_dir / self.model_filename),
            sess_options=sess_opts,
            providers=["CPUExecutionProvider"],
        )
        self._tokenizer = Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
        self._tokenizer.enable_truncation(max_length=self.max_length)
        self._tokenizer.enable_padding(length=self.max_length)
        self._input_names = {inp.name for inp in self._session.get_inputs()}

    def score_sync(self, texts: list[str]) -> list[BertScore]:
        """Score a batch of normalized texts synchronously on CPU."""
        if not texts:
            return []
        self.load()
        encodings = self._tokenizer.encode_batch(texts)
        input_ids = np.asarray([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.asarray([e.attention_mask for e in encodings], dtype=np.int64)

        feed: dict[str, np.ndarray] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in self._input_names:
            feed["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)

        (logits,) = self._session.run(None, feed)
        probs_batch = _softmax(np.asarray(logits, dtype=np.float64))

        results: list[BertScore] = []
        for probs in probs_batch:
            p_bear, p_neut, p_bull = float(probs[0]), float(probs[1]), float(probs[2])
            results.append(
                score_from_probs(
                    {
                        "Bearish": p_bear,
                        "Neutral": p_neut,
                        "Bullish": p_bull,
                    }
                )
            )
        return results

    async def score_batch(self, texts: list[str]) -> list[BertScore]:
        """Run ONNX inference off the asyncio event loop."""
        return await asyncio.to_thread(self.score_sync, texts)


class HfEndpointScorer:
    """Zero-local-model scorer using an external Hugging Face Inference Endpoint."""

    def __init__(
        self,
        endpoint_url: str,
        api_token: str = "",
        timeout_sec: float = 5.0,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._url = endpoint_url.strip()
        if not self._url:
            raise ValueError("SENTIMENT_HF_ENDPOINT_URL must be set for hf_endpoint backend")
        headers: dict[str, str] = {}
        if api_token.strip():
            headers["Authorization"] = f"Bearer {api_token.strip()}"
        self._owns_client = client is None
        self._client = client or create_sentiment_http_client(
            timeout=timeout_sec,
            headers=headers,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def score_batch(self, texts: list[str]) -> list[BertScore]:
        if not texts:
            return []
        resp = await self._client.post(
            self._url,
            json={
                "inputs": texts,
                "parameters": {"top_k": None, "truncation": True, "max_length": 64},
            },
        )
        resp.raise_for_status()
        payload = resp.json()
        out: list[BertScore] = []
        for item_scores in payload:
            by_label = {str(entry["label"]): float(entry["score"]) for entry in item_scores}
            out.append(score_from_probs(by_label))
        return out


async def run_startup_self_test(
    scorer: CryptoBertScorer,
    fixtures_path: Path | None = None,
) -> None:
    """Verify CryptoBERT scorer classifies the 3 embedded fixture headlines as expected."""
    target = fixtures_path or (DEFAULT_CONFIG_DIR / "fixtures_cryptobert.json")
    data = json.loads(target.read_text(encoding="utf-8"))
    fixtures = data.get("fixtures", [])
    if not fixtures:
        return
    texts = [str(f["text"]) for f in fixtures]
    scores = await scorer.score_batch(texts)
    for fixture, score in zip(fixtures, scores, strict=True):
        expected_label = str(fixture["expected_label"])
        if score.label != expected_label:
            raise RuntimeError(
                f"CryptoBERT startup self-test failed for {fixture['id']}: "
                f"expected {expected_label}, got {score.label} (polarity={score.polarity:.3f})"
            )


def create_scorer(settings: SentimentSettings, *, lazy_load: bool = True) -> CryptoBertScorer:
    """Construct the configured Tier 1 CryptoBERT scorer."""
    if settings.sentiment_bert_backend == "hf_endpoint":
        return HfEndpointScorer(
            endpoint_url=settings.sentiment_hf_endpoint_url,
            api_token=get_secret_value(settings.hf_api_token),
        )
    if settings.sentiment_bert_backend == "onnx_int8":
        return OnnxInt8Scorer(
            model_dir=settings.sentiment_bert_model_path,
            intra_threads=settings.sentiment_ort_intra_threads,
            lazy_load=lazy_load,
        )
    raise ValueError(
        f"Unsupported runtime SENTIMENT_BERT_BACKEND={settings.sentiment_bert_backend!r}; "
        "use 'onnx_int8' or 'hf_endpoint'"
    )
