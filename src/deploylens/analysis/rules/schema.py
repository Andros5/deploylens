"""Rules about document design and growth: DL008, DL009, DL010."""

from __future__ import annotations

from deploylens.analysis.rules.base import Draft, DraftRecommendation, RuleContext
from deploylens.models import Severity

_MB = 1024 * 1024


def dl008_unbounded_array(ctx: RuleContext) -> list[Draft]:
    t = ctx.thresholds
    drafts: list[Draft] = []
    for ns, coll in sorted(ctx.collections.items()):
        for fp in coll.fields:
            if fp.array_len_max is None:
                continue
            p95 = fp.array_len_p95 or 0
            if p95 < t.array_p95_warn and fp.array_len_max < t.array_max_warn:
                continue
            severity: Severity = "high" if fp.array_len_max >= t.array_max_high else "medium"
            drafts.append(
                Draft(
                    rule_id="DL008",
                    title="Unbounded array growth",
                    ns=ns,
                    index_name=None,
                    shape_id=None,
                    summary=(
                        f"Array {fp.path} reaches {fp.array_len_max} elements (P95 {p95:.0f}) in "
                        "sampled documents. Large, growing arrays make every update rewrite a "
                        "bigger document and push documents toward the 16 MB limit."
                    ),
                    evidence={
                        "field": fp.path,
                        "array_len_p50": fp.array_len_p50 or 0,
                        "array_len_p95": p95,
                        "array_len_max": fp.array_len_max,
                        "sampled_docs": coll.sampled_docs,
                        "avg_doc_bytes": round(coll.avg_obj_size),
                    },
                    impact=ctx.ns_time_share(ns),
                    severity=severity,
                    recommendations=[
                        DraftRecommendation(
                            kind="schema_change",
                            ns=ns,
                            title=f"Bound the {fp.path} array",
                            rationale=(
                                f"Move {fp.path} elements to their own collection referencing the "
                                "parent, or keep only the latest N elements in the parent (subset "
                                "pattern) and store the rest in buckets of fixed size (bucket "
                                "pattern)."
                            ),
                            verifiable=False,
                        )
                    ],
                )
            )
    return drafts


def dl009_oversized_documents(ctx: RuleContext) -> list[Draft]:
    t = ctx.thresholds
    drafts: list[Draft] = []
    for ns, coll in sorted(ctx.collections.items()):
        p95 = coll.doc_size_p95 or 0.0
        dmax = coll.doc_size_max or 0
        if coll.avg_obj_size < t.doc_avg_warn_bytes and p95 < t.doc_p95_warn_bytes:
            continue
        severity: Severity = "high" if dmax >= t.doc_max_high_bytes else "medium"
        drafts.append(
            Draft(
                rule_id="DL009",
                title="Oversized documents",
                ns=ns,
                summary=(
                    f"Documents in {ns} average {coll.avg_obj_size / 1024:.0f} KB (P95 "
                    f"{p95 / 1024:.0f} KB, max {dmax / 1024:.0f} KB). Every read of a document "
                    "loads all of it into the cache, so fewer documents fit in memory."
                ),
                evidence={
                    "avg_doc_kb": round(coll.avg_obj_size / 1024, 1),
                    "p95_doc_kb": round(p95 / 1024, 1),
                    "max_doc_kb": round(dmax / 1024, 1),
                    "collection_docs": coll.count,
                    "collection_size_mb": round(coll.size_bytes / _MB, 1),
                },
                impact=ctx.ns_time_share(ns),
                severity=severity,
                recommendations=[
                    DraftRecommendation(
                        kind="schema_change",
                        ns=ns,
                        title=f"Split large documents in {ns}",
                        rationale=(
                            "Keep the fields that queries read often in the main document and "
                            "move large, rarely read fields (blobs, history, raw payloads) to a "
                            "separate collection (subset pattern), or to GridFS for files."
                        ),
                        verifiable=False,
                    )
                ],
            )
        )
    return drafts


def dl010_monotonic_hotspot(ctx: RuleContext) -> list[Draft]:
    t = ctx.thresholds
    drafts: list[Draft] = []
    for ns, coll in sorted(ctx.collections.items()):
        inserts = ctx.inserts_by_ns.get(ns, 0)
        total = ctx.ops_by_ns.get(ns, 0) + inserts
        if inserts < t.min_inserts_hotspot or total == 0:
            continue
        share = inserts / total
        if share < t.insert_share_hotspot or not coll.natural_order_monotonic:
            continue
        fields = ", ".join(coll.natural_order_monotonic)
        first = coll.natural_order_monotonic[0]
        drafts.append(
            Draft(
                rule_id="DL010",
                title="Monotonically increasing key (shard-key hot spot)",
                ns=ns,
                summary=(
                    f"{share * 100:.0f}% of operations on {ns} are inserts and {fields} only "
                    "increase. As a range shard key, all new documents would land in the last "
                    "chunk, so one shard would take every write."
                ),
                evidence={
                    "insert_share_pct": round(share * 100, 1),
                    "inserts_observed": inserts,
                    "monotonic_fields": fields,
                    "collection_docs": coll.count,
                },
                impact=min(1.0, share),
                severity="low",
                recommendations=[
                    DraftRecommendation(
                        kind="shard_key_advice",
                        ns=ns,
                        title=f"Do not shard {ns} on {first} alone",
                        rationale=(
                            f"If {ns} is sharded, use a hashed key on {first} to spread inserts, "
                            f"or "
                            f"a compound key that starts with a high-cardinality field queries "
                            f"filter on (for example a tenant or device id) followed by {first}."
                        ),
                        verifiable=False,
                    )
                ],
            )
        )
    return drafts
