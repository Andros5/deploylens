"""Query-shape normalization.

Two executions belong to the same shape when they differ only in literal
values. Normalization replaces every literal with a type token (`?str`,
`?num`, ...), keeps operators and field names, sorts the keys of filter
documents (their order does not change meaning) and keeps the order of sort
specifications and pipeline stages (their order does). The canonical JSON of
the result is hashed into a short, stable `shape_id`.

MongoDB 8.0+ computes its own `queryShapeHash`; it is kept as a cross-check,
but DeployLens needs its own shapes because `$queryStats` (which groups by
that hash) is only available on Atlas and has no percentiles.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from bson import Binary, Decimal128, Int64, ObjectId, Regex, Timestamp

from deploylens.models import CommandName, Operation, QueryShape

# Stages whose document keys keep their order because order is meaningful.
_ORDERED_KEYS = frozenset({"$sort", "sort"})
# Inside these documents numbers are flags or directions, not values.
_KEEP_NUMBERS = frozenset({"$sort", "sort", "$project", "projection"})
# $in arrays larger than this behave like a range for sorting (MongoDB ESR guideline).
IN_SORT_MERGE_LIMIT = 200


def type_token(value: Any) -> str:
    """Name the BSON type of a literal, as a placeholder."""
    if value is None:
        return "?null"
    if isinstance(value, bool):
        return "?bool"
    if isinstance(value, int | float | Int64 | Decimal128 | Decimal):
        return "?num"
    if isinstance(value, str):
        return "?str"
    if isinstance(value, ObjectId):
        return "?oid"
    if isinstance(value, dt.datetime | Timestamp):
        return "?date"
    if isinstance(value, re.Pattern | Regex):
        return "?regex"
    if isinstance(value, bytes | Binary):
        return "?bin"
    return "?" + type(value).__name__.lower()


def _normalize(value: Any, *, parent_key: str | None = None, expr: bool = False) -> Any:
    """`expr` is true inside aggregation expressions, where "$name" strings are field paths.
    In query filters they are ordinary string literals."""
    if isinstance(value, Mapping):
        keep_numbers = parent_key in _KEEP_NUMBERS
        items = [
            (
                str(k),
                int(v)
                if keep_numbers and isinstance(v, int | float) and not isinstance(v, bool)
                else _normalize(v, parent_key=str(k), expr=expr or str(k) == "$expr"),
            )
            for k, v in value.items()
        ]
        if parent_key not in _ORDERED_KEYS:
            items.sort(key=lambda kv: kv[0])
        return dict(items)
    if isinstance(value, list | tuple):
        if parent_key in ("$and", "$or", "$nor") or (
            (parent_key or "").startswith("$") and any(isinstance(v, Mapping) for v in value)
        ):
            normalized = [_normalize(v, expr=expr) for v in value]
            if parent_key in ("$and", "$or", "$nor"):
                normalized.sort(key=lambda v: json.dumps(v, sort_keys=True))
            return normalized
        if parent_key == "pipeline":
            return _normalize_pipeline(list(value))
        if expr:
            return [_normalize(v, expr=True) for v in value]  # positional operator arguments
        return sorted({type_token(v) if not isinstance(v, Mapping) else "?doc" for v in value})
    if expr and isinstance(value, str) and value.startswith("$"):
        return value  # a field path or variable in an aggregation expression
    return type_token(value)


def normalize_filter(filter_doc: Mapping[str, Any]) -> dict[str, Any]:
    result = _normalize(filter_doc)
    assert isinstance(result, dict)
    return result


def _sort_spec(sort: Any) -> list[tuple[str, int]]:
    if isinstance(sort, Mapping):
        out: list[tuple[str, int]] = []
        for k, v in sort.items():
            out.append((str(k), int(v) if isinstance(v, int | float) else 1))
        return out
    return []


def _normalize_pipeline(pipeline: list[Any]) -> list[dict[str, Any]]:
    stages: list[dict[str, Any]] = []
    for stage in pipeline:
        if not isinstance(stage, Mapping):
            continue
        # Every stage but $match holds expressions; $match is a query filter.
        normalized = _normalize(stage, expr="$match" not in stage)
        assert isinstance(normalized, dict)
        # $lookup names collections and fields: keep them verbatim, they define the shape.
        if "$lookup" in stage and isinstance(stage["$lookup"], Mapping):
            lookup = stage["$lookup"]
            kept = {
                k: lookup[k]
                for k in ("from", "localField", "foreignField", "as")
                if k in lookup and isinstance(lookup[k], str)
            }
            if "pipeline" in lookup:
                kept["pipeline"] = _normalize(lookup["pipeline"], parent_key="pipeline")
            normalized = {"$lookup": dict(sorted(kept.items()))}
        stages.append(normalized)
    return stages


def extract_parts(
    command_name: CommandName, command: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], list[str], list[dict[str, Any]] | None]:
    """Return (raw filter, raw sort, projection fields, raw pipeline) of a command."""
    filter_doc: Any = {}
    sort: Any = {}
    projection: Any = {}
    pipeline: Any = None
    if command_name == "find":
        filter_doc = command.get("filter", {})
        sort = command.get("sort", {})
        projection = command.get("projection", {})
    elif command_name == "aggregate":
        pipeline = command.get("pipeline", [])
    elif command_name in ("count", "distinct"):
        filter_doc = command.get("query", {})
    elif command_name in ("update", "delete"):
        filter_doc = command.get("q", command.get("query", {}))
        batch = command.get("updates") or command.get("deletes")
        if not filter_doc and isinstance(batch, list) and batch:
            first = batch[0]
            filter_doc = first.get("q", {}) if isinstance(first, Mapping) else {}
        sort = command.get("sort", {})
    fields = sorted(str(k) for k in projection) if isinstance(projection, Mapping) else []
    return (
        dict(filter_doc) if isinstance(filter_doc, Mapping) else {},
        dict(sort) if isinstance(sort, Mapping) else {},
        fields,
        list(pipeline) if isinstance(pipeline, list) else None,
    )


def shape_of(ns: str, command_name: CommandName, command: Mapping[str, Any]) -> QueryShape:
    filter_doc, sort, projection, pipeline = extract_parts(command_name, command)
    norm_filter = normalize_filter(filter_doc)
    norm_sort = _sort_spec(sort)
    norm_pipeline = _normalize_pipeline(pipeline) if pipeline is not None else None
    canonical = json.dumps(
        {
            "ns": ns,
            "cmd": command_name,
            "filter": norm_filter,
            "sort": norm_sort,
            "projection": projection,
            "pipeline": norm_pipeline,
        },
        sort_keys=False,
        separators=(",", ":"),
        default=str,
    )
    shape_id = hashlib.sha256(canonical.encode()).hexdigest()[:16]
    return QueryShape(
        shape_id=shape_id,
        ns=ns,
        command_name=command_name,
        filter=norm_filter,
        sort=norm_sort,
        projection=projection,
        pipeline=norm_pipeline,
    )


def shape_of_operation(op: Operation) -> QueryShape:
    shape = shape_of(op.ns, op.command_name, op.command)
    if op.query_shape_hash:
        shape.server_hashes = [op.query_shape_hash]
    return shape
