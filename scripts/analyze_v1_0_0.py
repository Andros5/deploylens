"""Run DeployLens v1.0.0's analysis on a snapshot written by a newer version.

Used only to score v1.0.0 on the external datasets (docs/evaluation.md). v1.0.0 cannot
read Extended JSON literals ({"$oid": ...}) back into BSON types, nor write them, so
this decodes them first and drops the replay samples before writing the scan.

    git worktree add ../deploylens-v1.0.0 v1.0.0
    cd ../deploylens-v1.0.0 && uv sync
    uv run python -I ../deploylens/scripts/analyze_v1_0_0.py \\
        ../deploylens/eval/external/snapshot.json.gz ../deploylens/eval/external/v1.0.0/scan.json
    cd ../deploylens && cp eval/external/results.json /tmp/truth/ && \\
        uv run deploylens eval-external --rescore eval/external/v1.0.0/scan.json --out /tmp/truth
"""

import gzip
import json
import sys

from bson import json_util

from deploylens.analysis.engine import analyze
from deploylens.models import Snapshot

src, dst = sys.argv[1], sys.argv[2]
opener = gzip.open if src.endswith(".gz") else open
with opener(src, "rt", encoding="utf-8") as f:
    raw = json.load(f)
for op in raw["operations"]:
    op["command"] = json_util.loads(json.dumps(op["command"]))
scan = analyze(Snapshot.model_validate(raw))
for shape in scan.shapes:
    shape.samples = []
with open(dst, "w", encoding="utf-8") as f:
    f.write(scan.model_dump_json(indent=1))
print(f"{scan.tool_version}: {len(scan.findings)} findings")
