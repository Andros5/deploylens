"""Collect a `Snapshot` from a live deployment (read-only)."""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pymongo import MongoClient
from pymongo.errors import OperationFailure, PyMongoError

from deploylens import __version__
from deploylens.analysis.shapes import normalize_filter
from deploylens.analysis.stats import build_shape_stats
from deploylens.collector import sources
from deploylens.collector.ops import dedupe_sources, merge_getmores
from deploylens.models import Operation, ServerInfo, Snapshot

log = logging.getLogger(__name__)

SYSTEM_DATABASES = frozenset({"admin", "local", "config"})


@dataclass
class CollectOptions:
    databases: list[str] = field(default_factory=list)
    since: datetime | None = None
    log_file: str | None = None
    use_get_log: bool = True
    max_ops: int = 50_000
    sample_size: int = 200
    explain_top: int = 10
    explain_max_time_ms: int = 5_000
    redact: bool = False


def connect(uri: str, timeout_ms: int = 5_000) -> MongoClient[dict[str, Any]]:
    return MongoClient(
        uri,
        appname="deploylens",
        serverSelectionTimeoutMS=timeout_ms,
        connectTimeoutMS=timeout_ms,
        readPreference="primaryPreferred",
    )


def server_info(client: MongoClient[dict[str, Any]]) -> ServerInfo:
    admin = client.admin
    build = admin.command("buildInfo")
    hello = admin.command("hello")
    if hello.get("msg") == "isdbgrid":
        topology = "sharded"
    elif hello.get("setName"):
        topology = "replica_set"
    else:
        topology = "standalone"
    cache: tuple[int | None, int | None, int | None] = (None, None, None)
    with contextlib.suppress(OperationFailure):
        cache = sources.wt_cache(admin.command("serverStatus"))
    host = str(hello.get("me") or (client.address[0] if client.address else "unknown"))
    return ServerInfo(
        version=str(build.get("version", "unknown")),
        topology=topology,
        host=host,
        wt_cache_max_bytes=cache[0],
        wt_cache_used_bytes=cache[1],
        wt_cache_dirty_bytes=cache[2],
    )


def _redact(op: Operation) -> Operation:
    """Replace literal values with type tokens; replay is no longer possible."""
    cmd = dict(op.command)
    for key in ("filter", "q", "query"):
        if isinstance(cmd.get(key), dict):
            cmd[key] = normalize_filter(cmd[key])
    if isinstance(cmd.get("pipeline"), list):
        cmd["pipeline"] = [
            normalize_filter(s) if isinstance(s, dict) else s for s in cmd["pipeline"]
        ]
    return op.model_copy(update={"command": cmd})


def collect(client: MongoClient[dict[str, Any]], options: CollectOptions) -> Snapshot:
    warnings: list[str] = []
    used_sources: list[str] = []
    server = server_info(client)

    databases = options.databases or [
        name for name in client.list_database_names() if name not in SYSTEM_DATABASES
    ]

    profiler_ops: list[Operation] = []
    for name in databases:
        db = client[name]
        level = sources.profiler_level(db)
        if level is not None:
            server.profiler_levels[name] = level
        try:
            profiler_ops.extend(sources.read_profiler(db, options.since, options.max_ops))
        except sources.SourceUnavailableError as exc:
            warnings.append(str(exc))
    if profiler_ops:
        used_sources.append("profiler")

    log_ops: list[Operation] = []
    if options.log_file:
        log_ops = sources.read_log_file(options.log_file)
        used_sources.append(f"log file {options.log_file}")
    elif options.use_get_log:
        try:
            log_ops = sources.read_get_log(client.admin)
            used_sources.append("getLog (last 1024 events)")
        except sources.SourceUnavailableError as exc:
            warnings.append(str(exc))
    log_ops = [op for op in log_ops if op.ns.split(".", 1)[0] in databases]
    if options.since is not None:
        since = options.since
        log_ops = [op for op in log_ops if op.ts is None or op.ts >= since]

    operations = dedupe_sources(profiler_ops, log_ops)
    if not operations:
        warnings.append(
            "No operations captured. Enable the profiler (level 1 with a slowms threshold) or "
            "pass --log-file with the mongod log so DeployLens can see the workload."
        )

    collections = []
    for name in databases:
        db = client[name]
        try:
            names = db.list_collection_names(filter={"type": "collection"})
        except OperationFailure as exc:
            warnings.append(f"listCollections on {name}: {exc.details or exc}")
            continue
        for coll in sorted(names):
            if coll.startswith("system."):
                continue
            try:
                collections.append(sources.read_collection(db, coll, options.sample_size))
            except (sources.SourceUnavailableError, PyMongoError) as exc:
                warnings.append(f"{name}.{coll}: {exc}")
    used_sources.append("$collStats, listIndexes, $indexStats, $sample")

    explains = []
    if options.explain_top > 0 and operations:
        shapes = build_shape_stats(merge_getmores([op.model_copy() for op in operations]))
        for stats in shapes[: options.explain_top]:
            if not stats.samples:
                continue
            cmd = sources.replayable_command(
                stats.shape.ns, stats.shape.command_name, stats.samples[0]
            )
            if cmd is None:
                continue
            summary = sources.explain_command(
                client[stats.shape.ns.split(".", 1)[0]],
                stats.shape.shape_id,
                cmd,
                options.explain_max_time_ms,
            )
            if summary is not None:
                explains.append(summary)
        if explains:
            used_sources.append(f"explain executionStats (top {len(explains)} shapes)")

    if options.redact:
        operations = [_redact(op) for op in operations]

    return Snapshot(
        tool_version=__version__,
        collected_at=datetime.now(UTC),
        server=server,
        databases=databases,
        operations=operations,
        collections=collections,
        explains=explains,
        sources=used_sources,
        warnings=warnings,
        redacted=options.redact,
    )
