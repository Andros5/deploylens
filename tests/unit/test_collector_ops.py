from __future__ import annotations

from deploylens.collector.ops import (
    clean_command,
    dedupe_sources,
    from_log_entry,
    from_profiler,
    merge_getmores,
    parse_log_line,
    parse_log_lines,
)
from deploylens.models import Operation


def test_clean_command_drops_session_fields() -> None:
    cmd = {"find": "c", "filter": {"a": 1}, "lsid": {}, "$db": "x", "$clusterTime": {}}
    assert clean_command(cmd) == {"find": "c", "filter": {"a": 1}}


def test_system_and_internal_namespaces_are_ignored() -> None:
    for ns in ("admin.x", "local.oplog.rs", "config.chunks", "db.system.profile", "db.$cmd"):
        assert (
            from_profiler({"ns": ns, "op": "query", "command": {"find": "x"}, "millis": 1}) is None
        )


def test_profiler_document() -> None:
    op = from_profiler(
        {
            "op": "query",
            "ns": "db.c",
            "command": {"find": "c", "filter": {"a": 1}, "lsid": {}},
            "millis": 3,
            "micros": 3456,
            "keysExamined": 10,
            "docsExamined": 5,
            "nreturned": 2,
            "planSummary": "IXSCAN { a: 1 }",
            "hasSortStage": True,
        }
    )
    assert op is not None
    assert op.command_name == "find"
    assert op.millis == 3.456
    assert (op.keys_examined, op.docs_examined, op.n_returned) == (10, 5, 2)
    assert op.has_sort_stage
    assert "lsid" not in op.command


def test_log_entry_and_parse() -> None:
    line = (
        '{"t":{"$date":"2026-12-08T10:00:00.000+00:00"},"s":"I","c":"COMMAND","id":51803,'
        '"msg":"Slow query","attr":{"type":"command","ns":"db.c","command":{"find":"c",'
        '"filter":{"a":{"$numberInt":"1"}}},"planSummary":"COLLSCAN","keysExamined":0,'
        '"docsExamined":1000,"nreturned":1,"durationMillis":12}}'
    )
    entry = parse_log_line(line)
    assert entry is not None
    op = from_log_entry(entry)
    assert op is not None and op.source == "log" and op.millis == 12
    assert op.command["filter"] == {"a": 1}
    assert parse_log_line('{"msg":"Slow query", truncated') is None
    assert parse_log_line('{"msg":"Connection accepted"}') is None
    assert from_log_entry({"msg": "other"}) is None
    assert len(parse_log_lines([line, "", "garbage"])) == 1


def _op(**kw: object) -> Operation:
    base: dict[str, object] = {
        "source": "profiler",
        "ns": "db.c",
        "command_name": "find",
        "command": {},
        "millis": 1.0,
    }
    base.update(kw)
    return Operation(**base)  # type: ignore[arg-type]


def test_merge_getmores_into_opener() -> None:
    opener = _op(cursor_id=7, millis=2.0, n_returned=101, docs_examined=101)
    more = _op(cursor_id=7, millis=3.0, n_returned=50, docs_examined=50, getmores=1)
    orphan = _op(cursor_id=9, millis=1.0, getmores=1)
    merged = merge_getmores([opener, more, orphan])
    assert len(merged) == 2
    assert merged[0].millis == 5.0 and merged[0].n_returned == 151 and merged[0].getmores == 1


def test_dedupe_prefers_profiler() -> None:
    p = [_op(ns="db.a")]
    logs = [_op(ns="db.a", source="log"), _op(ns="db.b", source="log")]
    out = dedupe_sources(p, logs)
    assert [(o.ns, o.source) for o in out] == [("db.a", "profiler"), ("db.b", "log")]
