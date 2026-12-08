"""Score findings against a scenario's ground truth."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from deploylens.lab.scenarios import Scenario

Label = tuple[str, str]  # (rule_id, collection)


@dataclass
class ScenarioScore:
    sid: str
    seed: int
    tp: list[Label] = field(default_factory=list)
    fp: list[Label] = field(default_factory=list)
    fn: list[Label] = field(default_factory=list)
    keys_correct: int = 0
    keys_expected: int = 0


def score(scenario: Scenario, seed: int, predicted: Iterable[Label]) -> ScenarioScore:
    """True positives are expected labels found; findings listed as acceptable side
    effects are neither true nor false positives."""
    pred = set(predicted)
    expected = {(e.rule_id, e.collection) for e in scenario.expected}
    acceptable = set(scenario.acceptable)
    result = ScenarioScore(scenario.sid, seed)
    result.tp = sorted(expected & pred)
    result.fn = sorted(expected - pred)
    result.fp = sorted(pred - expected - acceptable)
    return result


def score_keys(
    scenario: Scenario, recommended: Iterable[tuple[str, tuple[tuple[str, int], ...]]]
) -> tuple[int, int]:
    """(correct, expected) for expected index keys, given (collection, keys) pairs."""
    recs = set(recommended)
    wanted = [(e.index_collection, e.keys) for e in scenario.expected if e.keys]
    return sum(1 for w in wanted if w in recs), len(wanted)


@dataclass
class RuleMetrics:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None


def per_rule(scores: Sequence[ScenarioScore]) -> dict[str, RuleMetrics]:
    metrics: dict[str, RuleMetrics] = defaultdict(RuleMetrics)
    for s in scores:
        for rule, _ in s.tp:
            metrics[rule].tp += 1
        for rule, _ in s.fp:
            metrics[rule].fp += 1
        for rule, _ in s.fn:
            metrics[rule].fn += 1
    return dict(sorted(metrics.items()))


def totals(scores: Sequence[ScenarioScore]) -> RuleMetrics:
    return RuleMetrics(
        tp=sum(len(s.tp) for s in scores),
        fp=sum(len(s.fp) for s in scores),
        fn=sum(len(s.fn) for s in scores),
    )
