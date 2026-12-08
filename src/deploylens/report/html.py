"""Render a self-contained HTML report (inline CSS, no scripts, no network)."""

from __future__ import annotations

from collections.abc import Sequence

from jinja2 import Environment, PackageLoader, select_autoescape

from deploylens.analysis.esr import format_keys
from deploylens.models import SEVERITY_ORDER, ScanResult, VerificationReport
from deploylens.report.explain import Explanation


def _env() -> Environment:
    env = Environment(
        loader=PackageLoader("deploylens.report", "templates"),
        autoescape=select_autoescape(["html", "j2"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.globals["fmt"] = format_keys
    return env


def render_html(
    scan: ScanResult,
    verification: VerificationReport | None = None,
    explanations: Sequence[Explanation] = (),
) -> str:
    counts = dict.fromkeys(SEVERITY_ORDER, 0)
    for f in scan.findings:
        counts[f.severity] += 1
    results = {r.rec_id: r for r in verification.results} if verification else {}
    return (
        _env()
        .get_template("report.html.j2")
        .render(
            scan=scan,
            server=scan.server,
            verification=verification,
            results=results,
            verified=sum(1 for r in results.values() if r.verdict == "verified"),
            recs={r.rec_id: r for r in scan.recommendations},
            explanations={e.finding_id: e for e in explanations},
            counts=counts,
        )
    )
