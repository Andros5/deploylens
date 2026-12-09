"""DeployLens command line."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from deploylens import __version__
from deploylens.models import ScanResult, Snapshot, VerificationReport

app = typer.Typer(
    name="deploylens",
    help="Diagnose a MongoDB deployment, recommend fixes and prove them on a shadow copy.",
    no_args_is_help=True,
    add_completion=False,
)
lab_app = typer.Typer(help="Local Docker lab with seeded problem scenarios.", no_args_is_help=True)
app.add_typer(lab_app, name="lab")

console = Console()
err = Console(stderr=True)

LAB_URI = "mongodb://localhost:27017/?directConnection=true"
SHADOW_URI = "mongodb://localhost:27030/?directConnection=true"
DEFAULT_OUT = Path("deploylens-out")

UriArg = Annotated[
    str | None,
    typer.Argument(help="Target connection string; same as --uri.", show_default=False),
]
UriOpt = Annotated[
    str,
    typer.Option("--uri", envvar="DEPLOYLENS_URI", help="Target connection string (read only)."),
]
OutOpt = Annotated[Path, typer.Option("--out", "-o", help="Output directory.")]
ScanOpt = Annotated[Path, typer.Option("--scan", help="scan.json written by `scan`/`analyze`.")]
VerOpt = Annotated[
    Path | None, typer.Option("--verification", help="verification.json written by `verify`.")
]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _load_scan(path: Path) -> ScanResult:
    if not path.exists():
        err.print(f"[red]{path} not found.[/] Run `deploylens scan` first.")
        raise typer.Exit(2)
    return ScanResult.model_validate_json(path.read_text(encoding="utf-8"))


def _load_verification(path: Path | None) -> VerificationReport | None:
    if path is None or not path.exists():
        return None
    return VerificationReport.model_validate_json(path.read_text(encoding="utf-8"))


def _progress(msg: str) -> None:
    err.print(f"[dim]· {msg}[/]")


@app.command()
def version() -> None:
    """Print the version."""
    console.print(f"deploylens {__version__}")


@app.command()
def scan(
    target: UriArg = None,
    uri: UriOpt = LAB_URI,
    db: Annotated[
        list[str] | None, typer.Option("--db", help="Database to scan (repeatable).")
    ] = None,
    since_minutes: Annotated[
        int | None, typer.Option("--since", help="Only operations from the last N minutes.")
    ] = None,
    log_file: Annotated[
        Path | None, typer.Option("--log-file", help="mongod JSON log file to read.")
    ] = None,
    get_log: Annotated[
        bool, typer.Option(help="Also read the last 1024 log lines with getLog.")
    ] = True,
    redact: Annotated[
        bool, typer.Option(help="Replace literal values in captured queries by type tokens.")
    ] = False,
    out: OutOpt = DEFAULT_OUT,
) -> None:
    """Collect (read only) and analyze. Writes snapshot.json and scan.json."""
    from deploylens.analysis.engine import analyze
    from deploylens.collector.collect import CollectOptions, collect, connect
    from deploylens.report.terminal import print_scan

    client = connect(target or uri)
    since = datetime.now(UTC) - timedelta(minutes=since_minutes) if since_minutes else None
    options = CollectOptions(
        databases=list(db or []),
        since=since,
        log_file=str(log_file) if log_file else None,
        use_get_log=get_log,
        redact=redact,
    )
    with console.status("collecting"):
        snapshot = collect(client, options)
    result = analyze(snapshot)
    _write(out / "snapshot.json", snapshot.model_dump_json(indent=1))
    _write(out / "scan.json", result.model_dump_json(indent=1))
    for w in snapshot.warnings:
        err.print(f"[yellow]warning:[/] {w}")
    print_scan(result, console=console)
    console.print(
        f"{len(snapshot.operations)} operations, {len(result.shapes)} shapes → {out / 'scan.json'}"
    )


@app.command()
def analyze(
    snapshot: Annotated[Path, typer.Argument(help="snapshot.json from `scan`.")],
    out: OutOpt = DEFAULT_OUT,
) -> None:
    """Re-run the analysis offline on a saved snapshot."""
    from deploylens.analysis.engine import analyze as run_analysis
    from deploylens.report.terminal import print_scan

    snap = Snapshot.model_validate_json(snapshot.read_text(encoding="utf-8"))
    result = run_analysis(snap)
    _write(out / "scan.json", result.model_dump_json(indent=1))
    print_scan(result, console=console)


@app.command()
def verify(
    uri: UriOpt = LAB_URI,
    shadow: Annotated[
        str, typer.Option("--shadow", envvar="DEPLOYLENS_SHADOW_URI", help="Shadow server.")
    ] = SHADOW_URI,
    scan_path: ScanOpt = DEFAULT_OUT / "scan.json",
    rec: Annotated[
        list[str] | None, typer.Option("--rec", help="Only these recommendation ids.")
    ] = None,
    rounds: Annotated[int, typer.Option(help="Interleaved measurement rounds.")] = 10,
    max_docs: Annotated[int, typer.Option(help="Max documents copied per collection.")] = 500_000,
    out: OutOpt = DEFAULT_OUT,
) -> None:
    """Measure each recommendation before/after on a shadow copy. The target is only read."""
    from deploylens.collector.collect import connect
    from deploylens.report.terminal import print_scan
    from deploylens.verify.shadow import SameServerError
    from deploylens.verify.verifier import VerifyOptions, verify_all

    result = _load_scan(scan_path)
    try:
        report = verify_all(
            connect(uri),
            connect(shadow),
            result,
            VerifyOptions(rounds=rounds, max_docs=max_docs),
            rec_ids=rec,
            progress=_progress,
        )
    except SameServerError as exc:
        err.print(f"[red]{exc}[/]")
        raise typer.Exit(2) from exc
    _write(out / "verification.json", report.model_dump_json(indent=1))
    print_scan(result, report, console=console)


@app.command()
def report(
    scan_path: ScanOpt = DEFAULT_OUT / "scan.json",
    verification: VerOpt = DEFAULT_OUT / "verification.json",
    llm: Annotated[
        bool, typer.Option(help="Explain findings with an OpenAI-compatible LLM (local Ollama).")
    ] = False,
    llm_url: Annotated[
        str, typer.Option(envvar="DEPLOYLENS_LLM_URL", help="Chat API base URL.")
    ] = "http://localhost:11434/v1",
    llm_model: Annotated[str, typer.Option(envvar="DEPLOYLENS_LLM_MODEL")] = "qwen3.5:2b",
    llm_timeout: Annotated[
        float, typer.Option(help="Seconds per LLM answer (CPU-only machines are slow).")
    ] = 120.0,
    out: Annotated[Path, typer.Option("--out", "-o")] = DEFAULT_OUT / "report.html",
) -> None:
    """Write a self-contained HTML report."""
    from deploylens.report.explain import OpenAICompatibleClient, explain_findings
    from deploylens.report.html import render_html

    result = _load_scan(scan_path)
    ver = _load_verification(verification)
    client = None
    if llm:
        candidate = OpenAICompatibleClient(
            llm_url,
            llm_model,
            api_key=os.environ.get("DEPLOYLENS_LLM_API_KEY"),
            timeout=llm_timeout,
        )
        if candidate.available():
            client = candidate
        else:
            err.print(f"[yellow]No LLM at {llm_url}; using template explanations.[/]")
    verdicts = {r.rec_id: r for r in ver.results} if ver else {}
    with console.status("explaining findings"):
        explanations = explain_findings(result.findings, result.recommendations, verdicts, client)
    rejected = [e for e in explanations if e.note]
    for e in rejected:
        err.print(f"[dim]{e.finding_id}: {e.note}[/]")
    _write(out, render_html(result, ver, explanations))
    used = sum(1 for e in explanations if e.source == "llm")
    console.print(f"Report → {out} ({used}/{len(explanations)} explanations by the LLM)")


@app.command()
def apply(
    uri: UriOpt = LAB_URI,
    scan_path: ScanOpt = DEFAULT_OUT / "scan.json",
    verification: VerOpt = DEFAULT_OUT / "verification.json",
    rec: Annotated[
        list[str] | None, typer.Option("--rec", help="Only these recommendation ids.")
    ] = None,
    force: Annotated[bool, typer.Option(help="Also apply changes that are not verified.")] = False,
    dry_run: Annotated[bool, typer.Option(help="Show and log, change nothing.")] = False,
    audit_log: Annotated[Path, typer.Option()] = DEFAULT_OUT / "audit.jsonl",
) -> None:
    """Apply verified index changes to the TARGET after typing each namespace to confirm."""
    from deploylens.collector.collect import connect
    from deploylens.verify.apply import PlannedChange, apply_changes, plan_changes

    result = _load_scan(scan_path)
    ver = _load_verification(verification)
    planned, skipped = plan_changes(result, ver, rec, force)
    for s in skipped:
        console.print(f"[dim]skip {s.rec_id}: {s.reason}[/]")
    if not planned:
        console.print("Nothing to apply.")
        return

    def confirm(change: PlannedChange) -> bool:
        console.print(f"\n[bold]{change.rec_id}[/] {change.description} (verdict {change.verdict})")
        console.print(f"[dim]undo: {change.undo}[/]")
        typed = typer.prompt(f"Type the namespace {change.ns} to apply, anything else to skip")
        return bool(typed.strip() == change.ns)

    applied = apply_changes(connect(uri), planned, audit_log, confirm, dry_run=dry_run)
    for a in applied:
        mark = "[green]✓[/]" if a.ok else "[yellow]·[/]"
        console.print(f"{mark} {a.change.rec_id}: {a.message}")
    console.print(f"Audit log → {audit_log}")


@app.command()
def mcp(
    scan_path: ScanOpt = DEFAULT_OUT / "scan.json",
    verification: VerOpt = DEFAULT_OUT / "verification.json",
    transport: Annotated[str, typer.Option(help="stdio or streamable-http")] = "stdio",
) -> None:
    """Serve the results read-only over MCP (no database access)."""
    from deploylens.mcp_server.server import ResultStore, serve

    if not scan_path.exists():
        err.print(f"[red]{scan_path} not found.[/]")
        raise typer.Exit(2)
    serve(
        ResultStore(scan_path.resolve(), verification.resolve() if verification else None),
        transport,
    )


@app.command()
def doctor(
    target: UriArg = None,
    uri: UriOpt = LAB_URI,
    llm_url: Annotated[
        str, typer.Option(envvar="DEPLOYLENS_LLM_URL")
    ] = "http://localhost:11434/v1",
) -> None:
    """Check the connection, server version, profiler and optional tools."""
    from pymongo.errors import PyMongoError

    from deploylens.collector.collect import connect, server_info
    from deploylens.report.explain import OpenAICompatibleClient

    ok = True
    try:
        client = connect(target or uri)
        info = server_info(client)
        console.print(f"[green]✓[/] connected: MongoDB {info.version} ({info.topology})")
        major = int(info.version.split(".")[0])
        if major < 8:
            console.print(
                "[yellow]![/] DeployLens is tested on 8.0 and 9.0; shape hashes need 8.0+"
            )
        status = client.admin.command("connectionStatus", showPrivileges=True)
        roles = [r["role"] for r in status["authInfo"].get("authenticatedUserRoles", [])]
        console.print(f"[green]✓[/] roles: {', '.join(roles) or 'none (auth disabled)'}")
        names = [n for n in client.list_database_names() if n not in ("admin", "local", "config")]
        for name in names:
            level = client[name].command("profile", -1).get("was", 0)
            hint = "" if level else "  (enable with db.setProfilingLevel(1, {slowms: 50}))"
            console.print(f"  profiler {name}: level {level}{hint}")
    except PyMongoError as exc:
        ok = False
        console.print(f"[red]✗[/] MongoDB: {exc}")
    docker = shutil.which("docker")
    if docker:
        mem = docker_memory_bytes()
        gib = f"{mem / 1024**3:.1f} GiB" if mem else "unknown"
        console.print(f"[green]✓[/] docker found, memory for containers: {gib}")
        if mem and mem < SMALL_SCALE_BELOW_BYTES:
            console.print(
                "[yellow]![/] under 4 GiB for Docker: `lab demo` will use --small data. The lab "
                "itself peaks at about 0.9 GB (target 640 MB + shadow 230 MB)."
            )
    else:
        console.print("[dim]·[/] docker not found (the lab is unavailable)")
    llm_ok = OpenAICompatibleClient(llm_url).available()
    console.print(
        f"{'[green]✓[/]' if llm_ok else '[dim]·[/]'} LLM at {llm_url}: "
        f"{'reachable' if llm_ok else 'not reachable (templates will be used)'}"
    )
    if not ok:
        raise typer.Exit(1)


# ---------------------------------------------------------------- lab

SMALL_SCALE_BELOW_BYTES = 4 * 1024**3


def docker_memory_bytes() -> int | None:
    """Memory available to Docker (the WSL2 VM on Windows), or None if unknown."""
    if not shutil.which("docker"):
        return None
    try:
        out = subprocess.run(
            ["docker", "info", "--format", "{{.MemTotal}}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        ).stdout.strip()
        return int(out)
    except (subprocess.SubprocessError, ValueError, OSError):
        return None


def _compose(*args: str) -> None:
    compose = resources.files("deploylens.lab").joinpath("compose.yaml")
    with resources.as_file(compose) as path:
        cmd = ["docker", "compose", "-f", str(path), *args]
        err.print(f"[dim]$ {' '.join(cmd)}[/]")
        code = subprocess.call(cmd)
    if code:
        raise typer.Exit(code)


@lab_app.command("up")
def lab_up(
    replica: Annotated[bool, typer.Option(help="Three-node replica set (needs ~1.5 GB).")] = False,
    mongo_version: Annotated[str, typer.Option("--mongo-version", envvar="MONGO_VERSION")] = "9.0",
) -> None:
    """Start the lab target (27017) and the shadow (27030)."""
    os.environ["MONGO_VERSION"] = mongo_version
    _compose(*(["--profile", "replica"] if replica else []), "up", "-d", "--wait")
    _wait_for_primary(LAB_URI)


def _wait_for_primary(uri: str, timeout_s: float = 90.0) -> None:
    from pymongo.errors import PyMongoError

    from deploylens.collector.collect import connect

    client = connect(uri)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if client.admin.command("hello").get("isWritablePrimary"):
                console.print("[green]✓[/] lab primary ready on localhost:27017, shadow on :27030")
                return
        except PyMongoError:
            pass
        time.sleep(1)
    err.print("[red]The lab replica set has no primary yet.[/] Try `deploylens lab up` again.")
    raise typer.Exit(1)


@lab_app.command("down")
def lab_down(
    volumes: Annotated[bool, typer.Option("--volumes", help="Also delete the lab data.")] = False,
) -> None:
    """Stop the lab."""
    _compose("--profile", "replica", "down", *(["--volumes"] if volumes else []))


@lab_app.command("list")
def lab_list() -> None:
    """List the scenarios and what DeployLens should find."""
    from rich.table import Table

    from deploylens.lab.scenarios import SCENARIOS

    table = Table()
    for col in ("id", "database", "scenario", "expected"):
        table.add_column(col)
    for sid, sc in SCENARIOS.items():
        exp = ", ".join(f"{e.rule_id} {e.collection}" for e in sc.expected) or "nothing (control)"
        table.add_row(sid, sc.database, sc.title, exp)
    console.print(table)


@lab_app.command("run")
def lab_run(
    scenarios: Annotated[
        list[str] | None, typer.Argument(help="Scenario ids; default all.")
    ] = None,
    uri: UriOpt = LAB_URI,
    small: Annotated[bool, typer.Option(help="Smaller data for slow machines.")] = False,
    seed: Annotated[int, typer.Option()] = 42,
) -> None:
    """Seed scenarios and replay their workload with the profiler on."""
    from deploylens.collector.collect import connect
    from deploylens.lab.runner import run_scenario
    from deploylens.lab.scenarios import SCENARIOS, Scale

    client = connect(uri)
    scale = Scale.small() if small else Scale()
    for sid in scenarios or list(SCENARIOS):
        if sid not in SCENARIOS:
            err.print(f"[red]unknown scenario {sid}[/]")
            raise typer.Exit(2)
        t = time.perf_counter()
        summary = run_scenario(client, sid, scale, seed)
        console.print(
            f"{sid} {SCENARIOS[sid].title}: {summary.ops} ops in {time.perf_counter() - t:.1f}s"
        )


@lab_app.command("demo")
def lab_demo(
    small: Annotated[
        bool | None,
        typer.Option(
            "--small/--full", help="Data size. Default: small when Docker has under 4 GiB."
        ),
    ] = None,
    rounds: Annotated[int, typer.Option()] = 6,
    llm: Annotated[
        bool, typer.Option(help="Explain findings with the local LLM once measuring is done.")
    ] = True,
    out: OutOpt = DEFAULT_OUT,
) -> None:
    """End to end: lab up, all scenarios, scan, verify, report."""
    if small is None:
        mem = docker_memory_bytes()
        small = bool(mem and mem < SMALL_SCALE_BELOW_BYTES)
        if small:
            err.print("[dim]Docker has under 4 GiB: using --small data.[/]")
    lab_up(replica=False, mongo_version=os.environ.get("MONGO_VERSION", "9.0"))
    lab_run(scenarios=None, uri=LAB_URI, small=small, seed=42)
    from deploylens.lab.scenarios import SCENARIOS

    scan(
        target=None,
        uri=LAB_URI,
        db=[s.database for s in SCENARIOS.values()],
        since_minutes=None,
        log_file=None,
        get_log=False,
        redact=False,
        out=out,
    )
    verify(
        uri=LAB_URI,
        shadow=SHADOW_URI,
        scan_path=out / "scan.json",
        rec=None,
        rounds=rounds,
        max_docs=500_000,
        out=out,
    )
    report(
        scan_path=out / "scan.json",
        verification=out / "verification.json",
        llm=llm,
        llm_url=os.environ.get("DEPLOYLENS_LLM_URL", "http://localhost:11434/v1"),
        llm_model=os.environ.get("DEPLOYLENS_LLM_MODEL", "qwen3.5:2b"),
        llm_timeout=120.0,
        out=out / "report.html",
    )


@app.command("eval")
def evaluate(
    uri: UriOpt = LAB_URI,
    shadow: Annotated[str, typer.Option("--shadow", envvar="DEPLOYLENS_SHADOW_URI")] = SHADOW_URI,
    seeds: Annotated[str, typer.Option(help="Comma-separated held-out seeds.")] = "101,202,303",
    small: Annotated[bool, typer.Option()] = False,
    verify_fixes: Annotated[bool, typer.Option("--verify/--no-verify")] = True,
    baseline: Annotated[
        bool, typer.Option(help="Also run the 'LLM reads raw logs' baseline.")
    ] = False,
    llm_url: Annotated[
        str, typer.Option(envvar="DEPLOYLENS_LLM_URL")
    ] = "http://localhost:11434/v1",
    llm_model: Annotated[str, typer.Option(envvar="DEPLOYLENS_LLM_MODEL")] = "qwen3.5:2b",
    baseline_only: Annotated[
        Path | None,
        typer.Option(
            "--baseline-only",
            help="Only run the LLM baseline on packs saved by an earlier run (no MongoDB needed).",
        ),
    ] = None,
    out: OutOpt = Path("eval/results"),
) -> None:
    """Measure precision/recall per rule on held-out seeds, and the verified share."""
    from deploylens.evaluation.harness import EvalOptions, run_baseline_only, run_evaluation

    if baseline_only is not None:
        run_baseline_only(
            baseline_only,
            EvalOptions(
                seeds=[int(x) for x in seeds.split(",") if x.strip()],
                llm_url=llm_url,
                llm_model=llm_model,
            ),
            out,
            console,
        )
        return

    options = EvalOptions(
        seeds=[int(s) for s in seeds.split(",") if s.strip()],
        small=small,
        verify=verify_fixes,
        baseline=baseline,
        llm_url=llm_url,
        llm_model=llm_model,
    )
    run_evaluation(uri, shadow, options, out, progress=_progress, console=console)


@app.command("eval-external")
def evaluate_external(
    uri: UriOpt = LAB_URI,
    shadow: Annotated[str, typer.Option("--shadow", envvar="DEPLOYLENS_SHADOW_URI")] = SHADOW_URI,
    ops: Annotated[int, typer.Option("--ops", help="Workload operations.")] = 3000,
    seed: Annotated[int, typer.Option(help="Seed for literals and order.")] = 2026,
    slowms: Annotated[int, typer.Option(help="Profiler slowms during the workload.")] = 0,
    verify_fixes: Annotated[bool, typer.Option("--verify/--no-verify")] = True,
    allow_remote: Annotated[
        bool, typer.Option(help="Allow a non-local target. It is written to.")
    ] = False,
    rescore: Annotated[
        Path | None,
        typer.Option(
            help="Score this scan.json (e.g. from an older version, via `analyze` on the "
            "saved snapshot.json) against the ground truth in --out. No MongoDB needed."
        ),
    ] = None,
    out: OutOpt = Path("eval/external"),
) -> None:
    """Score DeployLens on MongoDB's sample datasets with queries from MongoDB's own code.

    The target must be a throwaway mongod with the sample archive restored: the workload
    writes to it and the ground-truth oracle builds and drops indexes on it.
    """
    from deploylens.evaluation.external import ExternalOptions, run_external
    from deploylens.evaluation.external import rescore as rescore_scan

    if rescore is not None:
        res = rescore_scan(out / "results.json", rescore, rescore.parent)
        s = res["score"]
        console.print(f"TP {s['tp']}  FP {s['fp']}  FN {s['fn']}  TN {s['tn']}")
        return
    options = ExternalOptions(
        n_ops=ops, seed=seed, slowms=slowms, verify=verify_fixes, allow_remote=allow_remote
    )
    try:
        res = run_external(uri, shadow, options, out, progress=_progress)
    except ValueError as exc:
        err.print(f"[red]{exc}[/]")
        raise typer.Exit(2) from exc
    s = res["score"]
    console.print(
        f"TP {s['tp']}  FP {s['fp']}  FN {s['fn']}  TN {s['tn']}  -> {out / 'results.md'}"
    )


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
