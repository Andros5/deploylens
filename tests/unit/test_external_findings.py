"""Rule behaviour found on MongoDB's sample datasets (docs/evaluation.md, External datasets)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from bson import Decimal128, ObjectId
from tests.unit.test_rules_edges import NOW, _coll, _find, _snap

from deploylens.analysis.engine import analyze
from deploylens.analysis.rules.indexing import lookup_index_keys
from deploylens.models import Operation, ScanResult, Snapshot


def _agg(
    ns: str,
    pipeline: list[dict[str, Any]],
    docs: int,
    ret: int = 1,
    plan: str = "COLLSCAN",
    sorted_in_mem: bool = False,
) -> Operation:
    return Operation(
        source="profiler",
        ns=ns,
        command_name="aggregate",
        command={"aggregate": ns.split(".")[1], "pipeline": pipeline},
        millis=20,
        docs_examined=docs,
        keys_examined=0 if plan == "COLLSCAN" else ret,
        n_returned=ret,
        plan_summary=plan,
        has_sort_stage=sorted_in_mem,
    )


def _rules(snap: Snapshot) -> list[str]:
    return sorted(f.rule_id for f in analyze(snap, now=NOW).findings)


def test_lookup_keys_for_both_forms() -> None:
    assert lookup_index_keys({"from": "c", "localField": "_id", "foreignField": "m"}) == [("m", 1)]
    correlated = {
        "from": "comments",
        "let": {"id": "$_id"},
        "pipeline": [
            {"$match": {"$expr": {"$eq": ["$movie_id", "$$id"]}}},
            {"$sort": {"date": -1}},
        ],
        "as": "comments",
    }
    assert lookup_index_keys(correlated) == [("movie_id", 1), ("date", -1)]
    both = {
        "from": "c",
        "let": {"a": "$x", "b": "$y"},
        "pipeline": [
            {"$match": {"$expr": {"$and": [{"$eq": ["$$a", "$p"]}, {"$eq": ["$q", "$$b"]}]}}}
        ],
    }
    assert lookup_index_keys(both) == [("p", 1), ("q", 1)]
    # A comparison with a constant, or no let, gives nothing to index for the join.
    assert lookup_index_keys({"from": "c", "pipeline": [{"$match": {"a": 1}}]}) == []
    unrelated = {
        "from": "c",
        "let": {"a": "$x"},
        "pipeline": [{"$match": {"$expr": {"$eq": ["$p", 1]}}}],
    }
    assert lookup_index_keys(unrelated) == []


def test_correlated_lookup_is_dl007_with_sort_in_the_index() -> None:
    pipeline = [
        {"$match": {"_id": ObjectId()}},
        {
            "$lookup": {
                "from": "comments",
                "let": {"id": "$_id"},
                "pipeline": [
                    {"$match": {"$expr": {"$eq": ["$movie_id", "$$id"]}}},
                    {"$sort": {"date": -1}},
                ],
                "as": "comments",
            }
        },
    ]
    # One movie read by _id; the 41k examined documents belong to comments.
    ops = [
        _agg(
            "db.movies", pipeline, docs=41_000, ret=1, plan="IXSCAN { _id: 1 }", sorted_in_mem=True
        )
        for _ in range(20)
    ]
    snap = _snap(ops, [_coll("db.movies", count=21_000), _coll("db.comments", count=41_000)])
    result = analyze(snap, now=NOW)
    assert [f.rule_id for f in result.findings] == ["DL007"]
    assert result.recommendations[0].ns == "db.comments"
    assert result.recommendations[0].keys == [("movie_id", 1), ("date", -1)]


def test_whole_collection_reports_are_not_findings() -> None:
    report = [{"$group": {"_id": "$email", "n": {"$sum": 1}}}, {"$sort": {"n": -1}}]
    count_all = [{"$match": {}}, {"$group": {"_id": 1, "n": {"$sum": 1}}}]
    ops = [_agg("db.c", report, docs=10_000, ret=20, sorted_in_mem=True) for _ in range(10)]
    ops += [_agg("db.c", count_all, docs=10_000) for _ in range(10)]
    assert _rules(_snap(ops, [_coll("db.c")])) == []


def test_filtered_report_still_gets_dl001_but_not_dl003() -> None:
    per_year = [
        {"$match": {"year": {"$type": "number"}}},
        {"$group": {"_id": "$year", "n": {"$sum": 1}}},
        {"$sort": {"_id": 1}},
    ]
    ops = [_agg("db.c", per_year, docs=10_000, ret=100, sorted_in_mem=True) for _ in range(10)]
    assert _rules(_snap(ops, [_coll("db.c")])) == ["DL001"]


def test_sort_by_text_score_is_not_dl003() -> None:
    ops = []
    for _ in range(10):
        op = _find("db.c", {"$text": {"$search": "x"}}, docs=500, ret=20, plan="TEXT_MATCH")
        op.command["sort"] = {"score": {"$meta": "textScore"}}
        op.has_sort_stage = True
        ops.append(op)
    assert "DL003" not in _rules(_snap(ops, [_coll("db.c")]))


def test_unfiltered_sort_still_gets_dl003() -> None:
    ops = [
        _find("db.c", {}, docs=10_000, ret=20, sort={"rank": -1}, sorted_in_mem=True)
        for _ in range(10)
    ]
    assert _rules(_snap(ops, [_coll("db.c")])) == ["DL001", "DL003"]


def test_bson_literals_survive_json() -> None:
    """A scan of queries on ObjectId or Decimal128 values must be writable and replayable."""
    oid = ObjectId()
    when = datetime(2020, 1, 1, tzinfo=UTC)
    filt = {
        "_id": oid,
        "d": {"$gte": when},
        "p": Decimal128("1.5"),
        "r": {"$regex": "^a", "$options": "i"},
    }
    ops = [_find("db.c", filt, docs=10_000) for _ in range(5)]
    snap = _snap(ops, [_coll("db.c")])
    back = Snapshot.model_validate_json(snap.model_dump_json())
    assert back.operations[0].command["filter"] == filt
    scan = analyze(back, now=NOW)
    again = ScanResult.model_validate_json(scan.model_dump_json())
    assert again.shapes[0].samples[0]["filter"]["_id"] == oid
