"""Rules about queries that need a better index: DL001, DL002, DL003, DL007."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from deploylens.analysis.esr import (
    Predicates,
    covers,
    ers_keys,
    esr_keys,
    format_keys,
    index_name,
)
from deploylens.analysis.rules.base import (
    Draft,
    DraftRecommendation,
    RuleContext,
    first_sample,
    is_grouping,
    performance_severity,
    predicates_of,
    raw_filter_and_sort,
)
from deploylens.models import ShapeStats


def _plan_share(stats: ShapeStats, token: str) -> float:
    hits = sum(n for plan, n in stats.plans.items() if token in plan)
    return hits / max(stats.count, 1)


def _evidence(stats: ShapeStats, impact: float) -> dict[str, float | int | str]:
    return {
        "executions": stats.count,
        "p50_ms": round(stats.p50_ms, 2),
        "p95_ms": round(stats.p95_ms, 2),
        "total_ms": round(stats.total_ms, 1),
        "share_of_query_time_pct": round(impact * 100, 1),
        "avg_docs_examined": round(stats.avg_docs_examined, 1),
        "avg_keys_examined": round(stats.keys_examined / max(stats.count, 1), 1),
        "avg_returned": round(stats.n_returned / max(stats.count, 1), 1),
        "docs_examined_per_returned": round(stats.docs_per_returned, 1),
        "plan": stats.dominant_plan,
    }


def _rationale(p: Predicates, keys: list[tuple[str, int]]) -> str:
    parts = []
    if p.equality:
        parts.append("equality on " + ", ".join(p.equality))
    if p.sort:
        parts.append("sort on " + ", ".join(f"{f} {'asc' if d > 0 else 'desc'}" for f, d in p.sort))
    if p.range:
        parts.append("range on " + ", ".join(p.range))
    return (
        f"ESR order for {'; '.join(parts)}: equality fields first, then the sort, then the range "
        f"gives {format_keys(keys)}."
    )


def esr_recommendation(ctx: RuleContext, stats: ShapeStats) -> DraftRecommendation | None:
    """An index for this shape following ESR, unless an existing index already provides it."""
    p = predicates_of(stats)
    if not p.indexable:
        return None
    keys = esr_keys(p)
    coll = ctx.collections.get(stats.shape.ns)
    if coll and any(covers(ix.key, keys) for ix in coll.indexes if not ix.hidden):
        return None
    alternatives = []
    ers = ers_keys(p)
    if ers and ers != keys:
        alternatives.append(ers)
    return DraftRecommendation(
        kind="create_index",
        ns=stats.shape.ns,
        title=f"Create index {format_keys(keys)} on {stats.shape.ns}",
        rationale=_rationale(p, keys),
        keys=keys,
        index_name=index_name(keys),
        alternatives=alternatives,
        shape_ids=[stats.shape.shape_id],
        verifiable=True,
    )


def _examines_foreign_documents(ctx: RuleContext, stats: ShapeStats) -> bool:
    """A $lookup's foreign reads are counted in the outer command's docsExamined. When a
    pipeline examines more documents than its own collection holds, the scan is mostly
    foreign, and calling it a collection scan of this collection would mislead."""
    pipeline = stats.shape.pipeline or []
    if not any("$lookup" in stage for stage in pipeline):
        return False
    info = ctx.collections.get(stats.shape.ns)
    return info is not None and stats.avg_docs_examined > 1.5 * max(info.count, 1)


def _reads_everything_by_design(stats: ShapeStats) -> bool:
    """No filter and no sort an index could serve: a report over the whole collection
    (count of everything, $group with no leading $match). No index makes it cheaper, so
    a finding would only be noise."""
    filter_doc, sort = raw_filter_and_sort(stats)
    return not filter_doc and not sort


def dl001_collection_scan(ctx: RuleContext) -> list[Draft]:
    t = ctx.thresholds
    drafts: list[Draft] = []
    for stats in ctx.shapes:
        if _plan_share(stats, "COLLSCAN") < t.min_plan_share:
            continue
        if stats.avg_docs_examined < t.min_docs_examined:
            continue
        if stats.docs_per_returned < t.min_waste_ratio and not is_grouping(stats):
            continue
        if _examines_foreign_documents(ctx, stats):
            continue  # the work is in the $lookup's foreign collection: DL007's finding
        if _reads_everything_by_design(stats):
            continue
        impact = ctx.impact_of(stats)
        rec = esr_recommendation(ctx, stats)
        drafts.append(
            Draft(
                rule_id="DL001",
                title="Collection scan on a frequent query",
                ns=stats.shape.ns,
                shape_id=stats.shape.shape_id,
                summary=(
                    f"This query shape reads every document of {stats.shape.ns}: on average "
                    f"{stats.avg_docs_examined:.0f} documents examined to return "
                    f"{stats.n_returned / max(stats.count, 1):.1f}."
                ),
                evidence=_evidence(stats, impact),
                impact=impact,
                severity=performance_severity(impact, stats.p95_ms),
                recommendations=[rec] if rec else [],
            )
        )
    return drafts


def dl002_inefficient_index(ctx: RuleContext) -> list[Draft]:
    t = ctx.thresholds
    drafts: list[Draft] = []
    for stats in ctx.shapes:
        if _plan_share(stats, "IXSCAN") < t.min_plan_share:
            continue
        if _plan_share(stats, "COLLSCAN") >= t.min_plan_share or is_grouping(stats):
            continue
        avg_keys = stats.keys_examined / max(stats.count, 1)
        if max(stats.avg_docs_examined, avg_keys) < t.min_docs_examined:
            continue
        if max(stats.docs_per_returned, stats.keys_per_returned) < t.min_waste_ratio:
            continue
        if _examines_foreign_documents(ctx, stats):
            continue  # the examined entries belong to the $lookup's foreign collection
        impact = ctx.impact_of(stats)
        rec = esr_recommendation(ctx, stats)
        drafts.append(
            Draft(
                rule_id="DL002",
                title="Index examines far more than it returns",
                ns=stats.shape.ns,
                shape_id=stats.shape.shape_id,
                summary=(
                    f"The index used ({stats.dominant_plan}) examines "
                    f"{max(stats.docs_per_returned, stats.keys_per_returned):.0f} entries per "
                    "document returned."
                ),
                evidence=_evidence(stats, impact),
                impact=impact,
                severity=performance_severity(impact, stats.p95_ms),
                recommendations=[rec] if rec else [],
            )
        )
    return drafts


def dl003_in_memory_sort(ctx: RuleContext) -> list[Draft]:
    t = ctx.thresholds
    drafts: list[Draft] = []
    for stats in ctx.shapes:
        share = stats.sort_stage_count / max(stats.count, 1)
        if share < t.min_sort_share and stats.used_disk_count == 0:
            continue
        work = max(stats.avg_docs_examined, stats.keys_examined / max(stats.count, 1))
        if work < t.min_sort_docs and stats.used_disk_count == 0:
            continue
        if not raw_filter_and_sort(stats)[1] and stats.used_disk_count == 0:
            # The sort is not one an index can provide: on a computed value (text score,
            # $group output) or inside a $lookup. Only a spill to disk is still reported.
            continue
        impact = ctx.impact_of(stats)
        rec = esr_recommendation(ctx, stats)
        evidence = _evidence(stats, impact)
        evidence["sort_stage_share_pct"] = round(share * 100, 1)
        evidence["spilled_to_disk"] = stats.used_disk_count
        drafts.append(
            Draft(
                rule_id="DL003",
                title="Blocking in-memory sort",
                ns=stats.shape.ns,
                shape_id=stats.shape.shape_id,
                summary=(
                    f"{share * 100:.0f}% of executions sort results in memory after examining "
                    f"{work:.0f} index keys or documents on average; no index returns them in "
                    "the requested order."
                ),
                evidence=evidence,
                impact=impact,
                severity=performance_severity(impact, stats.p95_ms),
                recommendations=[rec] if rec else [],
            )
        )
    return drafts


def _correlated_fields(match: Any, variables: set[str]) -> list[str]:
    """Foreign fields compared for equality with a `let` variable in a $lookup
    sub-pipeline's leading {$match: {$expr: {$eq: ["$field", "$$var"]}}} (or an $and
    of such comparisons). MongoDB can use an index on those fields since 5.0."""
    if not isinstance(match, Mapping):
        return []
    expr = match.get("$expr")
    if not isinstance(expr, Mapping):
        return []
    clauses = expr.get("$and") if "$and" in expr else [expr]
    fields: list[str] = []
    for clause in clauses if isinstance(clauses, list) else []:
        if not isinstance(clause, Mapping) or not isinstance(clause.get("$eq"), list):
            continue
        args = clause["$eq"]
        if len(args) != 2 or not all(isinstance(a, str) for a in args):
            continue
        field = next((a for a in args if a.startswith("$") and not a.startswith("$$")), None)
        var = next((a for a in args if a.startswith("$$")), None)
        if field and var and var[2:].split(".")[0] in variables and field[1:] not in fields:
            fields.append(field[1:])
    return fields


def lookup_index_keys(lookup: Mapping[str, Any]) -> list[tuple[str, int]]:
    """The index a $lookup needs on its foreign collection, or [] when it needs none.

    localField/foreignField: the foreign field. A correlated sub-pipeline (`let` and
    `pipeline`): the fields of its leading $expr equality match, then the sort that
    directly follows it."""
    foreign_field = lookup.get("foreignField")
    if isinstance(foreign_field, str):
        return [(foreign_field, 1)]
    let = lookup.get("let")
    pipeline = lookup.get("pipeline")
    if not isinstance(let, Mapping) or not isinstance(pipeline, list) or not pipeline:
        return []
    first = pipeline[0]
    if not isinstance(first, Mapping) or "$match" not in first:
        return []
    fields = _correlated_fields(first["$match"], {str(k) for k in let})
    if not fields:
        return []
    keys = [(f, 1) for f in fields]
    if len(pipeline) > 1 and isinstance(pipeline[1], Mapping):
        sort = pipeline[1].get("$sort")
        if isinstance(sort, Mapping):
            keys += [
                (str(k), 1 if v >= 0 else -1)
                for k, v in sort.items()
                if isinstance(v, int) and str(k) not in fields
            ]
    return keys


def dl007_unindexed_lookup(ctx: RuleContext) -> list[Draft]:
    t = ctx.thresholds
    drafts: list[Draft] = []
    for stats in ctx.shapes:
        if stats.shape.command_name != "aggregate":
            continue
        pipeline = first_sample(stats).get("pipeline") or []
        db = stats.shape.ns.split(".", 1)[0]
        for stage in pipeline:
            if not isinstance(stage, Mapping) or "$lookup" not in stage:
                continue
            lookup = stage["$lookup"]
            if not isinstance(lookup, Mapping):
                continue
            from_coll = lookup.get("from")
            keys = lookup_index_keys(lookup)
            if not keys or not isinstance(from_coll, str):
                continue
            foreign_field = keys[0][0]
            foreign_ns = f"{db}.{from_coll}"
            coll = ctx.collections.get(foreign_ns)
            if coll is None:
                continue
            if any(ix.fields[:1] == [foreign_field] for ix in coll.indexes if not ix.hidden):
                continue
            if stats.avg_docs_examined < t.min_docs_examined:
                continue
            impact = ctx.impact_of(stats)
            evidence = _evidence(stats, impact)
            evidence["foreign_collection"] = foreign_ns
            evidence["foreign_collection_docs"] = coll.count
            drafts.append(
                Draft(
                    rule_id="DL007",
                    title="$lookup without an index on the foreign field",
                    ns=stats.shape.ns,
                    shape_id=stats.shape.shape_id,
                    summary=(
                        f"Each input document of this pipeline scans {foreign_ns} "
                        f"({coll.count} documents) because {foreign_field} is not indexed."
                    ),
                    evidence=evidence,
                    impact=impact,
                    severity=performance_severity(impact, stats.p95_ms),
                    recommendations=[
                        DraftRecommendation(
                            kind="create_index",
                            ns=foreign_ns,
                            title=f"Create index {format_keys(keys)} on {foreign_ns}",
                            rationale=(
                                f"$lookup matches {foreign_field} once per input document; an "
                                "index turns each match from a collection scan into an index seek"
                                + (
                                    " and returns the joined documents already sorted."
                                    if len(keys) > 1
                                    else "."
                                )
                            ),
                            keys=keys,
                            index_name=index_name(keys),
                            shape_ids=[stats.shape.shape_id],
                            verifiable=True,
                        )
                    ],
                )
            )
    return drafts
