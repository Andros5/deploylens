# DeployLens

**Diagnose a MongoDB deployment, recommend fixes, and prove each fix with a measured
before/after replay on a shadow copy.**

[![ci](https://github.com/Andros5/deploylens/actions/workflows/ci.yml/badge.svg)](https://github.com/Andros5/deploylens/actions/workflows/ci.yml)
![MongoDB 8.0 | 9.0](https://img.shields.io/badge/MongoDB-8.0%20%7C%209.0-47A248)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)
![License Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue)

![DeployLens demo: scan, verify on a shadow, report, evaluation](https://raw.githubusercontent.com/Andros5/deploylens/main/docs/media/demo.gif)

Most MongoDB advisors stop at "consider adding an index". DeployLens goes one step further:
it builds the index on a **shadow copy**, replays the queries it captured from your
workload, and reports whether P95 latency actually improved, with a 95% confidence
interval. Your deployment is only ever read.

```
$ deploylens lab demo
┃  # ┃ severity ┃ rule  ┃ namespace        ┃ fix                                          ┃ verdict        ┃ P95 before → after ┃
│  1 │ medium   │ DL002 │ dl_s09.orders    │ index { status: 1, createdAt: -1 }           │ verified       │  17.495 → 0.903 ms │
│  2 │ medium   │ DL003 │ dl_s09.orders    │ index { status: 1, createdAt: -1 }           │ verified       │  17.495 → 0.903 ms │
│  3 │ medium   │ DL001 │ dl_s01.orders    │ index { customerId: 1 }                      │ verified       │  14.909 → 0.807 ms │
│  4 │ medium   │ DL002 │ dl_s10.orders    │ index { status: 1, createdAt: -1, total: 1 } │ verified       │  10.087 → 0.884 ms │
│  5 │ medium   │ DL003 │ dl_s10.orders    │ index { status: 1, createdAt: -1, total: 1 } │ verified       │  10.087 → 0.884 ms │
│ .. │ ...
│ 11 │ medium   │ DL007 │ dl_s05.customers │ index { customerId: 1 } on orders            │ verified       │  27.326 → 1.196 ms │
│ 15 │ low      │ DL004 │ dl_s02.orders    │ hide status_1                                │ verified       │          same plan │
```

## What it does

1. **Collect** (read only). Profiler entries, slow-query log lines (file or `getLog`),
   index definitions and `$indexStats`, collection stats, a schema sample, and `explain`
   for the costliest query shapes. A command-monitoring test proves the collector sends no
   write commands.
2. **Analyze** (pure, offline). Queries are grouped into **shapes** (literals replaced by
   type tokens), with nearest-rank P50/P95 per shape. Ten rules look for problems, and index
   recommendations follow the **ESR** guideline (equality, sort, range).
3. **Verify** on a shadow `mongod`. Each candidate index is built *hidden*. The tool then
   switches visibility with `collMod` and replays the captured samples in interleaved
   rounds (A B, B A, ...). A bootstrap 95% CI on the relative P95 change decides the
   verdict: `verified`, `not_improved` or `inconclusive`. To prove an index is safe to
   remove, it hides that index and checks that every affected query keeps its plan.
4. **Report and explain.** Results go to the terminal, to a self-contained HTML report, and
   to a read-only **MCP server** for AI assistants. Plain-language explanations can come
   from a local LLM. Every number the LLM writes is checked against the evidence, and a
   template replaces any text that fails.
5. **Apply** (optional). Only verified `create_index` / `hide_index` changes are applied,
   each one after you type its namespace. Every change goes to a JSONL audit log together
   with the command that undoes it.

| Rule | Finds | Fix | Verifiable |
|---|---|---|---|
| DL001 | Collection scan on a frequent query | ESR index | yes |
| DL002 | Index examines far more than it returns | better ESR index | yes |
| DL003 | Blocking in-memory sort | index that provides the sort | yes |
| DL004 | Redundant prefix index | hide, then drop | yes |
| DL005 | Unused index (`$indexStats`) | hide, then drop | yes |
| DL006 | Unanchored or case-insensitive regex | rewrite (anchor, collation, search) | advisory |
| DL007 | `$lookup` without an index on the foreign field | index on the foreign collection | yes |
| DL008 | Unbounded array growth | bucket or reference pattern | advisory |
| DL009 | Oversized documents | split hot and cold data | advisory |
| DL010 | Monotonically increasing key (shard hot spot) | hashed or compound shard key | advisory |

Details and thresholds: [docs/rules.md](docs/rules.md).

## Results

Measured on three held-out seeds (101, 202, 303) that were never used during development.
The 13 lab scenarios include 2 healthy controls, on MongoDB 9.0 (full output in
[eval/results/results.md](eval/results/results.md)):

| | value |
|---|---|
| Precision / recall (33 seeded problems) | **100% / 100%** |
| False positives on healthy controls | 0 |
| Recommended index keys equal to ground truth | 12 / 12 |
| Verifiable fixes verified on the shadow | 18 / 18 |
| Median P95 change of verified index fixes | **−95%** |

An LLM reading the same raw profiler entries (qwen3.5:2b, same three seeds) reached 25%
precision and 27% recall, and flagged problems in both healthy controls on every seed.

These scenarios were written by the author, so treat the 100% as "no regressions on known
problems", not as accuracy in the wild.

### On data and queries the author did not design
MongoDB's public sample datasets (`sample_mflix`, `sample_airbnb`, `sample_restaurants`)
with 31 query templates copied from MongoDB's own code for them (the MFlix course app, the
Node.js Quick Start, driver docs), scored against an oracle that measures every candidate
index built from each query's fields (`make eval-external`):

| | v1.0.0 | after fixing what it found |
|---|---|---|
| Precision / recall, MongoDB 9.0 | 68% / 100% | **88% / 100%** |
| Precision / recall, MongoDB 8.0 | 73% / 100% | **94% / 100%** |
| Recommended index within 25% of the best one measured (9.0) | 11 of 15 | 14 of 15 |

It found two bugs the lab could not: `scan` failed on any query by `_id` (ObjectId literals
could not be saved), and a correlated `$lookup` (the MFlix movie page) was blamed on the
wrong index with no fix. Most v1.0.0 false positives were whole-collection reports no index
can speed up. The fixes were made after seeing this data, so the "after" column is not
held-out. [docs/evaluation.md](docs/evaluation.md#external-datasets) has the method, every
miss and the limits; [docs/evaluation.md](docs/evaluation.md) also covers the LLM baseline
and the threats to validity.

## Quick start

Requirements: Docker, [uv](https://docs.astral.sh/uv/), and optionally
[Ollama](https://ollama.com) with `ollama pull qwen3.5:2b` for explanations.

Install the CLI from GitHub with
`uv tool install git+https://github.com/Andros5/deploylens@v1.0.0` (or `pip install` the
same URL, or the wheel attached to the GitHub release). The lab and the
evaluation are easiest from a clone:

```bash
git clone https://github.com/Andros5/deploylens && cd deploylens
uv sync
uv run deploylens lab demo      # lab up, 13 scenarios, scan, verify, report (~1 min)
open deploylens-out/report.html
uv run deploylens lab down
```

**Memory.** The lab is one `mongod` target plus one shadow. Measured peak for the full demo
is 640 MB (target) plus 230 MB (shadow). The containers are capped at 1 GB and 768 MB, so
it runs on an 8 GB laptop. When Docker has less than 4 GiB, `lab demo` switches to
`--small` data on its own. The LLM runs only after measuring is finished, so it never
competes with MongoDB. Stop the lab before long LLM sessions.

**Windows.** Run the commands from Git Bash (for `make`, e.g. `scoop install make`) with
Docker Desktop on WSL2. `uv run deploylens ...` also works from PowerShell.

**Codespaces.** The repository includes a devcontainer (Docker-in-Docker, sshd).

## Use it on your own deployment

```bash
# 1. Read only: a user with the read role on the databases plus clusterMonitor is enough.
export DEPLOYLENS_URI="mongodb://reader:...@host:27017/?authSource=admin"
uv run deploylens doctor                       # connection, version, profiler levels
uv run deploylens scan --db shop --since 60    # -> deploylens-out/{snapshot,scan}.json

# 2. Verify on a separate mongod (never the target; DeployLens checks the process identity)
docker run -d -p 27030:27017 mongo:9.0
uv run deploylens verify --shadow "mongodb://localhost:27030/?directConnection=true"

# 3. Report, optionally with a local LLM
uv run deploylens report --llm                 # -> deploylens-out/report.html

# 4. Optional: apply verified changes (typed confirmation, audit log)
uv run deploylens apply --dry-run
```

`scan --redact` replaces every literal with a type token before anything is written to
disk. The cost is that redacted snapshots cannot be replayed.

### MCP server

```json
{ "mcpServers": { "deploylens": {
    "command": "uv", "args": ["run", "deploylens", "mcp", "--scan", "deploylens-out/scan.json"] } } }
```

Tools: `summary`, `list_findings`, `get_finding`, `get_shape`, `list_recommendations`,
`get_verification`. All are marked read-only. The server reads result files and never
connects to MongoDB.

## How it works

See [docs/architecture.md](docs/architecture.md) and the decision records in
[docs/adr](docs/adr). Key choices:

- Its own query shapes and percentiles. `$queryStats` needs Atlas M10+ and returns no
  percentiles, so DeployLens computes both itself.
- Hidden indexes for the before/after switch. Visibility changes are metadata, not
  rebuilds.
- Interleaved rounds and a bootstrap CI, because one before/after pair is noise.
- The LLM only phrases findings and never decides anything.

## Development

```bash
make sync lint test cov          # ruff, mypy --strict, ~100 tests, >= 90% branch coverage on analysis
make up test-integration         # live tests against the lab
make eval                        # held-out evaluation (+ LLM baseline if Ollama is running)
make eval-external               # MongoDB sample datasets, queries from MongoDB's own code
```

CI runs lint, unit tests on Python 3.11 and 3.13, integration tests against MongoDB 8.0
and 9.0, and the end-to-end demo.

## Out of scope for v1.0 (future work)

- Sharded-cluster analysis beyond shard-key advice (per-shard skew, chunk balance).
- Measuring the write cost of a new index during verification.
- Atlas Admin API integration (Performance Advisor, `$queryStats` on M10+) as an extra
  source.
- A web UI beyond the static report.
- Automatic schema rewrites for the advisory rules (DL006, DL008–DL010).

## License

Apache-2.0. See [LICENSE](LICENSE).
