"""Rules about query patterns that no ordinary index can serve well: DL006."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any

from bson import Regex

from deploylens.analysis.rules.base import (
    Draft,
    DraftRecommendation,
    RuleContext,
    performance_severity,
    raw_filter_and_sort,
)


def _flag_letters(flags: object) -> str:
    """bson.Regex keeps flags as an int (re module bits) or, rarely, a string."""
    if isinstance(flags, str):
        return flags
    if isinstance(flags, int):
        letters = [("i", re.IGNORECASE), ("m", re.MULTILINE), ("s", re.DOTALL), ("x", re.VERBOSE)]
        return "".join(ch for ch, bit in letters if flags & bit)
    return ""


def iter_regexes(filter_doc: Mapping[str, Any]) -> Iterator[tuple[str, str, str]]:
    """Yield (field, pattern, options) for every regex predicate in a filter."""
    for key, value in filter_doc.items():
        if key in ("$and", "$or", "$nor") and isinstance(value, list):
            for clause in value:
                if isinstance(clause, Mapping):
                    yield from iter_regexes(clause)
            continue
        if isinstance(value, re.Pattern):
            flags = "i" if value.flags & re.IGNORECASE else ""
            yield key, value.pattern, flags
        elif isinstance(value, Regex):
            yield key, str(value.pattern), _flag_letters(value.flags)
        elif isinstance(value, Mapping) and "$regex" in value:
            pattern = value["$regex"]
            options = str(value.get("$options", ""))
            if isinstance(pattern, Regex):
                yield (
                    key,
                    str(pattern.pattern),
                    options + _flag_letters(pattern.flags),
                )
            elif isinstance(pattern, re.Pattern):
                yield key, pattern.pattern, options + ("i" if pattern.flags & re.IGNORECASE else "")
            else:
                yield key, str(pattern), options


def is_anchored(pattern: str) -> bool:
    return pattern.startswith("^") or pattern.startswith("\\A")


def dl006_regex(ctx: RuleContext) -> list[Draft]:
    t = ctx.thresholds
    drafts: list[Draft] = []
    for stats in ctx.shapes:
        filter_doc, _ = raw_filter_and_sort(stats)
        problems: list[tuple[str, str, str, str]] = []
        for field, pattern, options in iter_regexes(filter_doc):
            if "i" in options:
                problems.append((field, pattern, options, "case-insensitive"))
            elif not is_anchored(pattern):
                problems.append((field, pattern, options, "unanchored"))
        if not problems:
            continue
        work = max(stats.avg_docs_examined, stats.keys_examined / max(stats.count, 1))
        if work < t.min_docs_examined:
            continue
        impact = ctx.impact_of(stats)
        field, pattern, options, kind = problems[0]
        if kind == "case-insensitive":
            advice = (
                f"Case-insensitive regex on {field} cannot use index bounds. Store a lowercase "
                f"copy of {field} and query it with an anchored, case-sensitive prefix, or create "
                "an index with a case-insensitive collation and query with that collation."
            )
        else:
            advice = (
                f"An unanchored regex on {field} must examine every key or document. If users "
                "search by prefix, anchor the pattern with ^; for substring or word search, use a "
                "full-text search index instead of $regex."
            )
        drafts.append(
            Draft(
                rule_id="DL006",
                title=f"{kind.capitalize()} regular expression",
                ns=stats.shape.ns,
                shape_id=stats.shape.shape_id,
                summary=(
                    f"Filter on {field} uses a {kind} regex (/{pattern}/{options}), so it examines "
                    f"{work:.0f} entries per execution."
                ),
                evidence={
                    "field": field,
                    "regex_kind": kind,
                    "executions": stats.count,
                    "p95_ms": round(stats.p95_ms, 2),
                    "share_of_query_time_pct": round(impact * 100, 1),
                    "avg_examined": round(work, 1),
                    "plan": stats.dominant_plan,
                },
                impact=impact,
                severity=performance_severity(impact, stats.p95_ms),
                recommendations=[
                    DraftRecommendation(
                        kind="rewrite_query",
                        ns=stats.shape.ns,
                        title=f"Rewrite the {kind} regex on {field}",
                        rationale=advice,
                        shape_ids=[stats.shape.shape_id],
                        verifiable=False,
                    )
                ],
            )
        )
    return drafts
