"""Rule behaviour on hand-built snapshots: thresholds, exclusions and helpers."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from bson import Regex

from deploylens.analysis.engine import analyze
from deploylens.analysis.rules.base import Thresholds, performance_severity
from deploylens.analysis.rules.queries import is_anchored, iter_regexes
from deploylens.models import CollectionInfo, IndexInfo, Operation, ServerInfo, Snapshot

NOW = datetime(2026, 12, 8, tzinfo=UTC)


def _coll(ns: str, indexes: list[IndexInfo] | None = None, count: int = 10_000) -> CollectionInfo:
    return CollectionInfo(
        ns=ns,
        count=count,
        size_bytes=count * 200,
        avg_obj_size=200,
        storage_size_bytes=count * 100,
        total_index_size_bytes=1000,
        indexes=indexes or [IndexInfo(name="_id_", key=[("_id", 1)])],
    )


def _find(
    ns: str,
    filt: dict[str, Any],
    ms: float = 20,
    docs: int = 10_000,
    ret: int = 1,
    plan: str = "COLLSCAN",
    sort: dict[str, int] | None = None,
    sorted_in_mem: bool = False,
) -> Operation:
    cmd: dict[str, Any] = {"find": ns.split(".")[1], "filter": filt}
    if sort:
        cmd["sort"] = sort
    return Operation(
        source="profiler",
        ns=ns,
        command_name="find",
        command=cmd,
        millis=ms,
        docs_examined=docs if plan == "COLLSCAN" else ret,
        keys_examined=0 if plan == "COLLSCAN" else docs,
        n_returned=ret,
        plan_summary=plan,
        has_sort_stage=sorted_in_mem,
    )


def _snap(ops: list[Operation], colls: list[CollectionInfo]) -> Snapshot:
    return Snapshot(
        tool_version="test",
        collected_at=NOW,
        server=ServerInfo(version="9.0.8", topology="replica_set", host="h"),
        databases=["db"],
        operations=ops,
        collections=colls,
    )


def test_small_collscans_are_ignored() -> None:
    ops = [_find("db.c", {"a": i}, docs=50) for i in range(20)]
    assert analyze(_snap(ops, [_coll("db.c", count=50)]), now=NOW).findings == []


def test_collscan_found_and_threshold_override() -> None:
    ops = [_find("db.c", {"a": i}, docs=5_000) for i in range(20)]
    snap = _snap(ops, [_coll("db.c")])
    assert [f.rule_id for f in analyze(snap, now=NOW).findings] == ["DL001"]
    strict = Thresholds(min_docs_examined=10_000)
    assert analyze(snap, thresholds=strict, now=NOW).findings == []


def test_rules_subset() -> None:
    ops = [_find("db.c", {"a": i}, docs=5_000) for i in range(20)]
    result = analyze(_snap(ops, [_coll("db.c")]), rules=["DL005"], now=NOW)
    assert result.findings == []


def test_existing_index_is_not_recommended_again() -> None:
    idx = [
        IndexInfo(name="_id_", key=[("_id", 1)]),
        IndexInfo(name="a_1_b_1", key=[("a", 1), ("b", 1)]),
    ]
    ops = [_find("db.c", {"a": i}, docs=5_000) for i in range(20)]
    result = analyze(_snap(ops, [_coll("db.c", idx)]), now=NOW)
    assert all(r.keys != [("a", 1)] for r in result.recommendations)


def test_unique_prefix_index_is_not_redundant() -> None:
    idx = [
        IndexInfo(name="_id_", key=[("_id", 1)]),
        IndexInfo(name="a_1", key=[("a", 1)], unique=True),
        IndexInfo(name="a_1_b_1", key=[("a", 1), ("b", 1)]),
    ]
    ops = [_find("db.c", {"a": 1}, docs=1, plan="IXSCAN { a: 1 }")]
    result = analyze(_snap(ops, [_coll("db.c", idx)]), now=NOW)
    assert "DL004" not in {f.rule_id for f in result.findings}


def test_unused_index_needs_observed_traffic() -> None:
    idx = [
        IndexInfo(name="_id_", key=[("_id", 1)]),
        IndexInfo(name="z_1", key=[("z", 1)], accesses=0, accesses_since=NOW),
    ]
    quiet = analyze(_snap([], [_coll("db.c", idx)]), now=NOW)
    assert "DL005" not in {f.rule_id for f in quiet.findings}
    busy_ops = [_find("db.c", {"_id": i}, docs=1, ret=1, plan="IDHACK") for i in range(50)]
    busy = analyze(_snap(busy_ops, [_coll("db.c", idx)]), now=NOW)
    assert "DL005" in {f.rule_id for f in busy.findings}


def test_case_insensitive_and_unanchored_regex() -> None:
    ops = [
        _find(
            "db.c",
            {"name": re.compile("abc", re.IGNORECASE)},
            docs=5_000,
            plan="IXSCAN { name: 1 }",
        )
        for _ in range(20)
    ]
    idx = [IndexInfo(name="_id_", key=[("_id", 1)]), IndexInfo(name="name_1", key=[("name", 1)])]
    result = analyze(_snap(ops, [_coll("db.c", idx)]), now=NOW)
    assert "DL006" in {f.rule_id for f in result.findings}


def test_iter_regexes_variants() -> None:
    found = list(
        iter_regexes(
            {
                "a": re.compile("^x"),
                "b": Regex("y", "i"),
                "c": {"$regex": "z", "$options": "i"},
                "d": {"$regex": Regex("w", "m")},
                "e": {"$regex": re.compile("v", re.IGNORECASE)},
                "$and": [{"f": re.compile("u")}],
                "g": 5,
            }
        )
    )
    assert ("a", "^x", "") in found
    assert ("b", "y", "i") in found
    assert ("c", "z", "i") in found
    assert ("d", "w", "m") in found
    assert ("e", "v", "i") in found
    assert ("f", "u", "") in found
    assert is_anchored("^a") and is_anchored("\\Aa") and not is_anchored("a")


def test_severity_bands() -> None:
    assert performance_severity(0.5, 600) == "critical"
    assert performance_severity(0.5, 100) == "high"
    assert performance_severity(0.1, 100) == "medium"
    assert performance_severity(0.01, 100) == "low"


def test_empty_snapshot() -> None:
    result = analyze(_snap([], []), now=NOW)
    assert result.findings == [] and result.total_ms == 0
