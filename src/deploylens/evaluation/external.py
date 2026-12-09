"""Evaluation on data and queries that DeployLens's author did not design.

Data: MongoDB's public sample datasets (the archive Atlas loads with "Load Sample
Data"), restored into a throwaway mongod. Queries: `external_workload.TEMPLATES`, taken
from MongoDB's own code for those datasets.

Ground truth does not come from DeployLens. For every template, an oracle measures the
query as found, then builds every index that can be made from the fields the query
filters, sorts or joins on (each ordered subset of up to three fields), measures each,
and keeps the fastest. A template is a real indexing problem when its best index makes
it at least 2x faster and saves at least 1 ms per execution. These two numbers were
fixed before DeployLens was run on this data.

DeployLens is scored against that label: a hit is a performance finding on the
template's query shape, a miss is a real problem with no finding, a false positive is a
finding on a template whose best index does not pass the bar. The oracle also measures
the index DeployLens recommended, so its quality is compared with the best one found.

This module writes to the target (workload writes, profiler, temporary indexes). It
refuses any host that is not local unless `allow_remote` is set.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import random
import statistics
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bson import json_util
from pymongo import MongoClient
from pymongo.errors import OperationFailure

from deploylens import __version__
from deploylens.analysis.engine import analyze
from deploylens.analysis.shapes import shape_of_operation
from deploylens.collector.collect import CollectOptions, collect, connect
from deploylens.collector.ops import from_profiler
from deploylens.evaluation.external_workload import (
    BY_ID,
    DATABASES,
    TEMPLATES,
    Template,
    as_read,
    execute,
    load_params,
    schedule,
)
from deploylens.models import ScanResult, VerificationReport
from deploylens.verify.verifier import VerifyOptions, verify_all

Progress = Callable[[str], None]
Keys = tuple[tuple[str, int], ...]

PERF_RULES = frozenset({"DL001", "DL002", "DL003", "DL006", "DL007"})
MIN_SPEEDUP = 2.0
MIN_SAVED_MS = 1.0
PROFILE_BYTES = 64 * 1024 * 1024


@dataclass
class ExternalOptions:
    n_ops: int = 3000
    seed: int = 2026
    slowms: int = 0
    rounds: int = 5
    oracle_runs: int = 15
    verify: bool = True
    allow_remote: bool = False


# ------------------------------------------------------------------- helpers


def _is_local(client: MongoClient[Any]) -> bool:
    host = (client.address or ("", 0))[0]
    return host in ("localhost", "127.0.0.1", "::1")


def _coll(ns: str) -> tuple[str, str]:
    db, coll = ns.split(".", 1)
    return db, coll


def candidate_keys(fields: list[tuple[str, int]], max_len: int = 3) -> list[Keys]:
    """Every ordered subset of the fields, length 1..max_len, directions as given."""
    out: list[Keys] = []
    for n in range(1, min(max_len, len(fields)) + 1):
        out.extend(tuple(p) for p in itertools.permutations(fields, n))
    return out


def label(base_ms: float, best_ms: float | None) -> bool:
    """Ground truth: a real indexing problem when the best index passes both bars."""
    if best_ms is None or best_ms <= 0:
        return False
    return base_ms / best_ms >= MIN_SPEEDUP and base_ms - best_ms >= MIN_SAVED_MS


def score(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(1 for r in rows if r["truth"] and r["detected"])
    fn = sum(1 for r in rows if r["truth"] and not r["detected"])
    fp = sum(1 for r in rows if not r["truth"] and r["detected"])
    tn = sum(1 for r in rows if not r["truth"] and not r["detected"])
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
    }


# ------------------------------------------------------------------ workload


def _enable_profiler(client: MongoClient[Any], slowms: int) -> None:
    for name in DATABASES:
        db = client[name]
        db.command("profile", 0)
        if "system.profile" in db.list_collection_names():
            db.drop_collection("system.profile")
        db.create_collection("system.profile", capped=True, size=PROFILE_BYTES)
        db.command("profile", 1, slowms=slowms)


def run_workload(
    client: MongoClient[Any], params: dict[str, list[Any]], options: ExternalOptions
) -> dict[str, int]:
    rng = random.Random(options.seed)
    posted: list[tuple[Any, str]] = []
    counts: Counter[str] = Counter()
    _enable_profiler(client, options.slowms)
    for tid in schedule(options.n_ops, options.seed):
        t = BY_ID[tid]
        op = t.build(rng, params)
        if op["op"] in ("insert", "update_comment", "delete_comment"):
            op["posted"] = posted
        db, coll = _coll(t.ns)
        execute(client[db], coll, op, comment=tid)
        counts[tid] += 1
    for name in DATABASES:
        client[name].command("profile", 0)
    return dict(counts)


def map_shapes(client: MongoClient[Any]) -> dict[str, set[str]]:
    """Template id -> DeployLens shape ids, from the comment each operation carried."""
    out: dict[str, set[str]] = defaultdict(set)
    for name in DATABASES:
        for doc in client[name]["system.profile"].find({"command.comment": {"$exists": True}}):
            tid = doc["command"].get("comment")
            op = from_profiler(doc)
            if op is None or tid not in BY_ID:
                continue
            out[tid].add(shape_of_operation(op).shape_id)
    return dict(out)


# ------------------------------------------------------------------- oracle


def _timed(client: MongoClient[Any], ns: str, op: dict[str, Any]) -> float:
    db, coll = _coll(ns)
    start = time.perf_counter()
    execute(client[db], coll, op)
    return (time.perf_counter() - start) * 1000


def _median_ms(client: MongoClient[Any], ns: str, ops: list[dict[str, Any]]) -> float:
    for op in ops[:2]:
        _timed(client, ns, op)  # warm the cache and the plan cache
    return statistics.median(_timed(client, ns, op) for op in ops)


def _clear_plans(client: MongoClient[Any], namespaces: list[str]) -> None:
    for ns in namespaces:
        db, coll = _coll(ns)
        with contextlib.suppress(OperationFailure):
            client[db].command("planCacheClear", coll)


def _with_index(
    client: MongoClient[Any], index_ns: str, keys: Keys, measure: Callable[[], float]
) -> float | None:
    db, coll = _coll(index_ns)
    name = "oracle_" + "_".join(f"{k}_{d}" for k, d in keys).replace(".", "-")
    try:
        client[db][coll].create_index(list(keys), name=name)
    except OperationFailure:
        return None  # an equivalent index already exists
    try:
        _clear_plans(client, [index_ns])
        return measure()
    finally:
        client[db][coll].drop_index(name)
        _clear_plans(client, [index_ns])


def _plan(client: MongoClient[Any], ns: str, op: dict[str, Any]) -> dict[str, Any]:
    """Winning plan stages and examined counts, from explain, for the record."""
    db, coll = _coll(ns)
    kind = op["op"]
    if kind in ("find", "find_one"):
        cmd: dict[str, Any] = {"find": coll, "filter": op.get("filter", {})}
        if op.get("sort"):
            cmd["sort"] = dict(op["sort"])
        if op.get("projection"):
            cmd["projection"] = op["projection"]
        if kind == "find_one" or op.get("limit"):
            cmd["limit"] = 1 if kind == "find_one" else op["limit"]
    elif kind == "count":
        cmd = {"count": coll, "query": op["filter"]}
    elif kind == "aggregate":
        cmd = {"aggregate": coll, "pipeline": op["pipeline"], "cursor": {}}
    else:
        return {}
    try:
        res = client[db].command("explain", cmd, verbosity="executionStats")
    except OperationFailure as exc:
        return {"error": str(exc)[:200]}
    text = json.dumps(json_util.loads(json_util.dumps(res)), default=str)
    stages = sorted(
        {s for s in ("COLLSCAN", "IXSCAN", "SORT", "TEXT_MATCH", "EQ_LOOKUP") if s in text}
    )
    stats = res.get("executionStats") or {}
    if not stats and res.get("stages"):
        stats = (res["stages"][0].get("$cursor") or {}).get("executionStats", {})
    return {
        "stages": stages,
        "docs_examined": stats.get("totalDocsExamined"),
        "keys_examined": stats.get("totalKeysExamined"),
        "n_returned": stats.get("nReturned"),
    }


def oracle(
    client: MongoClient[Any],
    t: Template,
    params: dict[str, list[Any]],
    runs: int,
    extra: list[tuple[str, Keys]] | None = None,
) -> dict[str, Any]:
    rng = random.Random(f"oracle-{t.tid}")
    ops = [r for r in (as_read(t.build(rng, params)) for _ in range(runs)) if r is not None]
    if not ops:
        return {"measured": False}
    namespaces = sorted({t.ns, *t.fields})

    def measure() -> float:
        return _median_ms(client, t.ns, ops)

    _clear_plans(client, namespaces)
    base_a = measure()
    plan = _plan(client, t.ns, ops[0])
    tried: list[dict[str, Any]] = []
    for index_ns, fields in t.fields.items():
        for keys in candidate_keys(fields):
            ms = _with_index(client, index_ns, keys, measure)
            if ms is not None:
                tried.append({"ns": index_ns, "keys": [list(k) for k in keys], "ms": ms})
    measured_extra: list[dict[str, Any]] = []
    for index_ns, keys in extra or []:
        ms = _with_index(client, index_ns, keys, measure)
        measured_extra.append(
            {"ns": index_ns, "keys": [list(k) for k in keys], "ms": ms, "exists": ms is None}
        )
    base_b = measure()
    base = (base_a + base_b) / 2
    best = min(tried, key=lambda c: c["ms"]) if tried else None
    return {
        "measured": True,
        "base_ms": round(base, 3),
        "base_ms_runs": [round(base_a, 3), round(base_b, 3)],
        "plan": plan,
        "candidates": len(tried),
        "best": best,
        "best_ms": round(best["ms"], 3) if best else None,
        "speedup": round(base / best["ms"], 2) if best and best["ms"] > 0 else None,
        "truth": label(base, best["ms"] if best else None),
        "deploylens_indexes": measured_extra,
    }


# --------------------------------------------------------------- independent facts


def index_usage(client: MongoClient[Any]) -> list[dict[str, Any]]:
    rows = []
    for name in DATABASES:
        db = client[name]
        for coll in sorted(db.list_collection_names(filter={"type": "collection"})):
            if coll.startswith("system."):
                continue
            for s in db[coll].aggregate([{"$indexStats": {}}]):
                rows.append(
                    {
                        "ns": f"{name}.{coll}",
                        "index": s["name"],
                        "key": list(s["key"].items()),
                        "ops": int(s["accesses"]["ops"]),
                    }
                )
    return rows


def schema_facts(client: MongoClient[Any]) -> list[dict[str, Any]]:
    """Whole-collection document sizes and top-level array lengths (no sampling)."""
    rows = []
    for name in DATABASES:
        db = client[name]
        for coll in sorted(db.list_collection_names(filter={"type": "collection"})):
            if coll.startswith("system."):
                continue
            sizes: list[int] = []
            arrays: dict[str, int] = {}
            for doc in db[coll].aggregate(
                [{"$project": {"_s": {"$bsonSize": "$$ROOT"}, "_a": {"$objectToArray": "$$ROOT"}}}]
            ):
                sizes.append(int(doc["_s"]))
                for kv in doc["_a"]:
                    if isinstance(kv["v"], list):
                        arrays[kv["k"]] = max(arrays.get(kv["k"], 0), len(kv["v"]))
            if not sizes:
                continue
            sizes.sort()
            rows.append(
                {
                    "ns": f"{name}.{coll}",
                    "docs": len(sizes),
                    "avg_bytes": round(statistics.fmean(sizes)),
                    "p95_bytes": sizes[int(0.95 * (len(sizes) - 1))],
                    "max_bytes": sizes[-1],
                    "max_array": max(arrays.items(), key=lambda kv: kv[1]) if arrays else None,
                }
            )
    return rows


# ---------------------------------------------------------------------- run


def deploylens_columns(
    shape_ids: list[str], scan: ScanResult, ver: VerificationReport | None
) -> dict[str, Any]:
    """What DeployLens said about one template's shapes."""
    verdicts = {r.rec_id: r for r in (ver.results if ver else [])}
    findings = [f for f in scan.findings if f.shape_id in set(shape_ids)]
    perf = [f for f in findings if f.rule_id in PERF_RULES]
    rec_ids = sorted({r for f in perf for r in f.recommendation_ids})
    index_keys: list[tuple[str, Keys]] = []
    for rec in scan.recommendations:
        if rec.rec_id in rec_ids and rec.kind == "create_index" and rec.keys:
            v = verdicts.get(rec.rec_id)
            keys = (v.chosen_keys if v and v.chosen_keys else None) or rec.keys
            index_keys.append((rec.ns, tuple((k, int(d)) for k, d in keys)))
    return {
        "rules": sorted({f.rule_id for f in perf}),
        "other_rules": sorted({f.rule_id for f in findings if f.rule_id not in PERF_RULES}),
        "detected": bool(perf),
        "recommendations": [
            {
                "rec_id": r,
                "verdict": verdicts[r].verdict if r in verdicts else None,
                "p95_change_pct": (
                    verdicts[r].comparisons[0].p95_change_pct
                    if r in verdicts and verdicts[r].comparisons
                    else None
                ),
            }
            for r in rec_ids
        ],
        "index_keys": index_keys,
    }


def good_fix(row: dict[str, Any]) -> bool:
    """DeployLens's index is within 25% (or 0.5 ms) of the best index the oracle found."""
    o = row["oracle"]
    best = o.get("best_ms")
    if not row["truth"] or best is None:
        return False
    best_keys = (o.get("best") or {}).get("keys")
    for ix in o.get("deploylens_indexes") or []:
        if best_keys and ix.get("keys") == best_keys:
            return True  # the same index: a different timing is only noise
        ms = ix.get("ms")
        if ms is not None and ms <= max(1.25 * best, best + 0.5):
            return True
    return False


def finish(results: dict[str, Any], scan: ScanResult, ver: VerificationReport | None) -> None:
    """Score the rows and list the findings that are not tied to a template."""
    rows = results["templates"]
    for row in rows:
        row["good_fix"] = good_fix(row)
    measured = [r for r in rows if r["oracle"].get("measured")]
    results["score"] = score(measured)
    results["score"]["detected_with_good_fix"] = sum(
        1 for r in measured if r["truth"] and r["detected"] and r["good_fix"]
    )
    mapped = {s for r in rows for s in r["shapes"]}
    results["unmapped_findings"] = [
        {"rule": f.rule_id, "ns": f.ns, "title": f.title}
        for f in scan.findings
        if f.rule_id in PERF_RULES and f.shape_id not in mapped
    ]
    results["collection_findings"] = [
        {"rule": f.rule_id, "ns": f.ns, "index": f.index_name, "summary": f.summary}
        for f in scan.findings
        if f.shape_id is None
    ]
    results["verdicts"] = dict(Counter(r.verdict for r in (ver.results if ver else [])))
    results["analyzed_by"] = scan.tool_version


def write(results: dict[str, Any], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    (out / "results.md").write_text(markdown(results), encoding="utf-8")


def rescore(results_path: Path, scan_path: Path, out: Path) -> dict[str, Any]:
    """Score another analysis of the same snapshot (for example an older DeployLens
    version) against the ground truth already measured. Its own recommendations are
    not measured again, so `good_fix` only counts indexes the oracle has seen. A
    verification.json next to the scan is used when there is one."""
    results: dict[str, Any] = json.loads(results_path.read_text(encoding="utf-8"))
    scan = ScanResult.model_validate_json(scan_path.read_text(encoding="utf-8"))
    ver_path = scan_path.parent / "verification.json"
    ver = (
        VerificationReport.model_validate_json(ver_path.read_text(encoding="utf-8"))
        if ver_path.exists()
        else None
    )
    for row in results["templates"]:
        cols = deploylens_columns(row["shapes"], scan, ver)
        keys = {(ns, tuple(map(tuple, k))) for ns, k in cols.pop("index_keys")}
        row.update(cols)
        row["oracle"]["deploylens_indexes"] = [
            ix
            for ix in row["oracle"].get("deploylens_indexes") or []
            if (ix["ns"], tuple(map(tuple, ix["keys"]))) in keys
        ]
    finish(results, scan, ver)
    write(results, out)
    return results


def run_external(
    uri: str,
    shadow_uri: str,
    options: ExternalOptions,
    out: Path,
    progress: Progress | None = None,
) -> dict[str, Any]:
    say = progress or (lambda _m: None)
    client = connect(uri)
    client.admin.command("ping")
    if not options.allow_remote and not _is_local(client):
        raise ValueError("refusing to write to a non-local server; pass allow_remote")
    missing = [d for d in DATABASES if d not in client.list_database_names()]
    if missing:
        raise ValueError(f"sample databases missing: {missing}; restore the sample archive first")
    out.mkdir(parents=True, exist_ok=True)

    say("loading literal values from the data")
    params = load_params(client, options.seed)
    say(f"running the workload ({options.n_ops} operations, profiler slowms={options.slowms})")
    started = time.perf_counter()
    counts = run_workload(client, params, options)
    workload_s = time.perf_counter() - started
    shapes_by_tid = map_shapes(client)
    usage = index_usage(client)

    say("DeployLens: collect and analyze")
    t0 = time.perf_counter()
    snapshot = collect(client, CollectOptions(databases=list(DATABASES)))
    scan = analyze(snapshot)
    analysis_s = time.perf_counter() - t0
    (out / "snapshot.json").write_text(snapshot.model_dump_json(indent=1), encoding="utf-8")
    (out / "scan.json").write_text(scan.model_dump_json(indent=1), encoding="utf-8")
    ver = None
    if options.verify and scan.recommendations:
        say(f"DeployLens: verify {len(scan.recommendations)} recommendations on the shadow")
        ver = verify_all(
            client, connect(shadow_uri), scan, VerifyOptions(rounds=options.rounds), progress=say
        )
        (out / "verification.json").write_text(ver.model_dump_json(indent=1), encoding="utf-8")

    say("ground truth: measuring every template and its candidate indexes")
    schema = schema_facts(client)
    rows = []
    for t in TEMPLATES:
        shape_ids = sorted(shapes_by_tid.get(t.tid, set()))
        cols = deploylens_columns(shape_ids, scan, ver)
        say(f"  {t.tid} {t.name}")
        truth = oracle(client, t, params, options.oracle_runs, extra=cols.pop("index_keys"))
        rows.append(
            {
                "tid": t.tid,
                "name": t.name,
                "ns": t.ns,
                "source": t.source,
                "write": t.write,
                "executions": counts.get(t.tid, 0),
                "shapes": shape_ids,
                **cols,
                "truth": bool(truth.get("truth")),
                "oracle": truth,
            }
        )
    results = {
        "tool_version": __version__,
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "server_version": scan.server.version,
        "options": options.__dict__,
        "thresholds": {"min_speedup": MIN_SPEEDUP, "min_saved_ms": MIN_SAVED_MS},
        "workload_seconds": round(workload_s, 1),
        "analysis_seconds": round(analysis_s, 2),
        "operations": sum(counts.values()),
        "shapes_captured": len(scan.shapes),
        "templates": rows,
        "index_usage": usage,
        "schema": schema,
    }
    finish(results, scan, ver)
    write(results, out)
    return results


# ------------------------------------------------------------------- report


def _ms(x: float | None) -> str:
    return "n/a" if x is None else (f"{x:.1f}" if x >= 1 else f"{x:.2f}")


def _keys(keys: list[list[Any]] | None) -> str:
    if not keys:
        return ""
    return "{" + ", ".join(f"{k}: {d}" for k, d in keys) + "}"


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.0f}%"


def markdown(res: dict[str, Any]) -> str:
    s = res["score"]
    lines = [
        f"# External datasets: DeployLens {res.get('analyzed_by', res['tool_version'])} "
        f"on MongoDB {res['server_version']}",
        "",
        f"{res['operations']} operations from {len(res['templates'])} query templates, "
        f"{res['shapes_captured']} shapes captured. Analysis took {res['analysis_seconds']} s.",
        "",
        f"Ground truth: best candidate index at least {MIN_SPEEDUP:g}x faster and saving at "
        f"least {MIN_SAVED_MS:g} ms per execution.",
        "",
        "| | TP | FP | FN | TN | precision | recall |",
        "|---|---:|---:|---:|---:|---:|---:|",
        f"| query templates | {s['tp']} | {s['fp']} | {s['fn']} | {s['tn']} | "
        f"{_pct(s['precision'])} | {_pct(s['recall'])} |",
        "",
        f"Real problems detected with an index within 25% of the oracle's best: "
        f"{s['detected_with_good_fix']} of {s['tp'] + s['fn']}.",
        "",
        "| id | template | runs | as found ms | plan | best index (oracle) | best ms | truth "
        "| DeployLens | DeployLens index | its ms | verdict |",
        "|---|---|---:|---:|---|---|---:|---|---|---|---:|---|",
    ]
    for r in res["templates"]:
        o = r["oracle"]
        if not o.get("measured"):
            lines.append(
                f"| {r['tid']} | {r['name']} | {r['executions']} | write only | | | | "
                f"| {', '.join(r['rules'] + r['other_rules']) or '-'} | | | |"
            )
            continue
        best = o.get("best") or {}
        dl = (o.get("deploylens_indexes") or [{}])[0]
        verdict = ", ".join(str(x["verdict"]) for x in r["recommendations"]) or ""
        truth = "problem" if r["truth"] else "fine"
        lines.append(
            f"| {r['tid']} | {r['name']} | {r['executions']} | {_ms(o['base_ms'])} | "
            f"{'+'.join(o['plan'].get('stages', []))} | {_keys(best.get('keys'))} | "
            f"{_ms(o.get('best_ms'))} | {truth} | {', '.join(r['rules']) or '-'} | "
            f"{_keys(dl.get('keys'))} | {_ms(dl.get('ms'))} | {verdict} |"
        )
    lines += ["", "## Findings not tied to a query", ""]
    for f in res["collection_findings"]:
        lines.append(f"- {f['rule']} {f['ns']} {f['index'] or ''}: {f['summary']}")
    if res["unmapped_findings"]:
        lines += ["", "## Performance findings on shapes outside the templates", ""]
        lines += [f"- {f['rule']} {f['ns']}: {f['title']}" for f in res["unmapped_findings"]]
    lines += ["", "## Index usage after the workload ($indexStats)", ""]
    lines += [f"- {u['ns']} {u['index']}: {u['ops']} ops" for u in res["index_usage"]]
    lines += [
        "",
        "## Schema facts (whole collections)",
        "",
        "| collection | docs | avg bytes | p95 bytes | max bytes | longest array |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for c in res["schema"]:
        arr = f"{c['max_array'][0]} ({c['max_array'][1]})" if c["max_array"] else ""
        lines.append(
            f"| {c['ns']} | {c['docs']} | {c['avg_bytes']} | {c['p95_bytes']} | "
            f"{c['max_bytes']} | {arr} |"
        )
    return "\n".join(lines) + "\n"
