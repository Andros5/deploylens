"""Verify recommendations by measuring them on a shadow copy.

For an index to create, every candidate key order (ESR, and ERS when it
differs) is built once as a *hidden* index. Hidden indexes are maintained but
ignored by the query planner, so switching between "before" and "after" is a
metadata change (`collMod`), not a rebuild. For an index to remove, "after" is
the same index hidden.

States are measured in interleaved rounds (A B, B A, A B, ...) so slow drift
of the machine affects both sides equally. Each round replays the captured
samples of every affected query shape.
"""

from __future__ import annotations

import contextlib
import platform
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pymongo.errors import OperationFailure, PyMongoError

from deploylens import __version__
from deploylens.analysis.esr import format_keys, index_name
from deploylens.analysis.stats import percentile
from deploylens.models import (
    Measurement,
    Recommendation,
    ScanResult,
    ShapeComparison,
    ShapeStats,
    VerificationReport,
    VerificationResult,
)
from deploylens.verify import stats as vstats
from deploylens.verify.replay import explain, replay_commands, run_timed
from deploylens.verify.shadow import Client, copy_collection, ensure_distinct

Progress = Callable[[str], None]


@dataclass
class VerifyOptions:
    rounds: int = 10
    samples_per_shape: int = 5
    warmup: int = 1
    max_docs: int = 500_000
    min_effect_pct: float = 10.0
    max_regression_pct: float = 10.0
    allow_same_server: bool = False
    seed: int = 7


@dataclass
class _State:
    label: str
    visible: list[str]  # index names visible in this state
    keys: list[tuple[str, int]] | None = None
    latencies: dict[str, list[float]] = field(default_factory=dict)


def _set_visibility(db: Any, coll: str, managed: Sequence[str], visible: Sequence[str]) -> None:
    for name in managed:
        db.command("collMod", coll, index={"name": name, "hidden": name not in visible})
    with contextlib.suppress(OperationFailure):
        db.command("planCacheClear", coll)


def _measure(
    shadow: Client,
    rec_db: str,
    rec_coll: str,
    managed: list[str],
    states: list[_State],
    shapes: list[ShapeStats],
    options: VerifyOptions,
) -> None:
    commands = {s.shape.shape_id: replay_commands(s, options.samples_per_shape) for s in shapes}
    for state in states:
        state.latencies = {sid: [] for sid in commands}

    def run_state(state: _State, record: bool) -> None:
        _set_visibility(shadow[rec_db], rec_coll, managed, state.visible)
        for shape in shapes:
            db = shadow[shape.shape.ns.split(".", 1)[0]]
            for cmd in commands[shape.shape.shape_id]:
                ms = run_timed(db, cmd)
                if record:
                    state.latencies[shape.shape.shape_id].append(ms)

    for _ in range(options.warmup):
        for state in states:
            run_state(state, record=False)
    for r in range(options.rounds):
        order = states if r % 2 == 0 else list(reversed(states))
        for state in order:
            run_state(state, record=True)


def _measurement(
    shadow: Client,
    rec_db: str,
    rec_coll: str,
    managed: list[str],
    state: _State,
    shape: ShapeStats,
    options: VerifyOptions,
) -> Measurement:
    _set_visibility(shadow[rec_db], rec_coll, managed, state.visible)
    lat = state.latencies.get(shape.shape.shape_id, [])
    cmds = replay_commands(shape, 1)
    summary = None
    if cmds:
        summary = explain(shadow[shape.shape.ns.split(".", 1)[0]], shape.shape.shape_id, cmds[0])
    return Measurement(
        label=state.label,
        runs=len(lat),
        p50_ms=round(percentile(lat, 50), 3) if lat else 0.0,
        p95_ms=round(percentile(lat, 95), 3) if lat else 0.0,
        docs_examined=summary.docs_examined if summary else 0,
        keys_examined=summary.keys_examined if summary else 0,
        plan=summary.winning_plan if summary else "UNKNOWN",
        has_sort_stage=bool(summary and any(s == "SORT" for s in summary.stages)),
    )


def _read_shapes_on(scan: ScanResult, ns: str) -> list[ShapeStats]:
    return [s for s in scan.shapes if s.shape.ns == ns and s.samples]


def _namespaces(rec: Recommendation, shapes: list[ShapeStats]) -> list[str]:
    names = {rec.ns}
    names.update(s.shape.ns for s in shapes)
    return sorted(names)


def verify_recommendation(
    target: Client,
    shadow: Client,
    scan: ScanResult,
    rec: Recommendation,
    options: VerifyOptions,
    copied: dict[str, int],
    progress: Progress | None = None,
) -> VerificationResult:
    say = progress or (lambda _msg: None)
    base = VerificationResult(
        rec_id=rec.rec_id,
        verdict="not_verifiable",
        reason="",
        server_version=scan.server.version,
        machine=f"{platform.system()} {platform.machine()}",
    )
    if not rec.verifiable:
        base.reason = (
            "Advisory recommendation (schema, query rewrite or shard key): not replayable."
        )
        return base

    by_id = {s.shape.shape_id: s for s in scan.shapes}
    if rec.kind == "create_index":
        shapes = [by_id[sid] for sid in rec.shape_ids if sid in by_id and by_id[sid].samples]
    else:
        shapes = _read_shapes_on(scan, rec.ns)
    if rec.kind == "create_index" and not shapes:
        base.reason = "No captured samples to replay (snapshot was redacted or empty)."
        return base

    for ns in _namespaces(rec, shapes):
        if ns not in copied:
            say(f"copying {ns} to the shadow")
            report = copy_collection(target, shadow, ns, options.max_docs)
            copied[ns] = report.docs
    base.shadow_docs = copied.get(rec.ns, 0)

    db_name, coll_name = rec.ns.split(".", 1)
    sdb = shadow[db_name]
    created: list[str] = []
    try:
        if rec.kind == "create_index":
            assert rec.keys is not None
            states = [_State("before", visible=[])]
            existing = {tuple(spec["key"].items()) for spec in sdb[coll_name].list_indexes()}
            for i, keys in enumerate([rec.keys, *rec.alternatives]):
                if tuple(keys) in existing:
                    continue
                name = f"deploylens_candidate_{i}_{index_name(keys)}"[:120]
                sdb[coll_name].create_index(keys, name=name, hidden=True)
                created.append(name)
                states.append(_State(f"after {format_keys(keys)}", visible=[name], keys=keys))
            managed = list(created)
            if len(states) == 1:
                base.verdict = "not_improved"
                base.reason = "An index with these keys already exists on the target."
                return base
        elif rec.kind == "hide_index":
            assert rec.index_name is not None
            managed = [rec.index_name]
            states = [
                _State("before", visible=[rec.index_name]),
                _State(f"after hiding {rec.index_name}", visible=[]),
            ]
            if not shapes:
                base.verdict = "verified"
                base.reason = (
                    f"No captured read on {rec.ns} could use {rec.index_name}; hiding it changes "
                    "no observed query."
                )
                base.finished_at = datetime.now(UTC)
                return base
        else:
            base.reason = f"Unsupported kind {rec.kind}."
            return base

        say(f"replaying {len(shapes)} shape(s) x {len(states)} state(s) x {options.rounds} rounds")
        _measure(shadow, db_name, coll_name, managed, states, shapes, options)

        before = states[0]
        best: tuple[float, _State, list[ShapeComparison]] | None = None
        for state in states[1:]:
            comparisons: list[ShapeComparison] = []
            for shape in shapes:
                sid = shape.shape.shape_id
                change = vstats.bootstrap_p95_change(
                    before.latencies[sid], state.latencies[sid], seed=options.seed
                )
                comparisons.append(
                    ShapeComparison(
                        shape_id=sid,
                        before=_measurement(
                            shadow, db_name, coll_name, managed, before, shape, options
                        ),
                        after=_measurement(
                            shadow, db_name, coll_name, managed, state, shape, options
                        ),
                        p95_change_pct=change.point_pct,
                        ci95_low_pct=change.ci_low_pct,
                        ci95_high_pct=change.ci_high_pct,
                    )
                )
            score = sum(c.p95_change_pct for c in comparisons) / max(len(comparisons), 1)
            if best is None or score < best[0]:
                best = (score, state, comparisons)
        assert best is not None
        _, chosen, comparisons = best
        base.comparisons = comparisons
        base.candidates_tried = len(states) - 1
        changes = [
            vstats.Change(c.p95_change_pct, c.ci95_low_pct, c.ci95_high_pct) for c in comparisons
        ]
        if rec.kind == "create_index":
            base.chosen_keys = chosen.keys
            if all(vstats.improved(ch, options.min_effect_pct) for ch in changes):
                base.verdict = "verified"
                base.reason = (
                    f"{chosen.label}: P95 changed by "
                    + ", ".join(f"{c.p95_change_pct:+.1f}%" for c in comparisons)
                    + " with the whole 95% interval below zero."
                )
            elif any(vstats.regressed(ch, options.max_regression_pct) for ch in changes) or all(
                vstats.clearly_not_improved(ch, options.min_effect_pct) for ch in changes
            ):
                base.verdict = "not_improved"
                base.reason = (
                    f"No candidate improved P95 by {options.min_effect_pct:.0f}% or more "
                    "on every affected query."
                )
            else:
                base.verdict = "inconclusive"
                base.reason = "The measured difference is within the noise of this machine."
        else:
            same_plan = all(
                c.before.plan == c.after.plan
                and c.before.docs_examined == c.after.docs_examined
                and c.before.keys_examined == c.after.keys_examined
                for c in comparisons
            )
            if same_plan:
                base.verdict = "verified"
                base.reason = (
                    f"No observed query uses {rec.index_name}: with it hidden every affected "
                    "query keeps the same winning plan and examines the same keys and documents."
                )
            elif all(vstats.harmless(ch, options.max_regression_pct) for ch in changes):
                base.verdict = "verified"
                base.reason = (
                    f"Hiding {rec.index_name} slowed no observed query by "
                    f"{options.max_regression_pct:.0f}% or more (95% interval)."
                )
            elif any(vstats.regressed(ch, options.max_regression_pct) for ch in changes):
                base.verdict = "not_improved"
                base.reason = f"Hiding {rec.index_name} makes at least one query slower."
            else:
                base.verdict = "inconclusive"
                base.reason = "The measured difference is within the noise of this machine."
        base.finished_at = datetime.now(UTC)
        return base
    except PyMongoError as exc:
        base.verdict = "error"
        base.reason = f"MongoDB error during verification: {exc}"
        return base
    finally:
        try:
            for name in created:
                sdb[coll_name].drop_index(name)
            if rec.kind == "hide_index" and rec.index_name:
                _set_visibility(sdb, coll_name, [rec.index_name], [rec.index_name])
        except PyMongoError:
            pass


def verify_all(
    target: Client,
    shadow: Client,
    scan: ScanResult,
    options: VerifyOptions | None = None,
    rec_ids: Sequence[str] | None = None,
    progress: Progress | None = None,
) -> VerificationReport:
    options = options or VerifyOptions()
    if not options.allow_same_server:
        ensure_distinct(target, shadow)
    copied: dict[str, int] = {}
    results: list[VerificationResult] = []
    for rec in scan.recommendations:
        if rec_ids and rec.rec_id not in rec_ids:
            continue
        if progress:
            progress(f"{rec.rec_id}: {rec.title}")
        results.append(verify_recommendation(target, shadow, scan, rec, options, copied, progress))
    settings: dict[str, Any] = {
        "rounds": options.rounds,
        "samples_per_shape": options.samples_per_shape,
        "warmup": options.warmup,
        "min_effect_pct": options.min_effect_pct,
        "max_regression_pct": options.max_regression_pct,
        "max_docs": options.max_docs,
        "copied_docs": copied,
    }
    return VerificationReport(tool_version=__version__, results=results, settings=settings)
