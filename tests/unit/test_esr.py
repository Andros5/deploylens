from __future__ import annotations

import re

from deploylens.analysis.esr import (
    classify_value,
    covers,
    eligible_for_redundancy,
    ers_keys,
    esr_keys,
    extract_predicates,
    format_keys,
    index_name,
    is_prefix,
    redundant_prefix_pairs,
)
from deploylens.models import IndexInfo


def test_classify() -> None:
    assert classify_value(5, has_sort=False) == "equality"
    assert classify_value({"$eq": 5}, has_sort=False) == "equality"
    assert classify_value({"$gt": 5}, has_sort=False) == "range"
    assert classify_value({"$ne": 5}, has_sort=False) == "range"
    assert classify_value({"$nin": [1]}, has_sort=False) == "range"
    assert classify_value(re.compile("^a"), has_sort=False) == "range"
    assert classify_value({"$regex": "a", "$options": "i"}, has_sort=False) == "range"
    assert classify_value({"$elemMatch": {"a": 1}}, has_sort=False) == "equality"
    assert classify_value({"$exists": True}, has_sort=False) == "unindexable"
    assert classify_value({"x": 1}, has_sort=False) == "equality"


def test_large_in_with_sort_is_a_range() -> None:
    small = {"$in": list(range(10))}
    large = {"$in": list(range(500))}
    assert classify_value(small, has_sort=True) == "equality"
    assert classify_value(large, has_sort=False) == "equality"
    assert classify_value(large, has_sort=True) == "range"


def test_esr_order() -> None:
    p = extract_predicates(
        {"status": "A", "total": {"$gt": 10}, "region": "EU"}, sort=[("createdAt", -1)]
    )
    assert p.equality == ("region", "status")
    assert p.range == ("total",)
    assert esr_keys(p) == [("region", 1), ("status", 1), ("createdAt", -1), ("total", 1)]
    assert ers_keys(p) == [("region", 1), ("status", 1), ("total", 1), ("createdAt", -1)]


def test_ers_only_with_sort_and_range() -> None:
    assert ers_keys(extract_predicates({"a": 1, "b": {"$gt": 1}})) is None
    assert ers_keys(extract_predicates({"a": 1}, sort=[("b", 1)])) is None


def test_and_is_flattened_and_or_is_unindexable() -> None:
    p = extract_predicates({"$and": [{"a": 1}, {"b": {"$lt": 3}}], "$or": [{"c": 1}]})
    assert p.equality == ("a",)
    assert p.range == ("b",)
    assert "$or" in p.unindexable


def test_equality_bounds_a_range_on_the_same_field() -> None:
    p = extract_predicates({"$and": [{"a": 1}, {"a": {"$gt": 0}}]})
    assert p.equality == ("a",) and p.range == ()


def test_sort_field_also_in_equality_appears_once() -> None:
    p = extract_predicates({"a": 1}, sort=[("a", 1), ("b", -1)])
    assert esr_keys(p) == [("a", 1), ("b", -1)]


def test_prefix_and_covers() -> None:
    assert is_prefix([("a", 1)], [("a", 1), ("b", 1)])
    assert not is_prefix([("a", 1)], [("a", 1)])
    assert not is_prefix([("a", -1)], [("a", 1), ("b", 1)])
    assert covers([("a", 1), ("b", -1)], [("a", 1)])
    assert covers([("a", 1), ("b", -1)], [("a", -1), ("b", 1)])
    assert not covers([("a", 1)], [("a", 1), ("b", 1)])
    assert not covers([("b", 1), ("a", 1)], [("a", 1)])


def _ix(name: str, key: list[tuple[str, object]], **kw: object) -> IndexInfo:
    return IndexInfo(name=name, key=key, **kw)  # type: ignore[arg-type]


def test_redundancy_eligibility() -> None:
    assert not eligible_for_redundancy(_ix("_id_", [("_id", 1)]))
    assert not eligible_for_redundancy(_ix("a_1", [("a", 1)], unique=True))
    assert not eligible_for_redundancy(_ix("a_1", [("a", 1)], partial=True))
    assert not eligible_for_redundancy(_ix("a_1", [("a", 1)], ttl=True))
    assert not eligible_for_redundancy(_ix("a_h", [("a", "hashed")]))
    assert eligible_for_redundancy(_ix("a_1", [("a", 1)]))


def test_redundant_prefix_pairs() -> None:
    a = _ix("a_1", [("a", 1)])
    ab = _ix("a_1_b_1", [("a", 1), ("b", 1)])
    hidden = _ix("c_1_d_1", [("c", 1), ("d", 1)], hidden=True)
    c = _ix("c_1", [("c", 1)])
    pairs = redundant_prefix_pairs([a, ab, hidden, c])
    assert [(x.name, y.name) for x, y in pairs] == [("a_1", "a_1_b_1")]


def test_names_and_formatting() -> None:
    keys = [("status", 1), ("createdAt", -1)]
    assert index_name(keys) == "status_1_createdAt_-1"
    assert format_keys(keys) == "{ status: 1, createdAt: -1 }"
