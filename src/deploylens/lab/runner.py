"""Seed a scenario and run its workload against a lab deployment.

This module writes (it builds the lab). It refuses to run against a database
whose name does not start with `dl_`, so it cannot touch real data by mistake.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any

from pymongo import MongoClient
from pymongo.database import Database

from deploylens.lab.scenarios import SCENARIOS, Op, Scale, Scenario

PROFILE_SIZE_BYTES = 32 * 1024 * 1024


@dataclass
class RunSummary:
    scenario: str
    database: str
    ops: int
    seconds: float


def _guard(db_name: str) -> None:
    if not db_name.startswith("dl_"):
        raise ValueError(f"refusing to modify database {db_name!r}: lab databases start with dl_")


def enable_profiler(db: Database[Any], slowms: int = 0) -> None:
    """Profile every operation into a larger capped collection (lab only)."""
    _guard(db.name)
    db.command("profile", 0)
    if "system.profile" in db.list_collection_names():
        db.drop_collection("system.profile")
    db.create_collection("system.profile", capped=True, size=PROFILE_SIZE_BYTES)
    db.command("profile", 1, slowms=slowms)


def seed(client: MongoClient[Any], scenario: Scenario, scale: Scale, seed_value: int) -> None:
    _guard(scenario.database)
    client.drop_database(scenario.database)
    db = client[scenario.database]
    scenario.seed_fn(db, scale, seed_value)


def execute(db: Database[Any], op: Op) -> None:
    coll = db[op["coll"]]
    kind = op["op"]
    if kind == "find":
        cursor = coll.find(op.get("filter", {}), op.get("projection"))
        if op.get("sort"):
            cursor = cursor.sort(op["sort"])
        if op.get("limit"):
            cursor = cursor.limit(op["limit"])
        for _ in cursor:
            pass
    elif kind == "aggregate":
        for _ in coll.aggregate(op["pipeline"]):
            pass
    elif kind == "insert":
        coll.insert_one(dict(op["doc"]))
    elif kind == "update":
        coll.update_one(op["filter"], op["update"])
    else:
        raise ValueError(f"unknown op {kind}")


def run_workload(
    client: MongoClient[Any], scenario: Scenario, scale: Scale, seed_value: int
) -> RunSummary:
    _guard(scenario.database)
    db = client[scenario.database]
    enable_profiler(db)
    rng = random.Random(seed_value * 7919 + int(scenario.sid[1:]))
    start = time.perf_counter()
    n = 0
    for op in scenario.workload_fn(rng, scale):
        execute(db, op)
        n += 1
    db.command("profile", 0)
    return RunSummary(scenario.sid, scenario.database, n, time.perf_counter() - start)


def run_scenario(
    client: MongoClient[Any], sid: str, scale: Scale | None = None, seed_value: int = 1
) -> RunSummary:
    scenario = SCENARIOS[sid.upper()]
    scale = scale or Scale()
    seed(client, scenario, scale, seed_value)
    return run_workload(client, scenario, scale, seed_value)
