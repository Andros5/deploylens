"""Replay captured read operations and measure them."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from pymongo.database import Database

from deploylens.collector.sources import explain_command, replayable_command
from deploylens.models import ExplainSummary, ShapeStats


def replay_commands(stats: ShapeStats, max_samples: int) -> list[dict[str, Any]]:
    """Read commands to replay for a shape (writes are replayed as their filter)."""
    commands: list[dict[str, Any]] = []
    for sample in stats.samples[:max_samples]:
        cmd = replayable_command(stats.shape.ns, stats.shape.command_name, sample)
        if cmd is not None:
            commands.append(cmd)
    return commands


def run_timed(db: Database[Any], command: Mapping[str, Any]) -> float:
    """Execute a read command, exhaust its cursor, return wall time in milliseconds."""
    coll = db[str(next(iter(command.values())))]
    start = time.perf_counter()
    if "find" in command:
        cursor = coll.find(command.get("filter", {}), command.get("projection") or None)
        sort = command.get("sort")
        if isinstance(sort, Mapping) and sort:
            cursor = cursor.sort(list(sort.items()))
        if command.get("skip"):
            cursor = cursor.skip(int(command["skip"]))
        if command.get("limit"):
            cursor = cursor.limit(int(command["limit"]))
        for _ in cursor:
            pass
    elif "aggregate" in command:
        for _ in coll.aggregate(list(command.get("pipeline", []))):
            pass
    elif "count" in command:
        coll.count_documents(command.get("query", {}))
    elif "distinct" in command:
        coll.distinct(str(command.get("key", "_id")), command.get("query", {}))
    else:
        raise ValueError(f"cannot replay {list(command)[:1]}")
    return (time.perf_counter() - start) * 1000.0


def explain(db: Database[Any], shape_id: str, command: dict[str, Any]) -> ExplainSummary | None:
    return explain_command(db, shape_id, command, max_time_ms=30_000)
