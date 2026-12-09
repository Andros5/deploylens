"""Pure parts of the external-dataset evaluation."""

from __future__ import annotations

from deploylens.evaluation.external import candidate_keys, good_fix, label, score
from deploylens.evaluation.external_workload import TEMPLATES, as_read, schedule


def test_candidate_keys_are_ordered_subsets() -> None:
    keys = candidate_keys([("a", 1), ("b", -1), ("c", 1)])
    assert len(keys) == 3 + 6 + 6
    assert (("b", -1), ("a", 1)) in keys
    assert len(candidate_keys([("a", 1)] * 1)) == 1


def test_label_needs_both_bars() -> None:
    assert label(10.0, 1.0)
    assert not label(1.5, 0.6)  # 2.5x but saves under 1 ms
    assert not label(10.0, 6.0)  # saves 4 ms but under 2x
    assert not label(10.0, None)


def test_score_and_good_fix() -> None:
    rows = [
        {"truth": True, "detected": True},
        {"truth": True, "detected": False},
        {"truth": False, "detected": True},
        {"truth": False, "detected": False},
    ]
    s = score(rows)
    assert (s["tp"], s["fn"], s["fp"], s["tn"]) == (1, 1, 1, 1)
    row = {"truth": True, "oracle": {"best_ms": 1.0, "deploylens_indexes": [{"ms": 1.2}]}}
    assert good_fix(row)
    row["oracle"]["deploylens_indexes"] = [{"ms": 3.0}]
    assert not good_fix(row)


def test_templates_are_sourced_and_scheduled() -> None:
    assert len({t.tid for t in TEMPLATES}) == len(TEMPLATES)
    assert all(t.source.startswith("https://") for t in TEMPLATES)
    order = schedule(1000, seed=1)
    assert set(order) == {t.tid for t in TEMPLATES}
    assert order == schedule(1000, seed=1)


def test_writes_are_measured_by_their_filter() -> None:
    assert as_read({"op": "update", "filter": {"a": 1}, "update": {}}) == {
        "op": "find",
        "filter": {"a": 1},
        "limit": 1,
    }
    assert as_read({"op": "insert", "doc": {}}) is None


def test_same_index_as_the_oracle_is_a_good_fix() -> None:
    keys = [["year", 1]]
    row = {
        "truth": True,
        "oracle": {
            "best_ms": 5.5,
            "best": {"keys": keys},
            "deploylens_indexes": [{"keys": keys, "ms": 7.0}],
        },
    }
    assert good_fix(row)
