"""Shape ids are a function of the query, not of the server version or the source."""

from __future__ import annotations

from pathlib import Path

from bson import json_util

from deploylens.analysis.shapes import shape_of_operation
from deploylens.collector.ops import from_profiler, parse_log_lines

FIX = Path(__file__).parent.parent / "fixtures"


def _profiler_shapes(version: str) -> set[str]:
    docs = json_util.loads((FIX / version / "profile.json").read_text())
    ops = [o for o in (from_profiler(d) for d in docs) if o and o.command_name != "insert"]
    assert ops
    return {shape_of_operation(o).shape_id for o in ops}


def _log_shapes(version: str) -> set[str]:
    lines = (FIX / version / "slow_queries.jsonl").read_text().splitlines()
    ops = [o for o in parse_log_lines(lines) if o.command_name != "insert"]
    assert ops
    return {shape_of_operation(o).shape_id for o in ops}


def test_profiler_shapes_identical_across_versions() -> None:
    assert _profiler_shapes("8.0") == _profiler_shapes("9.0")


def test_log_shapes_identical_across_versions() -> None:
    assert _log_shapes("8.0") == _log_shapes("9.0")


def test_profiler_shapes_are_seen_in_logs() -> None:
    for version in ("8.0", "9.0"):
        assert _profiler_shapes(version) <= _log_shapes(version)


def test_9_0_profiler_reports_micros() -> None:
    docs = json_util.loads((FIX / "9.0" / "profile.json").read_text())
    ops = [from_profiler(d) for d in docs]
    assert all(o is not None for o in ops)
    with_micros = [d for d in docs if "micros" in d]
    for d in with_micros:
        op = from_profiler(d)
        assert op is not None
        assert abs(op.millis - d["micros"] / 1000) < 1e-9
