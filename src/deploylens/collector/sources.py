"""Read-only access to the diagnostic sources of a MongoDB deployment.

Every function here only reads. None of them enables the profiler, creates an
index or writes a document; the integration tests run them under a role that
has no write privileges at all.
"""

from __future__ import annotations

import itertools
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import bson
from pymongo.database import Database
from pymongo.errors import OperationFailure, PyMongoError

from deploylens.analysis.stats import percentile
from deploylens.collector.ops import clean_command, from_profiler, parse_log_lines
from deploylens.models import (
    CollectionInfo,
    ExplainSummary,
    FieldProfile,
    IndexInfo,
    Operation,
)

Doc = Mapping[str, Any]
DB = Database[dict[str, Any]]
_MAX_FIELD_DEPTH = 3


class SourceUnavailableError(Exception):
    """A diagnostic source could not be read (missing privilege, disabled feature...)."""


def read_profiler(db: DB, since: datetime | None, limit: int) -> list[Operation]:
    query: dict[str, Any] = {"ns": {"$not": {"$regex": r"\.system\."}}}
    if since is not None:
        query["ts"] = {"$gte": since}
    try:
        cursor = db["system.profile"].find(query).sort("ts", 1).limit(limit)
        ops = [from_profiler(doc) for doc in cursor]
    except OperationFailure as exc:
        raise SourceUnavailableError(f"profiler on {db.name}: {exc.details or exc}") from exc
    return [op for op in ops if op is not None]


def profiler_level(db: DB) -> int | None:
    try:
        return int(db.command("profile", -1).get("was", 0))
    except PyMongoError:
        return None


def read_get_log(admin: DB) -> list[Operation]:
    try:
        lines = admin.command("getLog", "global").get("log", [])
    except OperationFailure as exc:
        raise SourceUnavailableError(f"getLog: {exc.details or exc}") from exc
    return parse_log_lines(str(line) for line in lines)


def read_log_file(path: str | Path) -> list[Operation]:
    with Path(path).open(encoding="utf-8", errors="replace") as fh:
        return parse_log_lines(fh)


def _index_from_spec(spec: Doc) -> IndexInfo:
    key = [(str(k), v if isinstance(v, str) else int(v)) for k, v in spec.get("key", {}).items()]
    return IndexInfo(
        name=str(spec.get("name")),
        key=key,
        unique=bool(spec.get("unique", False)),
        sparse=bool(spec.get("sparse", False)),
        hidden=bool(spec.get("hidden", False)),
        partial="partialFilterExpression" in spec,
        ttl="expireAfterSeconds" in spec,
        collation="collation" in spec,
    )


def read_indexes(db: DB, coll: str) -> list[IndexInfo]:
    indexes = {spec["name"]: _index_from_spec(spec) for spec in db[coll].list_indexes()}
    try:
        for stat in db[coll].aggregate([{"$indexStats": {}}]):
            ix = indexes.get(stat.get("name"))
            if ix is None:
                continue
            accesses = stat.get("accesses", {})
            ops = accesses.get("ops", 0)
            ix.accesses = int(ops) + (ix.accesses or 0)
            since = accesses.get("since")
            if isinstance(since, datetime) and (
                ix.accesses_since is None or since < ix.accesses_since
            ):
                ix.accesses_since = since
    except OperationFailure:
        pass  # $indexStats needs the indexStats privilege; accesses stay unknown
    return list(indexes.values())


def read_coll_stats(db: DB, coll: str) -> dict[str, Any]:
    try:
        rows = list(db[coll].aggregate([{"$collStats": {"storageStats": {}, "count": {}}}]))
    except OperationFailure as exc:
        raise SourceUnavailableError(
            f"$collStats on {db.name}.{coll}: {exc.details or exc}"
        ) from exc
    if not rows:
        return {}
    storage = rows[0].get("storageStats", {})
    return {
        "count": int(storage.get("count", rows[0].get("count", 0))),
        "size": int(storage.get("size", 0)),
        "avgObjSize": float(storage.get("avgObjSize", 0)),
        "storageSize": int(storage.get("storageSize", 0)),
        "totalIndexSize": int(storage.get("totalIndexSize", 0)),
    }


def _type_name(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, datetime):
        return "date"
    if value is None:
        return "null"
    return type(value).__name__.lower()


def _walk(doc: Doc, prefix: str, depth: int) -> Iterable[tuple[str, Any]]:
    for key, value in doc.items():
        path = f"{prefix}{key}"
        yield path, value
        if isinstance(value, Mapping) and depth < _MAX_FIELD_DEPTH:
            yield from _walk(value, f"{path}.", depth + 1)


def profile_documents(docs: list[Doc]) -> tuple[list[FieldProfile], list[int]]:
    """Field presence, types and array lengths of sampled documents, plus their BSON sizes."""
    sizes = [len(bson.encode(dict(d))) for d in docs]
    presence: Counter[str] = Counter()
    types: dict[str, Counter[str]] = defaultdict(Counter)
    lengths: dict[str, list[int]] = defaultdict(list)
    for d in docs:
        for path, value in _walk(d, "", 1):
            presence[path] += 1
            types[path][_type_name(value)] += 1
            if isinstance(value, list):
                lengths[path].append(len(value))
    n = max(len(docs), 1)
    profiles: list[FieldProfile] = []
    for path in sorted(presence):
        lens = lengths.get(path)
        profiles.append(
            FieldProfile(
                path=path,
                present_ratio=round(presence[path] / n, 4),
                types=dict(types[path]),
                array_len_p50=percentile(lens, 50) if lens else None,
                array_len_p95=percentile(lens, 95) if lens else None,
                array_len_max=max(lens) if lens else None,
            )
        )
    return profiles, sizes


def _comparable(value: Any) -> float | None:
    if isinstance(value, bson.ObjectId):
        return float(value.generation_time.timestamp()) + (int(str(value)[-6:], 16) / 1e9)
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def monotonic_fields(docs_newest_first: list[Doc], min_docs: int = 20) -> list[str]:
    """Top-level fields whose values never decrease in insertion order (and mostly increase)."""
    if len(docs_newest_first) < min_docs:
        return []
    docs = list(reversed(docs_newest_first))
    candidates = [k for k, v in docs[0].items() if _comparable(v) is not None]
    result: list[str] = []
    for field in candidates:
        values = [_comparable(d.get(field)) for d in docs]
        if any(v is None for v in values):
            continue
        nums = [v for v in values if v is not None]
        rises = sum(1 for a, b in itertools.pairwise(nums) if b > a)
        falls = sum(1 for a, b in itertools.pairwise(nums) if b < a)
        if falls == 0 and rises >= 0.9 * (len(nums) - 1):
            result.append(field)
    return result


def read_collection(db: DB, coll: str, sample_size: int) -> CollectionInfo:
    stats = read_coll_stats(db, coll)
    indexes = read_indexes(db, coll)
    sample: list[Doc] = []
    newest: list[Doc] = []
    if sample_size > 0 and stats.get("count", 0) > 0:
        sample = list(db[coll].aggregate([{"$sample": {"size": sample_size}}], allowDiskUse=False))
        newest = list(db[coll].find({}).sort("$natural", -1).limit(200))
    fields, sizes = profile_documents(sample)
    return CollectionInfo(
        ns=f"{db.name}.{coll}",
        count=int(stats.get("count", 0)),
        size_bytes=int(stats.get("size", 0)),
        avg_obj_size=float(stats.get("avgObjSize", 0.0)),
        storage_size_bytes=int(stats.get("storageSize", 0)),
        total_index_size_bytes=int(stats.get("totalIndexSize", 0)),
        indexes=indexes,
        sampled_docs=len(sample),
        doc_size_p50=percentile(sizes, 50) if sizes else None,
        doc_size_p95=percentile(sizes, 95) if sizes else None,
        doc_size_max=max(sizes) if sizes else None,
        fields=fields,
        natural_order_monotonic=monotonic_fields(newest),
    )


def replayable_command(ns: str, command_name: str, command: Doc) -> dict[str, Any] | None:
    """A read command ready to run (for explain or replay); writes become their filters."""
    coll = ns.split(".", 1)[1]
    body = clean_command(command)
    if command_name == "find":
        return {"find": coll, **{k: v for k, v in body.items() if k != "find"}}
    if command_name == "aggregate":
        return {"aggregate": coll, "pipeline": body.get("pipeline", []), "cursor": {}}
    if command_name == "count":
        return {"count": coll, "query": body.get("query", {})}
    if command_name == "distinct":
        return {"distinct": coll, "key": body.get("key", "_id"), "query": body.get("query", {})}
    if command_name in ("update", "delete"):
        q = body.get("q")
        if q is None:
            items = body.get("updates") or body.get("deletes") or []
            q = items[0].get("q", {}) if items and isinstance(items[0], Mapping) else {}
        return {"find": coll, "filter": q}
    return None


def _stage_names(plan: Any) -> list[str]:
    names: list[str] = []
    stack = [plan]
    while stack:
        node = stack.pop()
        if not isinstance(node, Mapping):
            continue
        stage = node.get("stage")
        if isinstance(stage, str):
            names.append(stage if stage != "IXSCAN" else f"IXSCAN {node.get('keyPattern', '')}")
        for child_key in ("inputStage", "queryPlan", "outerStage", "innerStage"):
            if child_key in node:
                stack.append(node[child_key])
        for child in node.get("inputStages", []) or []:
            stack.append(child)
    return names


def summarize_explain(shape_id: str, explain: Doc) -> ExplainSummary:
    planner: Any = explain.get("queryPlanner")
    stats: Any = explain.get("executionStats")
    if planner is None and isinstance(explain.get("stages"), list) and explain["stages"]:
        cursor = explain["stages"][0].get("$cursor", {})
        planner = cursor.get("queryPlanner")
        stats = cursor.get("executionStats")
    planner = planner or {}
    stats = stats or {}
    winning = planner.get("winningPlan", {})
    names = _stage_names(winning)
    return ExplainSummary(
        shape_id=shape_id,
        winning_plan=" <- ".join(names) if names else "UNKNOWN",
        stages=names,
        keys_examined=int(stats.get("totalKeysExamined", 0)),
        docs_examined=int(stats.get("totalDocsExamined", 0)),
        n_returned=int(stats.get("nReturned", 0)),
        execution_millis=int(stats.get("executionTimeMillis", 0)),
        rejected_plans=len(planner.get("rejectedPlans", []) or []),
    )


def explain_command(
    db: DB, shape_id: str, command: dict[str, Any], max_time_ms: int
) -> ExplainSummary | None:
    try:
        result = db.command(
            {"explain": command, "verbosity": "executionStats", "maxTimeMS": max_time_ms}
        )
    except PyMongoError:
        return None
    return summarize_explain(shape_id, result)


def wt_cache(server_status: Doc) -> tuple[int | None, int | None, int | None]:
    cache = (server_status.get("wiredTiger") or {}).get("cache") or {}

    def get(key: str) -> int | None:
        value = cache.get(key)
        return int(value) if isinstance(value, int | float) and not math.isnan(value) else None

    return (
        get("maximum bytes configured"),
        get("bytes currently in the cache"),
        get("tracked dirty bytes in the cache"),
    )
