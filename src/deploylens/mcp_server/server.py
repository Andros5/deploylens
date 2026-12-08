"""Read-only MCP server over DeployLens results.

The server exposes the files that ``deploylens analyze`` and ``deploylens verify``
wrote. It never connects to MongoDB, so an assistant using it cannot change a
deployment: every tool is marked read-only and only reads JSON from disk.
Files are re-read on each call, so a new scan shows up without a restart.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from deploylens import __version__
from deploylens.analysis.esr import format_keys
from deploylens.models import SEVERITY_ORDER, ScanResult, VerificationReport

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)

INSTRUCTIONS = (
    "DeployLens diagnoses a MongoDB deployment from its profiler and slow-query log. "
    "Start with `summary`, then `list_findings`. Findings come from deterministic rules; "
    "verdicts come from before/after measurements on a shadow copy. Quote numbers from the "
    "tools exactly and do not claim a fix works unless its verdict is `verified`."
)


@dataclass
class ResultStore:
    scan_path: Path
    verification_path: Path | None = None

    def scan(self) -> ScanResult:
        return ScanResult.model_validate_json(self.scan_path.read_text(encoding="utf-8"))

    def verification(self) -> VerificationReport | None:
        if self.verification_path is None or not self.verification_path.exists():
            return None
        text = self.verification_path.read_text(encoding="utf-8")
        return VerificationReport.model_validate_json(text)


def _verdicts(store: ResultStore) -> dict[str, dict[str, Any]]:
    report = store.verification()
    if report is None:
        return {}
    return {r.rec_id: r.model_dump(mode="json") for r in report.results}


def build_server(store: ResultStore) -> MCPServer:
    server = MCPServer(
        name="deploylens",
        title="DeployLens (read-only)",
        version=__version__,
        instructions=INSTRUCTIONS,
    )

    @server.tool(annotations=READ_ONLY)
    def summary() -> dict[str, Any]:
        """Server, counts of findings by severity and verification verdicts."""
        scan = store.scan()
        by_sev = dict.fromkeys(SEVERITY_ORDER, 0)
        for f in scan.findings:
            by_sev[f.severity] += 1
        verdicts: dict[str, int] = {}
        for v in _verdicts(store).values():
            verdicts[v["verdict"]] = verdicts.get(v["verdict"], 0) + 1
        return {
            "server": scan.server.model_dump(mode="json"),
            "analyzed_at": scan.analyzed_at.isoformat(),
            "findings": len(scan.findings),
            "by_severity": by_sev,
            "query_shapes": len(scan.shapes),
            "recommendations": len(scan.recommendations),
            "verdicts": verdicts,
            "warnings": scan.warnings,
        }

    @server.tool(annotations=READ_ONLY)
    def list_findings(
        severity: str | None = None, rule_id: str | None = None, namespace: str | None = None
    ) -> list[dict[str, Any]]:
        """Findings ranked by severity then impact, optionally filtered."""
        out = []
        for f in store.scan().findings:
            if severity and f.severity != severity:
                continue
            if rule_id and f.rule_id != rule_id:
                continue
            if namespace and f.ns != namespace:
                continue
            out.append(
                {
                    "finding_id": f.finding_id,
                    "rule_id": f.rule_id,
                    "severity": f.severity,
                    "impact": round(f.impact, 3),
                    "ns": f.ns,
                    "title": f.title,
                    "recommendation_ids": f.recommendation_ids,
                }
            )
        return out

    @server.tool(annotations=READ_ONLY)
    def get_finding(finding_id: str) -> dict[str, Any]:
        """One finding with its evidence, recommendations and verification results."""
        scan = store.scan()
        finding = next((f for f in scan.findings if f.finding_id == finding_id), None)
        if finding is None:
            return {"error": f"no finding {finding_id}"}
        verdicts = _verdicts(store)
        recs = [r for r in scan.recommendations if r.rec_id in finding.recommendation_ids]
        return {
            **finding.model_dump(mode="json"),
            "recommendations": [r.model_dump(mode="json") for r in recs],
            "verification": [verdicts[r.rec_id] for r in recs if r.rec_id in verdicts],
        }

    @server.tool(annotations=READ_ONLY)
    def get_shape(shape_id: str) -> dict[str, Any]:
        """Statistics of one query shape: count, P50/P95, plans, examined/returned."""
        for s in store.scan().shapes:
            if s.shape.shape_id == shape_id:
                data = s.model_dump(mode="json", exclude={"samples"})
                data["docs_per_returned"] = round(s.docs_per_returned, 2)
                data["dominant_plan"] = s.dominant_plan
                return data
        return {"error": f"no shape {shape_id}"}

    @server.tool(annotations=READ_ONLY)
    def list_recommendations(kind: str | None = None) -> list[dict[str, Any]]:
        """Recommendations with their verdict when one exists."""
        verdicts = _verdicts(store)
        out = []
        for r in store.scan().recommendations:
            if kind and r.kind != kind:
                continue
            v = verdicts.get(r.rec_id)
            out.append(
                {
                    "rec_id": r.rec_id,
                    "kind": r.kind,
                    "ns": r.ns,
                    "title": r.title,
                    "keys": format_keys(r.keys) if r.keys else None,
                    "verifiable": r.verifiable,
                    "verdict": v["verdict"] if v else None,
                }
            )
        return out

    @server.tool(annotations=READ_ONLY)
    def get_verification(rec_id: str) -> dict[str, Any]:
        """Before/after measurements, confidence interval and verdict for one recommendation."""
        v = _verdicts(store).get(rec_id)
        return v or {"error": f"no verification for {rec_id}; run `deploylens verify`"}

    return server


def serve(store: ResultStore, transport: str = "stdio") -> None:
    server = build_server(store)
    if transport == "streamable-http":
        server.run("streamable-http")
    else:
        server.run("stdio")
