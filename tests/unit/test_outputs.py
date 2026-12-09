"""Apply planning, explanations, HTML report, MCP tools, scoring and the LLM baseline parser."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from deploylens.evaluation.baseline import build_prompt, parse_answer
from deploylens.evaluation.scoring import per_rule, score, score_keys, totals
from deploylens.lab.scenarios import SCENARIOS
from deploylens.mcp_server.server import ResultStore, build_server
from deploylens.models import ScanResult, VerificationReport
from deploylens.report.explain import (
    explain_findings,
    facts_for,
    template_text,
    unsupported_numbers,
)
from deploylens.report.html import render_html
from deploylens.verify.apply import plan_changes

RESULTS = Path(__file__).parent.parent / "fixtures" / "results"


@pytest.fixture(scope="module")
def scan() -> ScanResult:
    return ScanResult.model_validate_json((RESULTS / "scan.json").read_text())


@pytest.fixture(scope="module")
def ver() -> VerificationReport:
    return VerificationReport.model_validate_json((RESULTS / "verification.json").read_text())


# ------------------------------------------------------------------ apply


def test_plan_only_verified_by_default(scan: ScanResult, ver: VerificationReport) -> None:
    planned, skipped = plan_changes(scan, ver)
    verdicts = {r.rec_id: r.verdict for r in ver.results}
    assert planned
    assert all(verdicts[p.rec_id] == "verified" for p in planned)
    assert all(p.action in ("create_index", "hide_index") for p in planned)
    assert any("advisory" in s.reason for s in skipped)
    for p in planned:
        assert ("dropIndex" if p.action == "create_index" else "unhideIndex") in p.undo


def test_plan_without_verification_needs_force(scan: ScanResult) -> None:
    planned, skipped = plan_changes(scan, None)
    assert planned == []
    assert any("unverified" in s.reason for s in skipped)
    forced, _ = plan_changes(scan, None, force=True)
    assert forced


def test_plan_filters_by_id(scan: ScanResult, ver: VerificationReport) -> None:
    planned, _ = plan_changes(scan, ver)
    one = planned[0].rec_id
    only, _ = plan_changes(scan, ver, rec_ids=[one])
    assert [p.rec_id for p in only] == [one]


# ------------------------------------------------------------------ explanations


class FakeLLM:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.calls = 0

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        assert "Facts" in user
        return self.answer


def test_unsupported_numbers() -> None:
    facts = {"evidence": {"p95_ms": 21.48, "executions": 300}}
    assert unsupported_numbers("P95 is 21.5 ms over 300 runs", facts) == []
    assert unsupported_numbers("P95 is 21.48 ms", facts) == []
    assert unsupported_numbers("P95 is 99 ms", facts) == ["99"]


def test_llm_text_accepted_only_when_numbers_check(
    scan: ScanResult, ver: VerificationReport
) -> None:
    verdicts = {r.rec_id: r for r in ver.results}
    finding = next(f for f in scan.findings if f.rule_id == "DL001")
    good = FakeLLM("<think>hm</think>This query scans the **whole** collection; add an index.")
    out = explain_findings([finding], scan.recommendations, verdicts, good)
    assert out[0].source == "llm" and "think" not in out[0].text and "*" not in out[0].text
    bad = FakeLLM("It got 12345% faster.")
    out = explain_findings([finding], scan.recommendations, verdicts, bad)
    assert out[0].source == "template" and "12345" in out[0].note
    empty = FakeLLM("<think>only thoughts</think>")
    assert (
        explain_findings([finding], scan.recommendations, verdicts, empty)[0].source == "template"
    )


def test_template_and_facts(scan: ScanResult, ver: VerificationReport) -> None:
    verdicts = {r.rec_id: r for r in ver.results}
    finding = next(f for f in scan.findings if f.rule_id == "DL001")
    v = verdicts[finding.recommendation_ids[0]]
    text = template_text(finding, scan.recommendations, v)
    assert "P95 went from" in text
    facts = facts_for(finding, scan.recommendations, v)
    assert facts["verification"]["verdict"] == v.verdict
    # the template itself must pass the number check
    assert unsupported_numbers(text, facts) == []


# ------------------------------------------------------------------ report


def test_html_is_self_contained(scan: ScanResult, ver: VerificationReport) -> None:
    exp = explain_findings(scan.findings, scan.recommendations, {r.rec_id: r for r in ver.results})
    html = render_html(scan, ver, exp)
    assert html.startswith("<!DOCTYPE html>")
    assert "<script" not in html and "http://" not in html and "https://" not in html
    for f in scan.findings:
        assert f.finding_id in html
    assert "verified" in html


def test_html_escapes(scan: ScanResult) -> None:
    hostile = scan.model_copy(deep=True)
    hostile.findings[0].summary = "<img src=x onerror=alert(1)>"
    html = render_html(hostile)
    assert "<img src=x" not in html


# ------------------------------------------------------------------ MCP


def test_mcp_tools_are_read_only(tmp_path: Path) -> None:
    server = build_server(ResultStore(RESULTS / "scan.json", RESULTS / "verification.json"))

    async def run() -> None:
        tools = await server.list_tools()
        assert {t.name for t in tools} == {
            "summary",
            "list_findings",
            "get_finding",
            "get_shape",
            "list_recommendations",
            "get_verification",
        }
        assert all(t.annotations and t.annotations.read_only_hint for t in tools)
        summary = await server.call_tool("summary", {})
        body = json.loads(summary.content[0].text)  # type: ignore[union-attr]
        assert body["findings"] > 0
        missing = await server.call_tool("get_finding", {"finding_id": "nope"})
        assert "error" in missing.content[0].text  # type: ignore[union-attr]

    asyncio.run(run())


# ------------------------------------------------------------------ scoring and baseline


def test_scoring() -> None:
    s05 = SCENARIOS["S05"]
    s = score(s05, 1, [("DL007", "customers"), ("DL001", "customers"), ("DL008", "orders")])
    assert s.tp == [("DL007", "customers")]
    assert s.fp == [("DL008", "orders")]  # DL001 on customers is an acceptable side effect
    assert s.fn == []
    assert score_keys(s05, [("orders", (("customerId", 1),))]) == (1, 1)
    m = per_rule([s])
    assert m["DL007"].precision == 1.0 and m["DL008"].precision == 0.0
    t = totals([s])
    assert (t.tp, t.fp, t.fn) == (1, 1, 0)


def test_baseline_parse_and_prompt() -> None:
    answer = (
        'Sure. <think>x</think> [{"problem": "collection_scan", "collection": "db.orders"},'
        ' {"problem": "made_up", "collection": "x"}]'
    )
    assert parse_answer(answer) == [("DL001", "orders")]
    assert parse_answer("no json here") == []
    assert parse_answer("[not json") == []
    prompt = build_prompt(
        [{"op": "query", "ns": "db.o", "command": {"find": "o", "lsid": 1}, "millis": 5}],
        {"o": [{"name": "_id_", "key": {"_id": 1}}]},
    )
    assert "lsid" not in prompt and "_id_" in prompt


def test_run_baseline_with_fake_model() -> None:
    from rich.console import Console

    from deploylens.evaluation.harness import EvalOptions, run_baseline

    packs = [{"sid": "S01", "seed": 1, "profile": [], "indexes": {}, "collections": {}}]

    class Fake:
        calls = 0

        def complete(self, system: str, user: str) -> str:
            Fake.calls += 1
            assert "Profiler entries" in user
            return '[{"problem": "collection_scan", "collection": "orders"}]'

    fake = Fake()
    scores = run_baseline(packs, EvalOptions(), lambda m: None, Console(), client=fake)
    assert scores[0].tp == [("DL001", "orders")] and fake.calls == 1
    assert "seconds" in packs[0]


def test_openai_client_disables_thinking_and_falls_back() -> None:
    import httpx

    from deploylens.report.explain import OpenAICompatibleClient

    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if "reasoning_effort" in body and len(seen) == 1:
            return httpx.Response(400, json={"error": "unknown field"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    client = OpenAICompatibleClient("http://llm.test/v1")
    client._http = httpx.Client(transport=httpx.MockTransport(handler))
    assert client.complete("s", "u") == "ok"
    assert seen[0]["reasoning_effort"] == "none" and "reasoning_effort" not in seen[1]
    assert client.complete("s", "u") == "ok" and "reasoning_effort" not in seen[2]


def test_clean_keeps_names_and_claims_are_checked(
    scan: ScanResult, ver: VerificationReport
) -> None:
    from deploylens.report.explain import _clean, unsupported_claims

    assert _clean("Create **index** on dl_s09.orders, hide _status_1_") == (
        "Create index on dl_s09.orders, hide status_1"
    )
    verdicts = {r.rec_id: r for r in ver.results}
    lonely = next(f for f in scan.findings if not f.recommendation_ids)
    facts = facts_for(lonely, scan.recommendations, None)
    assert facts["recommendations"].startswith("none")
    assert unsupported_claims("Create a new index on email.", facts)
    assert not unsupported_claims("No automatic fix is proposed.", facts)
    bad = FakeLLM("Add an index on the email field to fix it.")
    out = explain_findings([lonely], scan.recommendations, verdicts, bad)
    assert out[0].source == "template" and "no index is recommended" in out[0].note
    dl001 = next(f for f in scan.findings if f.rule_id == "DL001" and f.recommendation_ids)
    f2 = facts_for(dl001, scan.recommendations, None)
    assert unsupported_claims("Hide dl_s99.nothing now.", f2) == ["unknown name dl_s99.nothing"]
    leak = "The index is unused. No automatic fix is proposed and do not suggest one."
    assert any("repeats an instruction" in p for p in unsupported_claims(leak, f2))


def test_hide_index_template_mentions_plan_not_latency(
    scan: ScanResult, ver: VerificationReport
) -> None:
    verdicts = {r.rec_id: r for r in ver.results}
    f = next(f for f in scan.findings if f.rule_id == "DL004")
    v = verdicts[f.recommendation_ids[0]]
    assert "same plan" in template_text(f, scan.recommendations, v)
    assert "p95_before_ms" not in facts_for(f, scan.recommendations, v)["verification"]
