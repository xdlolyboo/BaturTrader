"""Pytest configuration for offline `services/ingest` tests."""

from __future__ import annotations

import sys
from pathlib import Path

_INGEST_SRC = str(Path(__file__).resolve().parents[2] / "services" / "ingest" / "src")
if _INGEST_SRC not in sys.path:
    sys.path.insert(0, _INGEST_SRC)
