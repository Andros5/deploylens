"""Baseline: ask an LLM to diagnose straight from raw profiler entries.

The model gets the same profiler entries DeployLens reads (most expensive
first, truncated to fit a small context), each collection's index list, size
and newest document,
and must answer with problems from the same taxonomy DeployLens uses. This is
the "just paste the logs into a chatbot" approach DeployLens is compared to.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from bson import json_util

from deploylens.report.explain import ChatClient

CATEGORIES: dict[str, str] = {
    "collection_scan": "DL001",
    "inefficient_index": "DL002",
    "in_memory_sort": "DL003",
    "redundant_index": "DL004",
    "unused_index": "DL005",
    "slow_regex": "DL006",
    "unindexed_lookup": "DL007",
    "unbounded_array": "DL008",
    "oversized_documents": "DL009",
    "monotonic_insert_hot_spot": "DL010",
}

SYSTEM = (
    "You are a MongoDB performance expert. From the profiler entries and index lists, list the "
    "performance problems you can see. Answer ONLY with a JSON array of objects "
    '{"problem": <category>, "collection": <collection name>}. Categories: '
    + ", ".join(CATEGORIES)
    + ". Return [] if the workload is healthy."
)

_KEEP = (
    "op",
    "ns",
    "command",
    "keysExamined",
    "docsExamined",
    "nreturned",
    "millis",
    "planSummary",
    "hasSortStage",
    "usedDisk",
    "responseLength",
)


def build_prompt(
    profile_docs: Sequence[Mapping[str, Any]],
    indexes: Mapping[str, Sequence[Mapping[str, Any]]],
    collections: Mapping[str, Mapping[str, Any]] | None = None,
    max_chars: int = 12_000,
) -> str:
    docs = sorted(profile_docs, key=lambda d: -float(d.get("millis", 0)))
    lines: list[str] = []
    used = 0
    for d in docs:
        slim = {k: d[k] for k in _KEEP if k in d}
        if isinstance(slim.get("command"), Mapping):
            slim["command"] = {
                k: v for k, v in slim["command"].items() if k not in ("lsid", "$db", "$clusterTime")
            }
        line = json_util.dumps(slim)[:800]
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line)
    idx = {
        coll: [{"name": i.get("name"), "key": dict(i.get("key", {}))} for i in specs]
        for coll, specs in indexes.items()
    }
    colls = json.dumps(collections or {}, default=str)
    return (
        f"Collections (document count, average size in bytes, newest document):\n{colls}\n\n"
        f"Indexes per collection:\n{json.dumps(idx)}\n\n"
        f"Profiler entries (most expensive first, {len(lines)} of {len(docs)}):\n"
        + "\n".join(lines)
    )


def parse_answer(text: str) -> list[tuple[str, str]]:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    match = re.search(r"\[.*\]", text, re.DOTALL)
    if not match:
        return []
    try:
        items = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    out: set[tuple[str, str]] = set()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        rule = CATEGORIES.get(str(item.get("problem", "")).strip().lower())
        coll = str(item.get("collection", "")).split(".")[-1].strip()
        if rule and coll:
            out.add((rule, coll))
    return sorted(out)


def diagnose(
    client: ChatClient,
    profile_docs: Sequence[Mapping[str, Any]],
    indexes: Mapping[str, Sequence[Mapping[str, Any]]],
    collections: Mapping[str, Mapping[str, Any]] | None = None,
) -> list[tuple[str, str]]:
    return parse_answer(client.complete(SYSTEM, build_prompt(profile_docs, indexes, collections)))
