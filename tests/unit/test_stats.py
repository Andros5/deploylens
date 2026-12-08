from __future__ import annotations

import pytest

from deploylens.analysis.stats import build_shape_stats, insert_counts, percentile
from deploylens.models import Operation
from deploylens.verify import stats as vstats


def test_nearest_rank_percentile() -> None:
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 50) == 50
    assert percentile(values, 95) == 95
    assert percentile(values, 100) == 100
    assert percentile([7.0], 95) == 7.0
    assert percentile([], 50) == 0.0
    with pytest.raises(ValueError):
        percentile([1.0], 0)


def _op(ms: float, filt: dict[str, object], **kw: object) -> Operation:
    return Operation(
        source="profiler",
        ns="db.c",
        command_name="find",
        command={"find": "c", "filter": filt},
        millis=ms,
        **kw,  # type: ignore[arg-type]
    )


def test_shape_stats_aggregate_by_shape() -> None:
    ops = [
        _op(float(i), {"a": i}, docs_examined=100, n_returned=1, plan_summary="COLLSCAN")
        for i in range(1, 21)
    ]
    ops.append(_op(1.0, {"b": 1}, plan_summary="IXSCAN { b: 1 }"))
    stats = build_shape_stats(ops)
    assert len(stats) == 2
    top = stats[0]
    assert top.count == 20
    assert top.p95_ms == 19
    assert top.total_ms == sum(range(1, 21))
    assert top.dominant_plan == "COLLSCAN"
    assert top.docs_per_returned == 100
    assert len(top.samples) <= 20


def test_insert_counts() -> None:
    ops = [
        Operation(source="profiler", ns="db.e", command_name="insert", command={}, millis=1)
        for _ in range(3)
    ]
    assert insert_counts(ops) == {"db.e": 3}


def test_relative_change() -> None:
    assert vstats.relative_change(10, 5) == -50
    assert vstats.relative_change(0, 0) == 0


def test_bootstrap_clear_improvement() -> None:
    before = [10.0 + (i % 5) * 0.1 for i in range(30)]
    after = [1.0 + (i % 5) * 0.05 for i in range(30)]
    ch = vstats.bootstrap_p95_change(before, after)
    assert ch.ci_high_pct < -80
    assert vstats.improved(ch, 10)
    assert not vstats.regressed(ch, 10)
    assert vstats.harmless(ch, 10)


def test_bootstrap_clear_regression() -> None:
    before = [1.0 + (i % 3) * 0.01 for i in range(30)]
    after = [2.0 + (i % 3) * 0.01 for i in range(30)]
    ch = vstats.bootstrap_p95_change(before, after)
    assert vstats.regressed(ch, 10)
    assert vstats.clearly_not_improved(ch, 10)
    assert not vstats.harmless(ch, 10)


def test_bootstrap_is_deterministic() -> None:
    a = [float(i % 7) + 1 for i in range(25)]
    b = [float(i % 5) + 1 for i in range(25)]
    assert vstats.bootstrap_p95_change(a, b, seed=3) == vstats.bootstrap_p95_change(a, b, seed=3)
