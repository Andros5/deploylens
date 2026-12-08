"""Shared types for rules.

A rule is a pure function from a `RuleContext` to a list of `Draft` findings.
The engine turns drafts into `Finding` and `Recommendation` models with stable
ids, severities and impact scores.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from deploylens.analysis.esr import Predicates, extract_predicates
from deploylens.analysis.shapes import extract_parts
from deploylens.models import (
    CollectionInfo,
    RecommendationKind,
    Severity,
    ShapeStats,
    Snapshot,
)


@dataclass(frozen=True)
class Thresholds:
    """Every number a rule compares against, in one place (documented in docs/rules.md)."""

    min_docs_examined: int = 1_000  # average per execution before a scan is worth flagging
    min_waste_ratio: float = 10.0  # docs (or keys) examined per document returned
    min_plan_share: float = 0.5  # share of executions that used the flagged plan
    min_sort_share: float = 0.5  # share of executions with a blocking SORT stage
    min_sort_docs: int = 100
    array_p95_warn: int = 500
    array_max_warn: int = 1_000
    array_max_high: int = 10_000
    doc_avg_warn_bytes: int = 256 * 1024
    doc_p95_warn_bytes: int = 1024 * 1024
    doc_max_high_bytes: int = 8 * 1024 * 1024
    insert_share_hotspot: float = 0.3
    min_inserts_hotspot: int = 50


@dataclass
class DraftRecommendation:
    kind: RecommendationKind
    ns: str
    title: str
    rationale: str
    keys: list[tuple[str, int]] | None = None
    index_name: str | None = None
    alternatives: list[list[tuple[str, int]]] = field(default_factory=list)
    shape_ids: list[str] = field(default_factory=list)
    verifiable: bool = False

    def identity(self) -> str:
        key = f"{self.kind}|{self.ns}|{self.keys}|{self.index_name}"
        return "R-" + hashlib.sha256(key.encode()).hexdigest()[:8]


@dataclass
class Draft:
    rule_id: str
    title: str
    ns: str
    summary: str
    evidence: dict[str, float | int | str]
    impact: float
    severity: Severity
    shape_id: str | None = None
    index_name: str | None = None
    recommendations: list[DraftRecommendation] = field(default_factory=list)

    def identity(self) -> str:
        key = f"{self.rule_id}|{self.ns}|{self.shape_id}|{self.index_name}"
        return f"{self.rule_id}-" + hashlib.sha256(key.encode()).hexdigest()[:8]


@dataclass
class RuleContext:
    snapshot: Snapshot
    shapes: list[ShapeStats]
    thresholds: Thresholds
    total_ms: float
    collections: dict[str, CollectionInfo]
    inserts_by_ns: dict[str, int]
    ops_by_ns: dict[str, int]

    def impact_of(self, shape: ShapeStats) -> float:
        if self.total_ms <= 0:
            return 0.0
        return min(1.0, shape.total_ms / self.total_ms)

    def ns_time_share(self, ns: str) -> float:
        if self.total_ms <= 0:
            return 0.0
        ns_ms = sum(s.total_ms for s in self.shapes if s.shape.ns == ns)
        return min(1.0, ns_ms / self.total_ms)


Rule = Callable[[RuleContext], list[Draft]]


def first_sample(stats: ShapeStats) -> Mapping[str, Any]:
    return stats.samples[0] if stats.samples else {}


def raw_filter_and_sort(stats: ShapeStats) -> tuple[dict[str, Any], list[tuple[str, int]]]:
    """The literal filter and sort of a representative execution.

    For an aggregation, the leading `$match` (and a `$sort` right after it) are
    what an index can serve.
    """
    sample = first_sample(stats)
    filter_doc, sort, _, pipeline = extract_parts(stats.shape.command_name, sample)
    sort_spec = [(str(k), int(v)) for k, v in sort.items() if isinstance(v, int | float)]
    if pipeline:
        if pipeline and isinstance(pipeline[0], Mapping) and "$match" in pipeline[0]:
            match = pipeline[0]["$match"]
            filter_doc = dict(match) if isinstance(match, Mapping) else {}
            if len(pipeline) > 1 and isinstance(pipeline[1], Mapping) and "$sort" in pipeline[1]:
                s = pipeline[1]["$sort"]
                if isinstance(s, Mapping):
                    sort_spec = [(str(k), int(v)) for k, v in s.items() if isinstance(v, int)]
    return filter_doc, sort_spec


_GROUPING_STAGES = frozenset(
    {"$group", "$count", "$bucket", "$bucketAuto", "$facet", "$sortByCount", "$setWindowFields"}
)


def is_grouping(stats: ShapeStats) -> bool:
    """Aggregations that summarize many documents legitimately return few of them."""
    pipeline = stats.shape.pipeline or []
    return any(key in _GROUPING_STAGES for stage in pipeline for key in stage)


def predicates_of(stats: ShapeStats) -> Predicates:
    filter_doc, sort = raw_filter_and_sort(stats)
    return extract_predicates(filter_doc, sort)


def performance_severity(impact: float, p95_ms: float) -> Severity:
    if impact >= 0.4 and p95_ms >= 500:
        return "critical"
    if impact >= 0.25:
        return "high"
    if impact >= 0.05:
        return "medium"
    return "low"
