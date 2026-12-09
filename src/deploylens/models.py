"""Data structures shared by every stage of the pipeline.

Every model is a Pydantic model so it can be written to and read from JSON with a
schema version. The analysis stage only ever sees these models, never a live
connection, which keeps it pure and testable.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from bson import json_util
from bson.json_util import RELAXED_JSON_OPTIONS
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer

SCHEMA_VERSION = 1

Severity = Literal["critical", "high", "medium", "low", "info"]
SEVERITY_ORDER: dict[str, int] = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}

CommandName = Literal[
    "find", "aggregate", "count", "distinct", "update", "delete", "insert", "other"
]
Source = Literal["profiler", "log"]


# Literal values in captured commands keep their BSON types (ObjectId, datetime,
# Decimal128, ...) so a replay sends the same query. In JSON they are written as
# MongoDB Extended JSON wrappers ({"$oid": ...}) and read back into BSON types. Only
# single-key wrappers are decoded, so a query operator such as {"$regex": ...,
# "$options": ...} is never mistaken for one.
_EJSON_OPTIONS = RELAXED_JSON_OPTIONS.with_options(tz_aware=True, tzinfo=UTC)
_EJSON_WRAPPERS = frozenset(
    {
        "$oid",
        "$date",
        "$numberDecimal",
        "$numberLong",
        "$binary",
        "$uuid",
        "$timestamp",
        "$regularExpression",
        "$minKey",
        "$maxKey",
    }
)


def _to_ejson(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _to_ejson(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_to_ejson(v) for v in value]
    if value is None or isinstance(value, str | int | float | bool):
        return value
    try:
        return _to_ejson(json_util.default(value, json_options=_EJSON_OPTIONS))
    except TypeError:
        return str(value)


def _from_ejson(value: Any) -> Any:
    if isinstance(value, dict):
        if len(value) == 1 and next(iter(value)) in _EJSON_WRAPPERS:
            try:
                return json_util.object_hook(dict(value), json_options=_EJSON_OPTIONS)
            except Exception:  # not a valid wrapper: keep it as written
                return value
        return {k: _from_ejson(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_ejson(v) for v in value]
    return value


BsonDoc = Annotated[
    dict[str, Any],
    BeforeValidator(_from_ejson),
    PlainSerializer(_to_ejson, when_used="json"),
]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=False)


# ---------------------------------------------------------------------------
# Collected data (the snapshot)
# ---------------------------------------------------------------------------


class Operation(_Model):
    """One executed operation, normalized from a profiler document or a log line."""

    source: Source
    ns: str
    command_name: CommandName
    command: BsonDoc = Field(description="Command body with literal values (for replay)")
    millis: float
    keys_examined: int = 0
    docs_examined: int = 0
    n_returned: int = 0
    plan_summary: str | None = None
    has_sort_stage: bool = False
    used_disk: bool = False
    query_shape_hash: str | None = None
    cursor_id: int | None = None
    ts: datetime | None = None
    getmores: int = 0


class IndexInfo(_Model):
    name: str
    key: list[tuple[str, Any]]
    unique: bool = False
    sparse: bool = False
    hidden: bool = False
    partial: bool = False
    ttl: bool = False
    collation: bool = False
    accesses: int | None = None
    accesses_since: datetime | None = None

    @property
    def is_id(self) -> bool:
        return self.name == "_id_"

    @property
    def fields(self) -> list[str]:
        return [f for f, _ in self.key]


class FieldProfile(_Model):
    """What schema sampling learned about one field."""

    path: str
    present_ratio: float
    types: dict[str, int]
    array_len_p50: float | None = None
    array_len_p95: float | None = None
    array_len_max: int | None = None


class CollectionInfo(_Model):
    ns: str
    count: int
    size_bytes: int
    avg_obj_size: float
    storage_size_bytes: int
    total_index_size_bytes: int
    indexes: list[IndexInfo]
    sampled_docs: int = 0
    doc_size_p50: float | None = None
    doc_size_p95: float | None = None
    doc_size_max: int | None = None
    fields: list[FieldProfile] = Field(default_factory=list)
    natural_order_monotonic: list[str] = Field(
        default_factory=list,
        description="Fields whose values only increase in insertion order (hot-spot candidates)",
    )


class ServerInfo(_Model):
    version: str
    topology: Literal["standalone", "replica_set", "sharded", "unknown"]
    host: str
    wt_cache_max_bytes: int | None = None
    wt_cache_used_bytes: int | None = None
    wt_cache_dirty_bytes: int | None = None
    profiler_levels: dict[str, int] = Field(default_factory=dict)


class ExplainSummary(_Model):
    shape_id: str
    winning_plan: str
    stages: list[str]
    keys_examined: int
    docs_examined: int
    n_returned: int
    execution_millis: int
    rejected_plans: int


class Snapshot(_Model):
    schema_version: int = SCHEMA_VERSION
    tool_version: str
    collected_at: datetime
    server: ServerInfo
    databases: list[str]
    operations: list[Operation]
    collections: list[CollectionInfo]
    explains: list[ExplainSummary] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    redacted: bool = False


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


class QueryShape(_Model):
    shape_id: str
    ns: str
    command_name: CommandName
    filter: dict[str, Any] = Field(default_factory=dict)
    sort: list[tuple[str, int]] = Field(default_factory=list)
    projection: list[str] = Field(default_factory=list)
    pipeline: list[dict[str, Any]] | None = None
    server_hashes: list[str] = Field(default_factory=list)


class ShapeStats(_Model):
    shape: QueryShape
    count: int
    p50_ms: float
    p95_ms: float
    max_ms: float
    total_ms: float
    keys_examined: int
    docs_examined: int
    n_returned: int
    plans: dict[str, int]
    sort_stage_count: int
    used_disk_count: int
    samples: list[BsonDoc] = Field(default_factory=list)

    @property
    def docs_per_returned(self) -> float:
        return self.docs_examined / max(self.n_returned, 1)

    @property
    def keys_per_returned(self) -> float:
        return self.keys_examined / max(self.n_returned, 1)

    @property
    def avg_docs_examined(self) -> float:
        return self.docs_examined / max(self.count, 1)

    @property
    def dominant_plan(self) -> str:
        if not self.plans:
            return "UNKNOWN"
        return max(self.plans.items(), key=lambda kv: (kv[1], kv[0]))[0]


RecommendationKind = Literal[
    "create_index", "hide_index", "rewrite_query", "schema_change", "shard_key_advice"
]


class Recommendation(_Model):
    rec_id: str
    kind: RecommendationKind
    ns: str
    title: str
    rationale: str
    keys: list[tuple[str, int]] | None = None
    index_name: str | None = None
    alternatives: list[list[tuple[str, int]]] = Field(
        default_factory=list, description="Other key orders worth measuring (for example ERS)"
    )
    shape_ids: list[str] = Field(default_factory=list)
    verifiable: bool = False


class Finding(_Model):
    finding_id: str
    rule_id: str
    title: str
    severity: Severity
    impact: float = Field(ge=0.0, le=1.0)
    ns: str
    shape_id: str | None = None
    index_name: str | None = None
    summary: str
    evidence: dict[str, float | int | str]
    recommendation_ids: list[str] = Field(default_factory=list)


class ScanResult(_Model):
    schema_version: int = SCHEMA_VERSION
    tool_version: str
    analyzed_at: datetime
    server: ServerInfo
    shapes: list[ShapeStats]
    findings: list[Finding]
    recommendations: list[Recommendation]
    total_ms: float
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------


class Measurement(_Model):
    label: str
    runs: int
    p50_ms: float
    p95_ms: float
    docs_examined: int
    keys_examined: int
    plan: str
    has_sort_stage: bool


class ShapeComparison(_Model):
    shape_id: str
    before: Measurement
    after: Measurement
    p95_change_pct: float
    ci95_low_pct: float
    ci95_high_pct: float


Verdict = Literal["verified", "not_improved", "inconclusive", "not_verifiable", "error"]


class VerificationResult(_Model):
    rec_id: str
    verdict: Verdict
    reason: str
    chosen_keys: list[tuple[str, int]] | None = None
    comparisons: list[ShapeComparison] = Field(default_factory=list)
    candidates_tried: int = 0
    shadow_docs: int = 0
    server_version: str = ""
    machine: str = ""
    finished_at: datetime | None = None


class VerificationReport(_Model):
    schema_version: int = SCHEMA_VERSION
    tool_version: str
    results: list[VerificationResult]
    settings: dict[str, Any]
