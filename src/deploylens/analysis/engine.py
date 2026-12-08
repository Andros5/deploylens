"""Run the rule catalog over a snapshot and produce a ranked `ScanResult`."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime

from deploylens import __version__
from deploylens.analysis.rules import RULES, RuleContext, Thresholds
from deploylens.analysis.rules.base import Draft
from deploylens.analysis.stats import build_shape_stats, insert_counts
from deploylens.collector.ops import merge_getmores
from deploylens.models import (
    SEVERITY_ORDER,
    Finding,
    Recommendation,
    ScanResult,
    Snapshot,
)


def _rank_key(f: Finding) -> tuple[int, float, str]:
    return (-SEVERITY_ORDER[f.severity], -f.impact, f.finding_id)


def analyze(
    snapshot: Snapshot,
    thresholds: Thresholds | None = None,
    rules: Iterable[str] | None = None,
    now: datetime | None = None,
) -> ScanResult:
    """Pure function: the same snapshot and thresholds always give the same result."""
    thresholds = thresholds or Thresholds()
    ops = merge_getmores([op.model_copy() for op in snapshot.operations])
    shapes = build_shape_stats(ops)
    total_ms = sum(s.total_ms for s in shapes)
    ops_by_ns: Counter[str] = Counter()
    for s in shapes:
        ops_by_ns[s.shape.ns] += s.count
    ctx = RuleContext(
        snapshot=snapshot,
        shapes=shapes,
        thresholds=thresholds,
        total_ms=total_ms,
        collections={c.ns: c for c in snapshot.collections},
        inserts_by_ns=insert_counts(ops),
        ops_by_ns=dict(ops_by_ns),
    )

    selected = list(rules) if rules is not None else list(RULES)
    drafts: list[Draft] = []
    for rule_id in selected:
        drafts.extend(RULES[rule_id](ctx))

    findings: list[Finding] = []
    recommendations: dict[str, Recommendation] = {}
    for d in drafts:
        rec_ids: list[str] = []
        for r in d.recommendations:
            rid = r.identity()
            rec_ids.append(rid)
            if rid in recommendations:
                existing = recommendations[rid]
                for sid in r.shape_ids:
                    if sid not in existing.shape_ids:
                        existing.shape_ids.append(sid)
                continue
            recommendations[rid] = Recommendation(
                rec_id=rid,
                kind=r.kind,
                ns=r.ns,
                title=r.title,
                rationale=r.rationale,
                keys=r.keys,
                index_name=r.index_name,
                alternatives=r.alternatives,
                shape_ids=list(r.shape_ids),
                verifiable=r.verifiable,
            )
        findings.append(
            Finding(
                finding_id=d.identity(),
                rule_id=d.rule_id,
                title=d.title,
                severity=d.severity,
                impact=round(min(max(d.impact, 0.0), 1.0), 4),
                ns=d.ns,
                shape_id=d.shape_id,
                index_name=d.index_name,
                summary=d.summary,
                evidence=d.evidence,
                recommendation_ids=rec_ids,
            )
        )
    findings.sort(key=_rank_key)
    return ScanResult(
        tool_version=__version__,
        analyzed_at=now or datetime.now(UTC),
        server=snapshot.server,
        shapes=shapes,
        findings=findings,
        recommendations=sorted(recommendations.values(), key=lambda r: r.rec_id),
        total_ms=round(total_ms, 3),
        warnings=list(snapshot.warnings),
    )
