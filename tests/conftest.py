"""Shared fixtures: one in-memory build for the fixed demo date, from cached public data."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import build  # noqa: E402

AS_OF = date(2026, 12, 7)


@pytest.fixture(scope="session")
def pipeline() -> build.Pipeline:
    return build.run_pipeline(AS_OF)


@pytest.fixture(scope="session")
def tables(pipeline) -> dict:
    return pipeline.tables
