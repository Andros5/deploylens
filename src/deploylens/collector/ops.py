"""Turn profiler documents and structured log lines into `Operation` records.

Both sources describe the same thing with slightly different field names
(`millis` vs `durationMillis`, `op` vs `attr.type`). This module is pure: it
receives already-decoded documents and returns models, so it is tested with
real fixtures captured from MongoDB 8.0 and 9.0.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from bson import json_util

from deploylens.models import CommandName, Operation, Source

# Fields that describe the session or the transport, never the query itself.
_SESSION_FIELDS = frozenset(
    {
        "lsid",
        "$clusterTime",
        "$db",
        "$readPreference",
        "readConcern",
        "writeConcern",
        "txnNumber",
        "autocommit",
        "startTransaction",
        "$audit",
        "$client",
        "$configServerState",
        "mayBypassWriteBlocking",
        "maxTimeMS",
        "comment",
        "apiVersion",
        "apiStrict",
        "apiDeprecationErrors",
        "cursor",
        "batchSize",
        "singleBatch",
        "ordered",
    }
)

_IGNORED_NAMESPACES = ("admin.", "local.", "config.")
_IGNORED_COLLECTION_PREFIX = "system."

_FIRST_KEY_TO_COMMAND: dict[str, CommandName] = {
    "find": "find",
    "aggregate": "aggregate",
    "count": "count",
    "distinct": "distinct",
    "update": "update",
    "delete": "delete",
    "insert": "insert",
    "findAndModify": "update",
    "findandmodify": "update",
}

_PROFILER_OP_TO_COMMAND: dict[str, CommandName] = {
    "update": "update",
    "remove": "delete",
    "insert": "insert",
}


def clean_command(command: Mapping[str, Any]) -> dict[str, Any]:
    """Drop session and transport fields so only the query remains."""
    return {k: v for k, v in command.items() if k not in _SESSION_FIELDS}


def _is_user_namespace(ns: str) -> bool:
    if not ns or "." not in ns or ns.startswith(_IGNORED_NAMESPACES):
        return False
    collection = ns.split(".", 1)[1]
    return not collection.startswith(_IGNORED_COLLECTION_PREFIX) and collection != "$cmd"


def _command_name(command: Mapping[str, Any], op: str | None) -> CommandName:
    if op in _PROFILER_OP_TO_COMMAND and "q" in command:
        return _PROFILER_OP_TO_COMMAND[op]
    for key in command:
        if key in _FIRST_KEY_TO_COMMAND:
            return _FIRST_KEY_TO_COMMAND[key]
        break
    if op in _PROFILER_OP_TO_COMMAND:
        return _PROFILER_OP_TO_COMMAND[op]
    return "other"


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _from_fields(
    source: Source,
    doc: Mapping[str, Any],
    millis: float,
    op: str | None,
    ts: datetime | None,
) -> Operation | None:
    ns = str(doc.get("ns", ""))
    if not _is_user_namespace(ns):
        return None
    raw_command = doc.get("command") or {}
    is_getmore = op == "getmore" or "getMore" in raw_command
    if is_getmore:
        raw_command = doc.get("originatingCommand") or {}
        if not raw_command:
            return None
    if not isinstance(raw_command, Mapping):
        return None
    command = clean_command(raw_command)
    name = _command_name(command, None if is_getmore else op)
    if name in ("insert", "other"):
        # Inserts carry documents, not predicates; keep only a lightweight record.
        command = {"insert": command.get("insert", ns.split(".", 1)[1])} if name == "insert" else {}
    cursor = doc.get("cursorid")
    return Operation(
        source=source,
        ns=ns,
        command_name=name,
        command=command,
        millis=float(millis),
        keys_examined=_as_int(doc.get("keysExamined")),
        docs_examined=_as_int(doc.get("docsExamined")),
        n_returned=_as_int(doc.get("nreturned", doc.get("nMatched", 0))),
        plan_summary=doc.get("planSummary"),
        has_sort_stage=bool(doc.get("hasSortStage", False)),
        used_disk=bool(doc.get("usedDisk", False)),
        query_shape_hash=doc.get("queryShapeHash"),
        cursor_id=_as_int(cursor) or None,
        ts=ts,
        getmores=1 if is_getmore else 0,
    )


def from_profiler(doc: Mapping[str, Any]) -> Operation | None:
    """Normalize one `system.profile` document. Returns None for ops we ignore."""
    millis = doc.get("millis", 0)
    if "micros" in doc:  # MongoDB 9.0 adds sub-millisecond precision
        millis = _as_int(doc["micros"]) / 1000.0
    ts = doc.get("ts") if isinstance(doc.get("ts"), datetime) else None
    return _from_fields("profiler", doc, float(millis), str(doc.get("op", "")), ts)


def from_log_entry(entry: Mapping[str, Any]) -> Operation | None:
    """Normalize one decoded structured log entry ("Slow query", id 51803)."""
    if entry.get("msg") != "Slow query":
        return None
    attr = entry.get("attr") or {}
    if not isinstance(attr, Mapping):
        return None
    t = entry.get("t")
    ts = t if isinstance(t, datetime) else None
    log_type = str(attr.get("type", ""))
    op = {"update": "update", "remove": "remove", "insert": "insert"}.get(log_type)
    if op is None and "getMore" in (attr.get("command") or {}):
        op = "getmore"
    return _from_fields("log", attr, float(attr.get("durationMillis", 0)), op, ts)


def parse_log_line(line: str) -> dict[str, Any] | None:
    """Decode one JSON log line (Relaxed Extended JSON). Truncated lines return None."""
    line = line.strip()
    if not line or '"Slow query"' not in line:
        return None
    try:
        decoded = json_util.loads(line)
    except (ValueError, json.JSONDecodeError):
        return None
    return decoded if isinstance(decoded, dict) else None


def parse_log_lines(lines: Iterable[str]) -> list[Operation]:
    ops: list[Operation] = []
    for line in lines:
        entry = parse_log_line(line)
        if entry is None:
            continue
        op = from_log_entry(entry)
        if op is not None:
            ops.append(op)
    return ops


def merge_getmores(ops: list[Operation]) -> list[Operation]:
    """Fold getMore records into the operation that opened the cursor.

    A query that returns many documents is split into one `find` and several
    `getMore` records. Users experience their sum, so latency and work are
    added to the opening operation when the cursor id links them. Unlinked
    getMores (opened before the capture window) are kept on their own.
    """
    openers: dict[tuple[str, int], Operation] = {}
    result: list[Operation] = []
    for op in ops:
        if op.getmores == 0:
            result.append(op)
            if op.cursor_id:
                openers[(op.ns, op.cursor_id)] = op
    for op in ops:
        if op.getmores == 0:
            continue
        opener = openers.get((op.ns, op.cursor_id)) if op.cursor_id else None
        if opener is None:
            result.append(op)
            continue
        opener.millis += op.millis
        opener.keys_examined += op.keys_examined
        opener.docs_examined += op.docs_examined
        opener.n_returned += op.n_returned
        opener.has_sort_stage = opener.has_sort_stage or op.has_sort_stage
        opener.used_disk = opener.used_disk or op.used_disk
        opener.getmores += 1
    return result


def dedupe_sources(profiler_ops: list[Operation], log_ops: list[Operation]) -> list[Operation]:
    """Prefer profiler records; use log records only for namespaces the profiler missed."""
    covered = {op.ns for op in profiler_ops}
    return profiler_ops + [op for op in log_ops if op.ns not in covered]
