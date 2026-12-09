"""Evaluation harness: held-out seeds, ground truth, precision/recall, verified share."""

from __future__ import annotations

import json
import statistics
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bson import json_util
from rich.console import Console
from rich.table import Table

from deploylens import __version__
from deploylens.analysis.engine import analyze
from deploylens.collector.collect import CollectOptions, collect, connect
from deploylens.evaluation import baseline as llm_baseline
from deploylens.evaluation.scoring import ScenarioScore, per_rule, score, score_keys, totals
from deploylens.lab.runner import run_scenario
from deploylens.lab.scenarios import SCENARIOS, Scale
from deploylens.models import ScanResult
from deploylens.report.explain import ChatClient, OpenAICompatibleClient
from deploylens.verify.verifier import VerifyOptions, verify_all

Progress = Callable[[str], None]


@dataclass
class EvalOptions:
    seeds: list[int] = field(default_factory=lambda: [101, 202, 303])
    scenarios: list[str] | None = None
    small: bool = False
    verify: bool = True
    rounds: int = 5
    baseline: bool = False
    llm_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen3.5:2b"


@dataclass
class VerifiedFix:
    sid: str
    seed: int
    rec_id: str
    kind: str
    verdict: str
    p95_change_pct: float | None


def _labels(scan: ScanResult) -> list[tuple[str, str]]:
    return sorted({(f.rule_id, f.ns.split(".", 1)[1]) for f in scan.findings})


def _rec_keys(scan: ScanResult) -> list[tuple[str, tuple[tuple[str, int], ...]]]:
    out = []
    for r in scan.recommendations:
        for keys in [r.keys, *r.alternatives] if r.keys else []:
            if keys:
                out.append((r.ns.split(".", 1)[1], tuple((k, int(d)) for k, d in keys)))
    return out


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.0f}%"


def run_evaluation(
    uri: str,
    shadow_uri: str,
    options: EvalOptions,
    out: Path,
    progress: Progress | None = None,
    console: Console | None = None,
) -> dict[str, Any]:
    say = progress or (lambda _m: None)
    console = console or Console()
    target = connect(uri)
    shadow = connect(shadow_uri) if options.verify else None
    scale = Scale.small() if options.small else Scale()
    sids = options.scenarios or list(SCENARIOS)

    ours: list[ScenarioScore] = []
    theirs: list[ScenarioScore] = []
    fixes: list[VerifiedFix] = []
    packs: list[dict[str, Any]] = []
    timings: dict[str, float] = {"scan_s": 0.0, "verify_s": 0.0, "baseline_s": 0.0}
    for seed in options.seeds:
        for sid in sids:
            scenario = SCENARIOS[sid]
            say(f"seed {seed} {sid}: seeding and replaying the workload")
            run_scenario(target, sid, scale, seed)
            t = time.perf_counter()
            snap = collect(target, CollectOptions(databases=[scenario.database], use_get_log=False))
            scan = analyze(snap)
            timings["scan_s"] += time.perf_counter() - t
            s = score(scenario, seed, _labels(scan))
            s.keys_correct, s.keys_expected = score_keys(scenario, _rec_keys(scan))
            ours.append(s)

            if shadow is not None:
                t = time.perf_counter()
                expected = {(e.rule_id, e.collection) for e in scenario.expected}
                rec_ids = {
                    rid
                    for f in scan.findings
                    if (f.rule_id, f.ns.split(".", 1)[1]) in expected
                    for rid in f.recommendation_ids
                }
                recs = [r for r in scan.recommendations if r.rec_id in rec_ids and r.verifiable]
                if recs:
                    say(f"seed {seed} {sid}: verifying {len(recs)} fix(es)")
                    report = verify_all(
                        target,
                        shadow,
                        scan,
                        VerifyOptions(rounds=options.rounds),
                        rec_ids=[r.rec_id for r in recs],
                    )
                    kinds = {r.rec_id: r.kind for r in recs}
                    for v in report.results:
                        change = None
                        if v.comparisons and kinds[v.rec_id] == "create_index":
                            change = statistics.median(c.p95_change_pct for c in v.comparisons)
                        fixes.append(
                            VerifiedFix(sid, seed, v.rec_id, kinds[v.rec_id], v.verdict, change)
                        )
                timings["verify_s"] += time.perf_counter() - t

            if options.baseline:
                # Save what the baseline model will read; the model runs only after every
                # measurement is done, so it never competes with MongoDB for CPU or RAM.
                packs.append(_baseline_pack(target, scenario.database, sid, seed))

    if packs:
        _write_packs(out / "baseline_packs", packs)
        theirs = run_baseline(packs, options, say, console)
        timings["baseline_s"] = sum(p.get("seconds", 0.0) for p in packs)

    results = _summarize(ours, theirs, fixes, timings, options)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    (out / "results.md").write_text(_markdown(results), encoding="utf-8")
    _print(results, console)
    console.print(f"Results → {out / 'results.json'}, {out / 'results.md'}")
    return results


def _baseline_pack(target: Any, database: str, sid: str, seed: int) -> dict[str, Any]:
    """What a person would paste into a chatbot: the slowest profiler entries, the index
    lists, and per collection its size and one example document."""
    db = target[database]
    profile = list(
        db["system.profile"]
        .find({"ns": {"$not": {"$regex": r"\.system\."}}}, {"command.documents": 0})
        .sort("millis", -1)
        .limit(300)
    )
    collections = [c for c in db.list_collection_names() if not c.startswith("system.")]
    indexes = {c: list(db[c].list_indexes()) for c in collections}
    stats: dict[str, Any] = {}
    for c in collections:
        row: dict[str, Any] = next(db[c].aggregate([{"$collStats": {"storageStats": {}}}]), {})
        storage = row.get("storageStats", {})
        sample = db[c].find_one({}, sort=[("$natural", -1)]) or {}
        stats[c] = {
            "count": storage.get("count"),
            "avgObjSize": storage.get("avgObjSize"),
            "example": json_util.dumps(sample)[:1500],
        }
    return {
        "sid": sid,
        "seed": seed,
        "profile": profile,
        "indexes": indexes,
        "collections": stats,
    }


def _write_packs(folder: Path, packs: list[dict[str, Any]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for p in packs:
        name = f"{p['sid']}_{p['seed']}.json"
        body = {k: p[k] for k in ("sid", "seed", "profile", "indexes", "collections")}
        (folder / name).write_text(json_util.dumps(body), encoding="utf-8")


def load_packs(folder: Path) -> list[dict[str, Any]]:
    return [
        dict(json_util.loads(path.read_text(encoding="utf-8")))
        for path in sorted(folder.glob("S*_*.json"))
    ]


def run_baseline(
    packs: list[dict[str, Any]],
    options: EvalOptions,
    say: Progress,
    console: Console,
    client: ChatClient | None = None,
) -> list[ScenarioScore]:
    """Ask the model about each saved pack. Runs after the lab work, or later on its own."""
    if client is None:
        llm = OpenAICompatibleClient(options.llm_url, options.llm_model, timeout=300)
        if not llm.available():
            console.print(f"[yellow]No LLM at {options.llm_url}; baseline skipped.[/]")
            return []
        client = llm
    scores: list[ScenarioScore] = []
    for p in packs:
        say(f"baseline: {options.llm_model} reads {p['sid']} seed {p['seed']}")
        t = time.perf_counter()
        try:
            predicted = llm_baseline.diagnose(
                client, p["profile"], p["indexes"], p.get("collections", {})
            )
        except Exception as exc:
            say(f"baseline error: {exc}")
            predicted = []
        p["seconds"] = time.perf_counter() - t
        scores.append(score(SCENARIOS[p["sid"]], int(p["seed"]), predicted))
    return scores


def run_baseline_only(
    packs_dir: Path, options: EvalOptions, out: Path, console: Console | None = None
) -> list[ScenarioScore]:
    """Replay saved packs through the model (for example on a laptop after a cloud run)."""
    console = console or Console()
    packs = [p for p in load_packs(packs_dir) if int(p["seed"]) in options.seeds]
    scores = run_baseline(packs, options, lambda m: console.print(f"[dim]· {m}[/]"), console)
    results_path = out / "results.json"
    if results_path.exists() and scores:
        results = json.loads(results_path.read_text(encoding="utf-8"))
        results["baseline"] = _block(scores) | {
            "model": options.llm_model,
            "seeds": sorted({int(p["seed"]) for p in packs}),
        }
        results["timings_s"]["baseline_s"] = round(sum(p.get("seconds", 0.0) for p in packs), 1)
        results_path.write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
        (out / "results.md").write_text(_markdown(results), encoding="utf-8")
        _print(results, console)
    return scores


def _block(scores: list[ScenarioScore]) -> dict[str, Any]:
    t = totals(scores)
    return {
        "precision": t.precision,
        "recall": t.recall,
        "tp": t.tp,
        "fp": t.fp,
        "fn": t.fn,
        "per_rule": {
            r: {"tp": m.tp, "fp": m.fp, "fn": m.fn, "precision": m.precision, "recall": m.recall}
            for r, m in per_rule(scores).items()
        },
        "false_positives_on_healthy": sum(len(s.fp) for s in scores if SCENARIOS[s.sid].healthy),
        "scenarios": [asdict(s) for s in scores],
    }


def _summarize(
    ours: list[ScenarioScore],
    theirs: list[ScenarioScore],
    fixes: list[VerifiedFix],
    timings: dict[str, float],
    options: EvalOptions,
) -> dict[str, Any]:
    verifiable = list(fixes)
    verified = [f for f in verifiable if f.verdict == "verified"]
    changes = [f.p95_change_pct for f in verified if f.p95_change_pct is not None]
    kc = sum(s.keys_correct for s in ours)
    ke = sum(s.keys_expected for s in ours)
    return {
        "tool_version": __version__,
        "finished_at": datetime.now(UTC).isoformat(),
        "seeds": options.seeds,
        "scale": "small" if options.small else "full",
        "deploylens": _block(ours),
        "index_keys_correct": {"correct": kc, "expected": ke},
        "verification": {
            "fixes": len(verifiable),
            "verified": len(verified),
            "verified_share": len(verified) / len(verifiable) if verifiable else None,
            "median_p95_change_pct_index_fixes": statistics.median(changes) if changes else None,
            "verdicts": [asdict(f) for f in fixes],
        },
        "baseline": _block(theirs) | {"model": options.llm_model} if theirs else None,
        "timings_s": {k: round(v, 1) for k, v in timings.items()},
    }


def _print(results: dict[str, Any], console: Console) -> None:
    table = Table(title=f"DeployLens evaluation · seeds {results['seeds']} · {results['scale']}")
    table.add_column("rule")
    table.add_column("TP", justify="right")
    table.add_column("FP", justify="right")
    table.add_column("FN", justify="right")
    table.add_column("precision", justify="right")
    table.add_column("recall", justify="right")
    for rule, m in results["deploylens"]["per_rule"].items():
        table.add_row(
            rule, str(m["tp"]), str(m["fp"]), str(m["fn"]), _pct(m["precision"]), _pct(m["recall"])
        )
    d = results["deploylens"]
    table.add_row(
        "[bold]all[/]",
        str(d["tp"]),
        str(d["fp"]),
        str(d["fn"]),
        f"[bold]{_pct(d['precision'])}[/]",
        f"[bold]{_pct(d['recall'])}[/]",
    )
    console.print(table)
    v = results["verification"]
    if v["fixes"]:
        med = v["median_p95_change_pct_index_fixes"]
        console.print(
            f"Verified fixes: {v['verified']}/{v['fixes']} ({_pct(v['verified_share'])}); "
            f"median P95 change of verified index fixes: "
            f"{'n/a' if med is None else f'{med:+.1f}%'}"
        )
    b = results.get("baseline")
    if b:
        console.print(
            f"LLM baseline ({b['model']}): precision {_pct(b['precision'])}, "
            f"recall {_pct(b['recall'])}"
        )


def _markdown(results: dict[str, Any]) -> str:
    d = results["deploylens"]
    lines = [
        f"# Evaluation results (DeployLens {results['tool_version']})",
        "",
        f"Seeds {results['seeds']}, scale {results['scale']}, finished {results['finished_at']}.",
        "",
        "| rule | TP | FP | FN | precision | recall |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for rule, m in d["per_rule"].items():
        lines.append(
            f"| {rule} | {m['tp']} | {m['fp']} | {m['fn']} | {_pct(m['precision'])} "
            f"| {_pct(m['recall'])} |"
        )
    lines.append(
        f"| **all** | {d['tp']} | {d['fp']} | {d['fn']} | **{_pct(d['precision'])}** "
        f"| **{_pct(d['recall'])}** |"
    )
    k = results["index_keys_correct"]
    lines += ["", f"Recommended index keys matching ground truth: {k['correct']}/{k['expected']}."]
    lines.append(f"False positives on healthy controls: {d['false_positives_on_healthy']}.")
    v = results["verification"]
    if v["fixes"]:
        med = v["median_p95_change_pct_index_fixes"]
        lines.append(
            f"Verified fixes: {v['verified']}/{v['fixes']} ({_pct(v['verified_share'])}); "
            f"median P95 change of verified index fixes: "
            f"{'n/a' if med is None else f'{med:+.1f}%'}."
        )
    b = results.get("baseline")
    if b:
        lines += [
            "",
            f"## Baseline: {b['model']} reading raw profiler entries"
            + (f" (seeds {b['seeds']})" if b.get("seeds") else ""),
            "",
            "| | precision | recall | TP | FP | FN |",
            "|---|---:|---:|---:|---:|---:|",
            f"| DeployLens | {_pct(d['precision'])} | {_pct(d['recall'])} | {d['tp']} | {d['fp']} "
            f"| {d['fn']} |",
            f"| LLM baseline | {_pct(b['precision'])} | {_pct(b['recall'])} | {b['tp']} "
            f"| {b['fp']} | {b['fn']} |",
        ]
    t = results["timings_s"]
    lines += [
        "",
        f"Time: scan {t['scan_s']} s, verify {t['verify_s']} s, baseline {t['baseline_s']} s.",
    ]
    return "\n".join(lines) + "\n"
