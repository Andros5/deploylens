"""Each recorded lab snapshot must produce exactly its ground truth (offline)."""

from __future__ import annotations

import pytest

from deploylens.lab.scenarios import SCENARIOS
from deploylens.models import ScanResult


@pytest.mark.parametrize("sid", sorted(SCENARIOS))
def test_expected_findings(scans: dict[str, ScanResult], sid: str) -> None:
    scenario = SCENARIOS[sid]
    scan = scans[sid]
    found = {(f.rule_id, f.ns.split(".", 1)[1]) for f in scan.findings}
    expected = {(e.rule_id, e.collection) for e in scenario.expected}
    assert expected <= found, f"missing {expected - found}"
    unexpected = found - expected - set(scenario.acceptable)
    assert not unexpected, f"false positives {unexpected}"


@pytest.mark.parametrize(
    "sid", sorted(s for s in SCENARIOS if any(e.keys for e in SCENARIOS[s].expected))
)
def test_expected_index_keys(scans: dict[str, ScanResult], sid: str) -> None:
    scan = scans[sid]
    recommended = {
        (r.ns.split(".", 1)[1], tuple(tuple(k) for k in r.keys))
        for r in scan.recommendations
        if r.keys
    }
    for e in SCENARIOS[sid].expected:
        if e.keys:
            assert (e.index_collection, tuple(e.keys)) in recommended


@pytest.mark.parametrize(
    "sid", sorted(s for s in SCENARIOS if any(e.index_name for e in SCENARIOS[s].expected))
)
def test_expected_index_names(scans: dict[str, ScanResult], sid: str) -> None:
    names = {f.index_name for f in scans[sid].findings}
    for e in SCENARIOS[sid].expected:
        if e.index_name:
            assert e.index_name in names


def test_healthy_controls_are_clean(scans: dict[str, ScanResult]) -> None:
    for sid, scenario in SCENARIOS.items():
        if scenario.healthy:
            assert scans[sid].findings == [], sid


def test_findings_are_ranked(scans: dict[str, ScanResult]) -> None:
    from deploylens.models import SEVERITY_ORDER

    for scan in scans.values():
        keys = [(-SEVERITY_ORDER[f.severity], -f.impact) for f in scan.findings]
        assert keys == sorted(keys)


def test_recommendation_links_resolve(scans: dict[str, ScanResult]) -> None:
    for scan in scans.values():
        ids = {r.rec_id for r in scan.recommendations}
        for f in scan.findings:
            assert set(f.recommendation_ids) <= ids
