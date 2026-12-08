from __future__ import annotations

import shutil
from pathlib import Path

from typer.testing import CliRunner

from deploylens.cli import app

FIX = Path(__file__).parent.parent / "fixtures"
runner = CliRunner()


def test_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0 and "deploylens" in result.output


def test_lab_list() -> None:
    result = runner.invoke(app, ["lab", "list"])
    assert result.exit_code == 0
    assert "S01" in result.output and "S13" in result.output


def test_analyze_then_report(tmp_path: Path) -> None:
    result = runner.invoke(
        app, ["analyze", str(FIX / "snapshots" / "S01.json"), "--out", str(tmp_path)]
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "scan.json").exists()
    report = tmp_path / "report.html"
    result = runner.invoke(
        app,
        [
            "report",
            "--scan",
            str(tmp_path / "scan.json"),
            "--verification",
            str(tmp_path / "none.json"),
            "--out",
            str(report),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "DL001" in report.read_text()


def test_report_with_verification(tmp_path: Path) -> None:
    for name in ("scan.json", "verification.json"):
        shutil.copy(FIX / "results" / name, tmp_path / name)
    out = tmp_path / "r.html"
    result = runner.invoke(
        app,
        [
            "report",
            "--scan",
            str(tmp_path / "scan.json"),
            "--verification",
            str(tmp_path / "verification.json"),
            "--out",
            str(out),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "verified" in out.read_text()


def test_missing_scan_is_a_clear_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["report", "--scan", str(tmp_path / "nope.json")])
    assert result.exit_code == 2
    result = runner.invoke(app, ["mcp", "--scan", str(tmp_path / "nope.json")])
    assert result.exit_code == 2
