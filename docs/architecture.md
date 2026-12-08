# Architecture

```
            read only                         pure, offline                   shadow mongod only
 target ───────────────► collector ──► Snapshot ──► analysis ──► ScanResult ──► verifier ──► VerificationReport
 (profiler, logs,        (collect.py,   (JSON)      shapes, stats,  (JSON)      copy, hidden      (JSON)
  indexes, stats,         sources.py,               ESR, 10 rules               indexes, replay,      │
  schema sample,          ops.py)                                               bootstrap             │
  explain)                                                                                            ▼
                                                     terminal table · HTML report · MCP server · apply (audited)
                                                              ▲
                                                     LLM explainer (optional, number-checked)
```

Every stage writes JSON (Pydantic models in `deploylens.models`, `schema_version` 1). Any
stage can therefore run on another machine or later, and the analysis can be re-run
offline on an old snapshot (`deploylens analyze snapshot.json`).

## Packages

| Package | Responsibility | Talks to MongoDB |
|---|---|---|
| `collector` | Profiler, slow-query log (file or `getLog`), `listIndexes` + `$indexStats`, `$collStats`, `$sample` schema profile, `explain` for the top shapes. Normalizes all of them into `Operation`s; folds `getMore`s into their cursor's opener; prefers profiler over log per namespace. | target, read only |
| `analysis` | Query shapes (`shapes.py`), nearest-rank stats (`stats.py`), ESR (`esr.py`), rules (`rules/`), ranking (`engine.py`). No I/O. | no |
| `verify` | Shadow copy (`shadow.py`), replay (`replay.py`), statistics (`stats.py`), verdicts (`verifier.py`), audited apply (`apply.py`). | shadow; target only read, except `apply` |
| `report` | Terminal (`terminal.py`), HTML (`html.py` + Jinja2 template), LLM explanations (`explain.py`). | no |
| `mcp_server` | Read-only MCP tools over the JSON results. | no |
| `lab` | Data generators, 13 scenarios with ground truth, runner (refuses any database not named `dl_*`), Docker Compose file. | lab only |
| `evaluation` | Held-out seeds, scoring, LLM baseline. | lab only |

## Query shapes

A shape is the SHA-256 (first 16 hex characters) of the canonical JSON of: namespace,
command name, normalized filter, sort, projection and normalized pipeline. Normalization
works like this:

- Literals become type tokens (`?str`, `?num`, `?oid`, `?date`, `?regex`, ...).
- Arrays become the sorted set of their element types, so `$in` lists of any length match.
- Document keys are sorted, except inside sorts, where order is meaning.
- `$and`, `$or` and `$nor` clauses are sorted.
- Numbers in sorts and projections are kept, because they are flags, not values.
- Aggregation field paths (`"$field"`) and `$lookup` names are kept verbatim.

The golden tests check that the same workload yields identical shape ids on MongoDB 8.0
and 9.0, and from the profiler and from the log.

## Verification protocol

1. Refuse when the shadow and target are the same process (`serverStatus` host and pid),
   unless `--allow-same-server` is set.
2. Copy each namespace the recommendation touches (up to `max_docs`, default 500,000),
   including its indexes. TTL indexes are not copied, so documents do not expire mid-test.
3. `create_index`: build every candidate key order as a hidden index. `hide_index`: use
   the existing index.
4. One warm-up pass per state. Then `rounds` (default 10) rounds in alternating order
   (A B, B A, ...), each replaying up to 5 captured samples per affected shape. Before
   each state, set visibility with `collMod` and clear the plan cache.
5. For each state and shape: a bootstrap (2,000 resamples, fixed seed) 95% CI of the
   relative P95 change.
6. Verdicts:
   - `create_index`: verified when every affected shape improves by at least 10% with the
     whole CI below zero.
   - `not_improved` when any shape regresses or none clearly improves.
   - Otherwise `inconclusive`.
   - `hide_index`: verified when plans and examined counts are unchanged, or when no shape
     slows by 10% or more.
7. Drop the candidates and unhide the index, even on error.

## Safety properties (tested)

- The collector sends no write command to the target (`tests/integration`, command
  monitoring).
- Verification leaves the target's index list unchanged and removes its candidates from
  the shadow.
- `apply` changes nothing for unverified recommendations unless `--force` is set. It asks
  for the namespace to be typed and writes a JSONL audit record with the server host, but
  never the URI.
- The MCP server never opens a database connection.
- LLM text that contains a number missing from the evidence is replaced by template text.
