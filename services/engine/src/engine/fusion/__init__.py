"""Sentiment-signal fusion pipeline and modifiers."""

from engine.fusion.attenuator import ConfidenceAttenuator
from engine.fusion.directional_filter import DirectionalFilter
from engine.fusion.noop import NoOpModifier
from engine.fusion.pipeline import FusionPipeline, build_fusion_pipeline
from engine.fusion.protocols import SentimentModifier
from engine.fusion.size_dampener import SizeDampener

__all__ = [
    "ConfidenceAttenuator",
    "DirectionalFilter",
    "FusionPipeline",
    "NoOpModifier",
    "SentimentModifier",
    "SizeDampener",
    "build_fusion_pipeline",
]
