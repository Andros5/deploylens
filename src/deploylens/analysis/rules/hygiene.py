"""Rules about indexes that cost writes and memory without helping reads: DL004, DL005."""

from __future__ import annotations

from deploylens.analysis.esr import eligible_for_redundancy, format_keys, redundant_prefix_pairs
from deploylens.analysis.rules.base import Draft, DraftRecommendation, RuleContext


def _hide(ns: str, name: str, reason: str) -> DraftRecommendation:
    return DraftRecommendation(
        kind="hide_index",
        ns=ns,
        title=f"Hide index {name} on {ns}, then drop it if nothing regresses",
        rationale=(
            f"{reason} Hiding keeps the index maintained but invisible to the query planner, so "
            "the change is reversible in one command (unhide) while you watch for regressions."
        ),
        index_name=name,
        verifiable=True,
    )


def dl004_redundant_prefix(ctx: RuleContext) -> list[Draft]:
    drafts: list[Draft] = []
    for ns, coll in sorted(ctx.collections.items()):
        for redundant, covering in redundant_prefix_pairs(coll.indexes):
            drafts.append(
                Draft(
                    rule_id="DL004",
                    title="Redundant prefix index",
                    ns=ns,
                    index_name=redundant.name,
                    summary=(
                        f"Index {redundant.name} {format_keys(redundant.key)} is a prefix of "
                        f"{covering.name} {format_keys(covering.key)}, which can serve the same "
                        "queries. Every write still pays to maintain both."
                    ),
                    evidence={
                        "redundant_index": redundant.name,
                        "covering_index": covering.name,
                        "redundant_index_accesses": redundant.accesses
                        if redundant.accesses is not None
                        else "unknown",
                        "collection_docs": coll.count,
                        "indexes_on_collection": len(coll.indexes),
                    },
                    impact=0.0,
                    severity="low",
                    recommendations=[
                        _hide(
                            ns,
                            redundant.name,
                            f"{covering.name} starts with the same keys.",
                        )
                    ],
                )
            )
    return drafts


def dl005_unused_index(ctx: RuleContext) -> list[Draft]:
    drafts: list[Draft] = []
    for ns, coll in sorted(ctx.collections.items()):
        if ctx.ops_by_ns.get(ns, 0) == 0:
            # No observed workload on this collection: "unused" would be a guess.
            continue
        redundant = {r.name for r, _ in redundant_prefix_pairs(coll.indexes)}
        for ix in coll.indexes:
            if ix.accesses is None or ix.accesses > 0:
                continue
            if not eligible_for_redundancy(ix) or ix.name in redundant:
                continue
            since = ix.accesses_since.isoformat() if ix.accesses_since else "unknown"
            drafts.append(
                Draft(
                    rule_id="DL005",
                    title="Unused index",
                    ns=ns,
                    index_name=ix.name,
                    summary=(
                        f"Index {ix.name} {format_keys(ix.key)} has not been used by any query "
                        f"since {since}, while {ctx.ops_by_ns.get(ns, 0)} operations ran on "
                        "this collection."
                    ),
                    evidence={
                        "index": ix.name,
                        "accesses": 0,
                        "accesses_since": since,
                        "observed_operations": ctx.ops_by_ns.get(ns, 0),
                        "collection_docs": coll.count,
                    },
                    impact=0.0,
                    severity="low",
                    recommendations=[_hide(ns, ix.name, "No observed query uses it.")],
                )
            )
    return drafts
