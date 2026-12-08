"""Apply verified recommendations to the target, with an audit trail.

Only two kinds are ever applied, both easy to undo:

* ``create_index`` builds the chosen index (undo: ``dropIndex``).
* ``hide_index`` hides an index with ``collMod`` (undo: unhide). DeployLens never
  drops an index: once it has stayed hidden for a while you drop it yourself.

By default only recommendations with a ``verified`` verdict are eligible. Every
attempt is appended to a JSONL audit log. The log never holds the connection
string, only the server's host name as the server reports it.
"""

from __future__ import annotations

import getpass
import json
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pymongo.errors import PyMongoError

from deploylens import __version__
from deploylens.analysis.esr import format_keys, index_name
from deploylens.models import Recommendation, ScanResult, VerificationReport
from deploylens.verify.shadow import Client, server_identity

APPLICABLE_KINDS = ("create_index", "hide_index")


@dataclass(frozen=True)
class PlannedChange:
    rec_id: str
    ns: str
    action: Literal["create_index", "hide_index"]
    keys: list[tuple[str, int]] | None
    index_name: str
    verdict: str
    description: str
    undo: str


@dataclass(frozen=True)
class Skipped:
    rec_id: str
    reason: str


@dataclass
class AppliedChange:
    change: PlannedChange
    ok: bool
    message: str


def plan_changes(
    scan: ScanResult,
    report: VerificationReport | None,
    rec_ids: Sequence[str] | None = None,
    force: bool = False,
) -> tuple[list[PlannedChange], list[Skipped]]:
    """Choose what to apply. Without ``force`` only verified recommendations qualify."""
    verdicts = {r.rec_id: r for r in report.results} if report else {}
    planned: list[PlannedChange] = []
    skipped: list[Skipped] = []
    for rec in scan.recommendations:
        if rec_ids and rec.rec_id not in rec_ids:
            continue
        if rec.kind not in APPLICABLE_KINDS:
            skipped.append(Skipped(rec.rec_id, f"{rec.kind} is advisory and never applied"))
            continue
        result = verdicts.get(rec.rec_id)
        verdict = result.verdict if result else "unverified"
        if verdict != "verified" and not force:
            skipped.append(Skipped(rec.rec_id, f"verdict is {verdict}; pass --force to apply"))
            continue
        keys = result.chosen_keys if result and result.chosen_keys else rec.keys
        planned.append(_planned(rec, keys, verdict))
    return planned, skipped


def _planned(
    rec: Recommendation, keys: list[tuple[str, int]] | None, verdict: str
) -> PlannedChange:
    db, coll = rec.ns.split(".", 1)
    if rec.kind == "create_index":
        assert keys is not None
        name = index_name(keys)
        return PlannedChange(
            rec_id=rec.rec_id,
            ns=rec.ns,
            action="create_index",
            keys=keys,
            index_name=name,
            verdict=verdict,
            description=f"create index {format_keys(keys)} on {rec.ns}",
            undo=f'db.getSiblingDB("{db}").{coll}.dropIndex("{name}")',
        )
    assert rec.index_name is not None
    return PlannedChange(
        rec_id=rec.rec_id,
        ns=rec.ns,
        action="hide_index",
        keys=None,
        index_name=rec.index_name,
        verdict=verdict,
        description=f"hide index {rec.index_name} on {rec.ns}",
        undo=f'db.getSiblingDB("{db}").{coll}.unhideIndex("{rec.index_name}")',
    )


def _execute(target: Client, change: PlannedChange) -> str:
    db_name, coll = change.ns.split(".", 1)
    db = target[db_name]
    if change.action == "create_index":
        assert change.keys is not None
        name = db[coll].create_index(change.keys, name=change.index_name)
        return f"created {name}"
    db.command("collMod", coll, index={"name": change.index_name, "hidden": True})
    return f"hid {change.index_name}"


def apply_changes(
    target: Client,
    changes: Sequence[PlannedChange],
    audit_log: Path,
    confirm: Callable[[PlannedChange], bool],
    dry_run: bool = False,
) -> list[AppliedChange]:
    """Apply each change that ``confirm`` accepts and append one audit record per attempt."""
    host, _pid = server_identity(target)
    user = _user()
    out: list[AppliedChange] = []
    audit_log.parent.mkdir(parents=True, exist_ok=True)
    for change in changes:
        if not confirm(change):
            result = AppliedChange(change, ok=False, message="not confirmed")
        elif dry_run:
            result = AppliedChange(change, ok=True, message="dry run: nothing changed")
        else:
            try:
                result = AppliedChange(change, ok=True, message=_execute(target, change))
            except PyMongoError as exc:
                result = AppliedChange(change, ok=False, message=f"MongoDB error: {exc}")
        out.append(result)
        _audit(audit_log, host, user, result, dry_run)
    return out


def _user() -> str:
    try:
        return getpass.getuser()
    except OSError:
        return "unknown"


def _audit(path: Path, host: str, user: str, result: AppliedChange, dry_run: bool) -> None:
    record: dict[str, Any] = {
        "ts": datetime.now(UTC).isoformat(),
        "tool": f"deploylens {__version__}",
        "user": user,
        "server": host,
        "dry_run": dry_run,
        "ok": result.ok,
        "message": result.message,
        **asdict(result.change),
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, default=str) + "\n")
