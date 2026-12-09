"""The collector works under a read-only role and that role cannot write.

Needs DEPLOYLENS_TEST_AUTH_ADMIN_URI: a root connection to an auth-enabled mongod
(for example the official image with MONGO_INITDB_ROOT_USERNAME/PASSWORD).
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit, urlunsplit

import pytest
from pymongo.errors import OperationFailure

from deploylens.analysis.engine import analyze
from deploylens.collector.collect import CollectOptions, collect, connect
from deploylens.lab.runner import run_scenario
from deploylens.lab.scenarios import Scale

ADMIN_URI = os.environ.get("DEPLOYLENS_TEST_AUTH_ADMIN_URI")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not ADMIN_URI, reason="DEPLOYLENS_TEST_AUTH_ADMIN_URI not set"),
]

READER = "deploylens_reader"
PASSWORD = "reader-test-only"  # test user on a throwaway container


def _reader_uri(admin_uri: str) -> str:
    parts = urlsplit(admin_uri)
    host = parts.netloc.rsplit("@", 1)[-1]
    query = "authSource=admin&directConnection=true"
    return urlunsplit((parts.scheme, f"{READER}:{PASSWORD}@{host}", "/", query, ""))


def test_scan_as_read_only_user() -> None:
    assert ADMIN_URI
    admin = connect(ADMIN_URI)
    run_scenario(admin, "S01", Scale.small(), 5)
    # profiler data exists now; give the reader the documented least-privilege roles
    if admin.admin.command("usersInfo", READER)["users"]:
        admin.admin.command("dropUser", READER)
    admin.admin.command(
        "createUser",
        READER,
        pwd=PASSWORD,
        roles=[{"role": "read", "db": "dl_s01"}, {"role": "clusterMonitor", "db": "admin"}],
    )
    reader = connect(_reader_uri(ADMIN_URI))
    snap = collect(reader, CollectOptions(databases=["dl_s01"], use_get_log=True))
    assert snap.operations, snap.warnings
    assert snap.collections and snap.collections[0].indexes
    assert snap.explains, snap.warnings
    found = {f.rule_id for f in analyze(snap).findings}
    assert "DL001" in found

    with pytest.raises(OperationFailure) as exc:
        reader["dl_s01"]["orders"].insert_one({"x": 1})
    assert exc.value.code == 13  # Unauthorized
    with pytest.raises(OperationFailure):
        reader["dl_s01"]["orders"].create_index("x")
