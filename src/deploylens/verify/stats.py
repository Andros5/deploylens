"""Statistics for before/after comparisons (pure functions).

Latencies on a laptop are noisy. A single "before 12 ms, after 4 ms" can be
luck, so every comparison carries a 95% bootstrap confidence interval on the
relative change of the P95 latency, and the verdict is only "verified" when the
whole interval shows an improvement of at least `min_effect_pct`.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass

from deploylens.analysis.stats import percentile


@dataclass(frozen=True)
class Change:
    point_pct: float
    ci_low_pct: float
    ci_high_pct: float


def relative_change(before: float, after: float) -> float:
    if before <= 0:
        return 0.0
    return (after - before) / before * 100.0


def bootstrap_p95_change(
    before: Sequence[float],
    after: Sequence[float],
    iterations: int = 2_000,
    seed: int = 7,
    q: float = 95,
) -> Change:
    """Relative change of the q-th percentile with a percentile-bootstrap 95% interval."""
    if not before or not after:
        raise ValueError("both samples need at least one value")
    point = relative_change(percentile(before, q), percentile(after, q))
    rng = random.Random(seed)
    nb, na = len(before), len(after)
    draws: list[float] = []
    for _ in range(iterations):
        b = [before[rng.randrange(nb)] for _ in range(nb)]
        a = [after[rng.randrange(na)] for _ in range(na)]
        draws.append(relative_change(percentile(b, q), percentile(a, q)))
    draws.sort()
    low = draws[int(0.025 * (iterations - 1))]
    high = draws[int(0.975 * (iterations - 1))]
    return Change(round(point, 2), round(low, 2), round(high, 2))


def improved(change: Change, min_effect_pct: float) -> bool:
    """Faster by at least `min_effect_pct`, and the whole interval is below zero."""
    return change.point_pct <= -min_effect_pct and change.ci_high_pct < 0


def clearly_not_improved(change: Change, min_effect_pct: float) -> bool:
    """Even the optimistic end of the interval misses the minimum effect."""
    return change.ci_low_pct > -min_effect_pct


def regressed(change: Change, max_regression_pct: float) -> bool:
    """Slower by more than `max_regression_pct`, and the whole interval is above zero."""
    return change.point_pct >= max_regression_pct and change.ci_low_pct > 0


def harmless(change: Change, max_regression_pct: float) -> bool:
    """Even the pessimistic end of the interval stays under the tolerated slowdown."""
    return change.ci_high_pct < max_regression_pct
