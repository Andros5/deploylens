"""Terminal output with rich."""

from __future__ import annotations

from rich.console import Console
from rich.table import Table

from deploylens.analysis.esr import format_keys
from deploylens.models import ScanResult, VerificationReport

SEVERITY_STYLE = {"critical": "bold red", "high": "red", "medium": "yellow", "low": "dim"}
VERDICT_STYLE = {
    "verified": "green",
    "not_improved": "red",
    "inconclusive": "yellow",
    "not_verifiable": "dim",
    "error": "bold red",
}


def findings_table(scan: ScanResult, verification: VerificationReport | None = None) -> Table:
    results = {r.rec_id: r for r in verification.results} if verification else {}
    recs = {r.rec_id: r for r in scan.recommendations}
    table = Table(title=f"DeployLens · {scan.server.host} · MongoDB {scan.server.version}")
    table.add_column("#", justify="right")
    table.add_column("severity")
    table.add_column("rule", no_wrap=True)
    table.add_column("namespace")
    table.add_column("fix")
    if verification:
        table.add_column("verdict")
        table.add_column("P95 before → after", justify="right")
    for i, f in enumerate(scan.findings, 1):
        rec = recs.get(f.recommendation_ids[0]) if f.recommendation_ids else None
        rec_text = "—"
        if rec:
            if rec.keys:
                rec_text = f"index {format_keys(rec.keys)}"
                if rec.ns != f.ns:
                    rec_text += f" on {rec.ns.split('.', 1)[1]}"
            elif rec.kind == "hide_index":
                rec_text = f"hide {rec.index_name}"
            else:
                rec_text = rec.kind.replace("_", " ")
        row = [
            str(i),
            f"[{SEVERITY_STYLE[f.severity]}]{f.severity}[/]",
            f.rule_id,
            f.ns,
            rec_text,
        ]
        if verification:
            v = results.get(rec.rec_id) if rec else None
            if v:
                row.append(f"[{VERDICT_STYLE[v.verdict]}]{v.verdict.replace('_', ' ')}[/]")
                if v.comparisons:
                    c = v.comparisons[0]
                    if rec and rec.kind == "hide_index" and c.before.plan == c.after.plan:
                        row.append("same plan")
                    else:
                        row.append(f"{c.before.p95_ms:g} → {c.after.p95_ms:g} ms")
                else:
                    row.append("")
            else:
                row += ["", ""]
        table.add_row(*row)
    return table


def print_scan(
    scan: ScanResult,
    verification: VerificationReport | None = None,
    console: Console | None = None,
) -> None:
    console = console or Console()
    if not scan.findings:
        console.print("[green]No findings.[/] The observed workload looks healthy.")
        return
    console.print(findings_table(scan, verification))
    for w in scan.warnings:
        console.print(f"[yellow]warning:[/] {w}")
