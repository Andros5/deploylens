from __future__ import annotations

from pathlib import Path

import pytest

from deploylens.analysis.engine import analyze
from deploylens.models import ScanResult, Snapshot

FIXTURES = Path(__file__).parent / "fixtures"


def load_snapshot(sid: str) -> Snapshot:
    return Snapshot.model_validate_json((FIXTURES / "snapshots" / f"{sid}.json").read_text())


@pytest.fixture(scope="session")
def scans() -> dict[str, ScanResult]:
    out = {}
    for path in sorted((FIXTURES / "snapshots").glob("S*.json")):
        out[path.stem] = analyze(Snapshot.model_validate_json(path.read_text()))
    return out
