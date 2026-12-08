"""Per-shape statistics."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Sequence

from deploylens.analysis.shapes import shape_of_operation
from deploylens.models import Operation, QueryShape, ShapeStats

MAX_SAMPLES = 20


def percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile: the smallest value with at least q% of values at or below it.

    Nearest-rank always returns an observed value, which makes it easy to explain
    ("95% of executions took at most this long") and stable for small samples.
    """
    if not values:
        return 0.0
    if not 0 < q <= 100:
        raise ValueError("q must be in (0, 100]")
    ordered = sorted(values)
    rank = math.ceil(q / 100 * len(ordered))
    return float(ordered[max(rank, 1) - 1])


def build_shape_stats(ops: Sequence[Operation]) -> list[ShapeStats]:
    """Group operations by shape and summarize each group, most expensive first."""
    groups: dict[str, list[Operation]] = defaultdict(list)
    shapes: dict[str, QueryShape] = {}
    for op in ops:
        if op.command_name in ("insert", "other"):
            continue
        shape = shape_of_operation(op)
        if shape.shape_id in shapes:
            known = shapes[shape.shape_id]
            for h in shape.server_hashes:
                if h not in known.server_hashes:
                    known.server_hashes.append(h)
        else:
            shapes[shape.shape_id] = shape
        groups[shape.shape_id].append(op)

    result: list[ShapeStats] = []
    for shape_id, members in groups.items():
        millis = [m.millis for m in members]
        plans: Counter[str] = Counter(m.plan_summary or "UNKNOWN" for m in members)
        samples = [m.command for m in members[:MAX_SAMPLES]]
        result.append(
            ShapeStats(
                shape=shapes[shape_id],
                count=len(members),
                p50_ms=percentile(millis, 50),
                p95_ms=percentile(millis, 95),
                max_ms=max(millis),
                total_ms=sum(millis),
                keys_examined=sum(m.keys_examined for m in members),
                docs_examined=sum(m.docs_examined for m in members),
                n_returned=sum(m.n_returned for m in members),
                plans=dict(plans),
                sort_stage_count=sum(1 for m in members if m.has_sort_stage),
                used_disk_count=sum(1 for m in members if m.used_disk),
                samples=samples,
            )
        )
    result.sort(key=lambda s: (-s.total_ms, s.shape.shape_id))
    return result


def insert_counts(ops: Sequence[Operation]) -> dict[str, int]:
    counts: Counter[str] = Counter(op.ns for op in ops if op.command_name == "insert")
    return dict(counts)
