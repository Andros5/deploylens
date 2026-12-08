"""Copy the collections a recommendation touches from the target to a shadow server.

The target is only read. All index changes happen on the shadow, which must be
a different `mongod` (DeployLens checks the process identity, not just the URI).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pymongo import MongoClient
from pymongo.errors import OperationFailure

Client = MongoClient[dict[str, Any]]

_INDEX_OPTIONS = ("unique", "sparse", "partialFilterExpression", "collation", "hidden")


class SameServerError(RuntimeError):
    """The shadow and the target are the same mongod process."""


def server_identity(client: Client) -> tuple[str, int]:
    status = client.admin.command("serverStatus", repl=0, metrics=0, locks=0, wiredTiger=0)
    return str(status.get("host")), int(status.get("pid", 0))


def ensure_distinct(target: Client, shadow: Client) -> None:
    if server_identity(target) == server_identity(shadow):
        raise SameServerError(
            "The shadow URI points to the target server. Verification creates and hides indexes, "
            "so it needs a separate mongod (for example `deploylens lab up` starts one on port "
            "27030)."
        )


@dataclass
class CopyReport:
    ns: str
    docs: int
    indexes: int
    truncated: bool


def copy_collection(
    target: Client, shadow: Client, ns: str, max_docs: int, batch: int = 1_000
) -> CopyReport:
    db_name, coll_name = ns.split(".", 1)
    source = target[db_name][coll_name]
    dest_db = shadow[db_name]
    dest_db.drop_collection(coll_name)
    dest = dest_db[coll_name]

    copied = 0
    buf: list[Mapping[str, Any]] = []
    for doc in source.find({}, batch_size=batch).limit(max_docs):
        buf.append(doc)
        if len(buf) >= batch:
            dest.insert_many(buf, ordered=False)
            copied += len(buf)
            buf = []
    if buf:
        dest.insert_many(buf, ordered=False)
        copied += len(buf)
    if copied == 0:
        dest_db.create_collection(coll_name)

    n_indexes = 0
    for spec in source.list_indexes():
        if spec["name"] == "_id_":
            continue
        options = {k: spec[k] for k in _INDEX_OPTIONS if k in spec}
        # TTL indexes would delete copied documents on the shadow: copy them as plain indexes.
        try:
            dest.create_index(list(spec["key"].items()), name=spec["name"], **options)
            n_indexes += 1
        except OperationFailure:
            continue
    total = source.estimated_document_count()
    return CopyReport(ns=ns, docs=copied, indexes=n_indexes, truncated=copied < total)


def drop_shadow_namespace(shadow: Client, ns: str) -> None:
    db_name, coll_name = ns.split(".", 1)
    shadow[db_name].drop_collection(coll_name)
