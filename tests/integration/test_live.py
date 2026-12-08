"""End-to-end tests against a live MongoDB (the lab, or the CI service containers).

Set DEPLOYLENS_TEST_URI (target) and DEPLOYLENS_TEST_SHADOW_URI (a different mongod).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from pymongo import MongoClient, monitoring

from deploylens.analysis.engine import analyze
from deploylens.collector.collect import CollectOptions, collect, connect
from deploylens.lab.runner import run_scenario
from deploylens.lab.scenarios import SCENARIOS, Scale
from deploylens.verify.apply import apply_changes, plan_changes
from deploylens.verify.shadow import SameServerError
from deploylens.verify.verifier import VerifyOptions, verify_all

URI = os.environ.get("DEPLOYLENS_TEST_URI")
SHADOW = os.environ.get("DEPLOYLENS_TEST_SHADOW_URI")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not (URI and SHADOW), reason="DEPLOYLENS_TEST_URI/SHADOW_URI not set"),
]

WRITE_COMMANDS = {
    "insert",
    "update",
    "delete",
    "findAndModify",
    "create",
    "createIndexes",
    "drop",
    "dropIndexes",
    "dropDatabase",
    "collMod",
    "renameCollection",
    "createUser",
    "planCacheClear",
}


class Recorder(monitoring.CommandListener):
    def __init__(self) -> None:
        self.commands: list[tuple[str, dict[str, Any]]] = []

    def started(self, event: monitoring.CommandStartedEvent) -> None:
        self.commands.append((event.command_name, dict(event.command)))

    def succeeded(self, event: monitoring.CommandSucceededEvent) -> None:
        pass

    def failed(self, event: monitoring.CommandFailedEvent) -> None:
        pass


@pytest.fixture(scope="module")
def s01() -> dict[str, Any]:
    assert URI
    client = connect(URI)
    run_scenario(client, "S01", Scale.small(), 7)
    return {"client": client}


def test_collect_never_writes(s01: dict[str, Any]) -> None:
    assert URI
    recorder = Recorder()
    client: MongoClient[dict[str, Any]] = MongoClient(
        URI, event_listeners=[recorder], appname="deploylens-test"
    )
    snap = collect(client, CollectOptions(databases=["dl_s01"], use_get_log=True))
    assert snap.operations
    names = {name for name, _ in recorder.commands}
    assert not names & WRITE_COMMANDS, names & WRITE_COMMANDS
    for name, cmd in recorder.commands:
        if name == "profile":
            assert cmd["profile"] == -1  # read the level, never change it


def test_scan_verify_and_target_untouched(s01: dict[str, Any], tmp_path: Path) -> None:
    assert URI and SHADOW
    target = s01["client"]
    before = sorted(i["name"] for i in target["dl_s01"]["orders"].list_indexes())
    scan = analyze(collect(target, CollectOptions(databases=["dl_s01"], use_get_log=False)))
    found = {(f.rule_id, f.ns.split(".", 1)[1]) for f in scan.findings}
    assert ("DL001", "orders") in found

    report = verify_all(target, connect(SHADOW), scan, VerifyOptions(rounds=4))
    verdicts = {r.rec_id: r for r in report.results}
    rec = next(r for r in scan.recommendations if r.keys == [("customerId", 1)])
    assert verdicts[rec.rec_id].verdict == "verified", verdicts[rec.rec_id].reason
    assert verdicts[rec.rec_id].comparisons[0].p95_change_pct < -50

    after = sorted(i["name"] for i in target["dl_s01"]["orders"].list_indexes())
    assert before == after, "verify must not change the target"
    shadow_names = [i["name"] for i in connect(SHADOW)["dl_s01"]["orders"].list_indexes()]
    assert not [n for n in shadow_names if n.startswith("deploylens_candidate")]

    # apply: dry run first, then for real, both audited without credentials
    planned, _ = plan_changes(scan, report, rec_ids=[rec.rec_id])
    log = tmp_path / "audit.jsonl"
    apply_changes(target, planned, log, confirm=lambda c: True, dry_run=True)
    assert sorted(i["name"] for i in target["dl_s01"]["orders"].list_indexes()) == before
    applied = apply_changes(target, planned, log, confirm=lambda c: c.ns == "dl_s01.orders")
    assert applied[0].ok
    assert "customerId_1" in [i["name"] for i in target["dl_s01"]["orders"].list_indexes()]
    records = [json.loads(line) for line in log.read_text().splitlines()]
    assert [r["dry_run"] for r in records] == [True, False]
    assert all("mongodb://" not in json.dumps(r) for r in records)
    target["dl_s01"]["orders"].drop_index("customerId_1")


def test_refuses_same_server(s01: dict[str, Any]) -> None:
    assert URI
    scan = analyze(collect(s01["client"], CollectOptions(databases=["dl_s01"], use_get_log=False)))
    with pytest.raises(SameServerError):
        verify_all(connect(URI), connect(URI), scan)


@pytest.mark.parametrize("sid", ["S02", "S09", "S12"])
def test_more_scenarios(sid: str) -> None:
    assert URI
    client = connect(URI)
    run_scenario(client, sid, Scale.small(), 11)
    scan = analyze(
        collect(client, CollectOptions(databases=[SCENARIOS[sid].database], use_get_log=False))
    )
    found = {(f.rule_id, f.ns.split(".", 1)[1]) for f in scan.findings}
    expected = {(e.rule_id, e.collection) for e in SCENARIOS[sid].expected}
    assert expected <= found
    assert not found - expected - set(SCENARIOS[sid].acceptable)
