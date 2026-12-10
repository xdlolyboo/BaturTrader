"""Offline build-stage export & dynamic INT8 quantization CLI for CryptoBERT.

Uses optional `export` extras (`torch`, `transformers`, `optimum[onnxruntime]`).
Never imported by the production FastAPI runtime.
"""

from __future__ import annotations

import argparse
from pathlib import Path


def export_and_quantize(model_id: str, output_dir: Path) -> None:
    """Export Hugging Face CryptoBERT to ONNX and quantize weights to dynamic INT8."""
    from optimum.onnxruntime import ORTModelForSequenceClassification, ORTQuantizer
    from optimum.onnxruntime.configuration import AutoQuantizationConfig
    from transformers import AutoTokenizer

    output_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = output_dir / "fp32"
    model = ORTModelForSequenceClassification.from_pretrained(model_id, export=True)
    tokenizer = AutoTokenizer.from_pretrained(model_id, use_fast=True)
    model.save_pretrained(raw_dir)
    tokenizer.save_pretrained(output_dir)

    quantizer = ORTQuantizer.from_pretrained(raw_dir, file_name="model.onnx")
    qconfig = AutoQuantizationConfig.avx2(is_static=False, per_channel=False)
    quantizer.quantize(
        save_dir=output_dir,
        quantization_config=qconfig,
        file_suffix="int8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export CryptoBERT to INT8 ONNX")
    parser.add_argument("--model-id", default="ElKulako/cryptobert")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    export_and_quantize(args.model_id, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
