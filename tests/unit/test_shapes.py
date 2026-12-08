from __future__ import annotations

import datetime as dt
import re

from bson import ObjectId, Regex

from deploylens.analysis.shapes import extract_parts, normalize_filter, shape_of, type_token


def test_type_tokens() -> None:
    assert type_token(None) == "?null"
    assert type_token(True) == "?bool"
    assert type_token(3) == "?num"
    assert type_token(2.5) == "?num"
    assert type_token("x") == "?str"
    assert type_token(ObjectId()) == "?oid"
    assert type_token(dt.datetime(2026, 1, 1)) == "?date"
    assert type_token(re.compile("a")) == "?regex"
    assert type_token(Regex("a")) == "?regex"
    assert type_token(b"x") == "?bin"


def test_literals_do_not_change_the_shape() -> None:
    a = shape_of("db.c", "find", {"find": "c", "filter": {"a": 1, "b": "x"}})
    b = shape_of("db.c", "find", {"find": "c", "filter": {"b": "y", "a": 99}})
    assert a.shape_id == b.shape_id


def test_operators_change_the_shape() -> None:
    a = shape_of("db.c", "find", {"find": "c", "filter": {"a": 1}})
    b = shape_of("db.c", "find", {"find": "c", "filter": {"a": {"$gt": 1}}})
    assert a.shape_id != b.shape_id


def test_namespace_and_command_change_the_shape() -> None:
    a = shape_of("db.c", "find", {"find": "c", "filter": {"a": 1}})
    b = shape_of("db.d", "find", {"find": "d", "filter": {"a": 1}})
    c = shape_of("db.c", "count", {"count": "c", "query": {"a": 1}})
    assert len({a.shape_id, b.shape_id, c.shape_id}) == 3


def test_sort_order_is_kept() -> None:
    a = shape_of("db.c", "find", {"find": "c", "filter": {}, "sort": {"a": 1, "b": -1}})
    b = shape_of("db.c", "find", {"find": "c", "filter": {}, "sort": {"b": -1, "a": 1}})
    assert a.shape_id != b.shape_id
    assert a.sort == [("a", 1), ("b", -1)]


def test_in_list_length_does_not_matter() -> None:
    a = normalize_filter({"a": {"$in": [1, 2, 3]}})
    b = normalize_filter({"a": {"$in": [4]}})
    assert a == b == {"a": {"$in": ["?num"]}}


def test_and_clauses_are_order_independent() -> None:
    a = normalize_filter({"$and": [{"a": 1}, {"b": "x"}]})
    b = normalize_filter({"$and": [{"b": "y"}, {"a": 2}]})
    assert a == b


def test_aggregate_keeps_field_paths_and_project_flags() -> None:
    shape = shape_of(
        "db.c",
        "aggregate",
        {
            "aggregate": "c",
            "pipeline": [
                {"$match": {"status": "A"}},
                {"$group": {"_id": "$customerId", "n": {"$sum": 1}}},
                {"$project": {"n": 1, "_id": 0}},
            ],
        },
    )
    assert shape.pipeline is not None
    assert shape.pipeline[1]["$group"]["_id"] == "$customerId"
    assert shape.pipeline[2]["$project"] == {"_id": 0, "n": 1}


def test_lookup_names_are_kept_verbatim() -> None:
    shape = shape_of(
        "db.c",
        "aggregate",
        {
            "aggregate": "c",
            "pipeline": [
                {"$lookup": {"from": "o", "localField": "_id", "foreignField": "cid", "as": "x"}}
            ],
        },
    )
    assert shape.pipeline == [
        {"$lookup": {"as": "x", "foreignField": "cid", "from": "o", "localField": "_id"}}
    ]


def test_extract_parts_for_each_command() -> None:
    f, s, p, pl = extract_parts(
        "find", {"filter": {"a": 1}, "sort": {"b": 1}, "projection": {"a": 1}}
    )
    assert f == {"a": 1} and s == {"b": 1} and p == ["a"] and pl is None
    f, *_ = extract_parts("count", {"query": {"a": 1}})
    assert f == {"a": 1}
    f, *_ = extract_parts("update", {"updates": [{"q": {"a": 1}, "u": {"$set": {"b": 2}}}]})
    assert f == {"a": 1}
    f, *_ = extract_parts("delete", {"q": {"a": 1}})
    assert f == {"a": 1}
    _, _, _, pl = extract_parts("aggregate", {"pipeline": [{"$match": {"a": 1}}]})
    assert pl == [{"$match": {"a": 1}}]


def test_dollar_strings_are_literals_in_filters_but_paths_in_expressions() -> None:
    a = shape_of("db.c", "find", {"find": "c", "filter": {"price": "$5"}})
    b = shape_of("db.c", "find", {"find": "c", "filter": {"price": "$9"}})
    assert a.shape_id == b.shape_id  # string literals, found by a property test
    c = shape_of("db.c", "find", {"find": "c", "filter": {"$expr": {"$gt": ["$a", "$b"]}}})
    d = shape_of("db.c", "find", {"find": "c", "filter": {"$expr": {"$gt": ["$a", "$c"]}}})
    assert c.shape_id != d.shape_id
    m = shape_of("db.c", "aggregate", {"aggregate": "c", "pipeline": [{"$match": {"t": "$x"}}]})
    n = shape_of("db.c", "aggregate", {"aggregate": "c", "pipeline": [{"$match": {"t": "$y"}}]})
    assert m.shape_id == n.shape_id
