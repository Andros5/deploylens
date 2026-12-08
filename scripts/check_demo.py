"""Fail if the demo output misses an expected finding or verifies no index fix."""

from __future__ import annotations

import sys
from pathlib import Path

from deploylens.lab.scenarios import SCENARIOS
from deploylens.models import ScanResult, VerificationReport


def main(scan_path: str, ver_path: str) -> int:
    scan = ScanResult.model_validate_json(Path(scan_path).read_text())
    ver = VerificationReport.model_validate_json(Path(ver_path).read_text())
    found = {(f.rule_id, f.ns) for f in scan.findings}
    missing = [
        (sid, e.rule_id, e.collection)
        for sid, sc in SCENARIOS.items()
        for e in sc.expected
        if (e.rule_id, f"{sc.database}.{e.collection}") not in found
    ]
    verified = [r for r in ver.results if r.verdict == "verified"]
    print(f"{len(scan.findings)} findings, {len(verified)}/{len(ver.results)} verified")
    if missing:
        print("missing:", missing)
        return 1
    if not verified:
        print("no verified fix")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
