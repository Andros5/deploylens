"""Index recommendation with the ESR (Equality, Sort, Range) guideline.

MongoDB's guideline for compound indexes:

* equality fields first, in any order among themselves;
* then the sort fields, in the query's sort order and direction, so the index
  returns documents already sorted and no in-memory SORT stage is needed;
* then range fields (`$gt`, `$lt`, `$ne`, `$nin`, `$regex`, `$exists`, ...).

When a range predicate is very selective, putting it before the sort (ERS) can
be faster even though it needs an in-memory sort. DeployLens does not guess:
it proposes ESR and, when both a sort and a range exist, ERS as an alternative,
and the verifier measures which one is better on a shadow copy.

`$in` acts like equality, except when combined with a sort and more than 200
values, where it behaves like a range.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from bson import Regex

from deploylens.analysis.shapes import IN_SORT_MERGE_LIMIT
from deploylens.models import IndexInfo

Role = Literal["equality", "range", "unindexable"]

_RANGE_OPS = frozenset(
    {"$gt", "$gte", "$lt", "$lte", "$ne", "$nin", "$regex", "$exists", "$type", "$mod", "$not"}
)
_UNINDEXABLE_TOP = frozenset({"$where", "$expr", "$text", "$jsonSchema", "$or", "$nor"})


@dataclass(frozen=True)
class Predicates:
    equality: tuple[str, ...]
    range: tuple[str, ...]
    sort: tuple[tuple[str, int], ...]
    unindexable: tuple[str, ...] = field(default_factory=tuple)

    @property
    def indexable(self) -> bool:
        return bool(self.equality or self.range or self.sort)


def classify_value(value: Any, *, has_sort: bool) -> Role:
    """Classify one field's predicate from the raw (non-normalized) filter value."""
    if isinstance(value, re.Pattern | Regex):
        return "range"
    if not isinstance(value, Mapping):
        return "equality"
    ops = [k for k in value if isinstance(k, str) and k.startswith("$")]
    if not ops:
        return "equality"  # an embedded document compared as a whole
    if "$eq" in ops and len(ops) == 1:
        return "equality"
    if "$elemMatch" in ops:
        return "equality"
    if ops == ["$in"] or set(ops) <= {"$in", "$options"}:
        values = value.get("$in")
        if has_sort and isinstance(values, list) and len(values) > IN_SORT_MERGE_LIMIT:
            return "range"
        return "equality"
    if any(op in _RANGE_OPS for op in ops) or "$options" in ops:
        return "range"
    return "unindexable"


def extract_predicates(
    filter_doc: Mapping[str, Any], sort: Sequence[tuple[str, int]] = ()
) -> Predicates:
    """Split a raw filter into equality and range fields (top level and `$and`)."""
    has_sort = bool(sort)
    equality: list[str] = []
    ranges: list[str] = []
    unindexable: list[str] = []

    def visit(doc: Mapping[str, Any]) -> None:
        for key, value in doc.items():
            if key == "$and" and isinstance(value, list):
                for clause in value:
                    if isinstance(clause, Mapping):
                        visit(clause)
                continue
            if key.startswith("$"):
                if key in _UNINDEXABLE_TOP:
                    unindexable.append(key)
                continue
            role = classify_value(value, has_sort=has_sort)
            target = {"equality": equality, "range": ranges, "unindexable": unindexable}[role]
            if key not in target:
                target.append(key)

    visit(filter_doc)
    # A field with both an equality and a range predicate is bounded by the equality.
    ranges = [f for f in ranges if f not in equality]
    return Predicates(
        equality=tuple(sorted(equality)),
        range=tuple(sorted(ranges)),
        sort=tuple((f, 1 if d >= 0 else -1) for f, d in sort),
        unindexable=tuple(unindexable),
    )


def esr_keys(p: Predicates) -> list[tuple[str, int]]:
    """Equality, then sort, then range; each field appears once."""
    keys: list[tuple[str, int]] = [(f, 1) for f in p.equality]
    seen = set(p.equality)
    for f, d in p.sort:
        if f not in seen:
            keys.append((f, d))
            seen.add(f)
    for f in p.range:
        if f not in seen:
            keys.append((f, 1))
            seen.add(f)
    return keys


def ers_keys(p: Predicates) -> list[tuple[str, int]] | None:
    """Equality, then range, then sort. Only meaningful when a sort and a range both exist."""
    sort_fields = {f for f, _ in p.sort}
    if not p.sort or not [f for f in p.range if f not in sort_fields]:
        return None
    keys: list[tuple[str, int]] = [(f, 1) for f in p.equality]
    seen = set(p.equality)
    for f in p.range:
        if f not in seen and f not in sort_fields:
            keys.append((f, 1))
            seen.add(f)
    for f, d in p.sort:
        if f not in seen:
            keys.append((f, d))
            seen.add(f)
    return keys


def _key_tuple(key: Sequence[tuple[str, Any]]) -> tuple[tuple[str, Any], ...]:
    return tuple((f, d) for f, d in key)


def is_prefix(shorter: Sequence[tuple[str, Any]], longer: Sequence[tuple[str, Any]]) -> bool:
    """True if `shorter` is a strict prefix of `longer` (same fields, same directions)."""
    a, b = _key_tuple(shorter), _key_tuple(longer)
    return len(a) < len(b) and b[: len(a)] == a


def covers(existing: Sequence[tuple[str, Any]], wanted: Sequence[tuple[str, int]]) -> bool:
    """True if an existing index already provides `wanted` as a prefix (directions may all flip)."""
    a, b = _key_tuple(wanted), _key_tuple(existing)
    if len(a) > len(b):
        return False
    if b[: len(a)] == a:
        return True
    flipped = tuple((f, -d if isinstance(d, int) else d) for f, d in a)
    return b[: len(a)] == flipped


def eligible_for_redundancy(index: IndexInfo) -> bool:
    """Indexes whose options give them a job beyond lookups are never called redundant."""
    return not (
        index.is_id
        or index.unique
        or index.sparse
        or index.partial
        or index.ttl
        or index.collation
        or index.hidden
        or any(not isinstance(d, int) for _, d in index.key)  # text, hashed, 2dsphere
    )


def redundant_prefix_pairs(indexes: Sequence[IndexInfo]) -> list[tuple[IndexInfo, IndexInfo]]:
    """Pairs (redundant, covering) where the first index is a strict prefix of the second."""
    pairs: list[tuple[IndexInfo, IndexInfo]] = []
    for a in indexes:
        if not eligible_for_redundancy(a):
            continue
        for b in indexes:
            if a is b or b.hidden:
                continue
            if is_prefix(a.key, b.key):
                pairs.append((a, b))
                break
    return pairs


def index_name(keys: Sequence[tuple[str, int]]) -> str:
    """The default name MongoDB gives an index with these keys."""
    return "_".join(f"{f}_{d}" for f, d in keys)


def format_keys(keys: Sequence[tuple[str, Any]]) -> str:
    return "{ " + ", ".join(f"{f}: {d}" for f, d in keys) + " }"
