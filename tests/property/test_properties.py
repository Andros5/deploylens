"""Invariants that must hold for any input."""

from __future__ import annotations

import string

from hypothesis import given, settings
from hypothesis import strategies as st

from deploylens.analysis.esr import ers_keys, esr_keys, extract_predicates
from deploylens.analysis.shapes import shape_of
from deploylens.analysis.stats import percentile
from deploylens.verify.stats import bootstrap_p95_change

fields = st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=6)
scalars = st.one_of(
    st.integers(-1000, 1000),
    st.text(max_size=8),
    st.text(max_size=4).map(lambda s: "$" + s),
    st.booleans(),
    st.none(),
)
range_ops = st.sampled_from(["$gt", "$gte", "$lt", "$lte", "$ne"])
predicate = st.one_of(scalars, st.builds(lambda op, v: {op: v}, range_ops, scalars))
filters = st.dictionaries(fields, predicate, max_size=6)
sorts = st.lists(st.tuples(fields, st.sampled_from([1, -1])), max_size=3, unique_by=lambda t: t[0])


def _relabel(value: object, seed: int) -> object:
    """Same structure, different literals."""
    if isinstance(value, dict):
        return {k: _relabel(v, seed) for k, v in value.items()}
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return value + seed
    if isinstance(value, str):
        return value + "x" * (seed % 3)
    return value


@given(filters, st.integers(1, 50))
def test_shape_ignores_literals(f: dict[str, object], seed: int) -> None:
    a = shape_of("db.c", "find", {"find": "c", "filter": f})
    b = shape_of("db.c", "find", {"find": "c", "filter": _relabel(f, seed)})
    assert a.shape_id == b.shape_id


@given(filters)
def test_shape_ignores_key_order(f: dict[str, object]) -> None:
    reordered = dict(reversed(list(f.items())))
    a = shape_of("db.c", "find", {"find": "c", "filter": f})
    b = shape_of("db.c", "find", {"find": "c", "filter": reordered})
    assert a.shape_id == b.shape_id


@given(filters, sorts)
def test_esr_order_and_uniqueness(f: dict[str, object], sort: list[tuple[str, int]]) -> None:
    p = extract_predicates(f, sort)
    keys = esr_keys(p)
    names = [k for k, _ in keys]
    assert len(names) == len(set(names))
    assert set(names) == set(p.equality) | set(p.range) | {s for s, _ in sort}
    # every equality field comes before every sort-only and range-only field
    eq_positions = [names.index(e) for e in p.equality]
    others = [i for i, n in enumerate(names) if n not in p.equality]
    if eq_positions and others:
        assert max(eq_positions) < min(others)
    # sort fields keep their relative order
    sort_only = [s for s, _ in sort if s not in p.equality]
    assert [n for n in names if n in sort_only] == sort_only
    alt = ers_keys(p)
    if alt is not None:
        assert sorted(alt) == sorted(keys)


@given(st.lists(st.floats(0, 1e6, allow_nan=False), min_size=1, max_size=200), st.floats(0.1, 100))
def test_percentile_is_an_observed_value_and_monotonic(values: list[float], q: float) -> None:
    p = percentile(values, q)
    assert p in values
    assert percentile(values, 100) == max(values)
    assert percentile(values, q) <= percentile(values, min(100.0, q + 10))


@settings(max_examples=30, deadline=None)
@given(st.lists(st.floats(0.1, 100, allow_nan=False), min_size=5, max_size=40))
def test_bootstrap_ci_contains_point(values: list[float]) -> None:
    after = [v * 0.5 for v in values]
    ch = bootstrap_p95_change(values, after, iterations=300)
    assert ch.ci_low_pct <= ch.point_pct + 1e-9
    assert ch.point_pct <= ch.ci_high_pct + 1e-9
