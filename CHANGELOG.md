# Changelog

## Unreleased

Found by evaluating on MongoDB's public sample datasets with queries from MongoDB's own
code (`make eval-external`, docs/evaluation.md "External datasets").

- Fixed: `scan` could not write `snapshot.json`/`scan.json` when a captured query had an
  ObjectId or Decimal128 literal, and date literals came back as strings, so a later
  `verify` replayed them wrongly. Commands are now stored as MongoDB Extended JSON.
- DL007 understands correlated `$lookup` sub-pipelines (`let` with a leading
  `$expr: {$eq: ["$field", "$$var"]}` match) and adds a `$sort` that directly follows the
  match to the recommended index.
- DL001 no longer reports shapes with no filter and no sort (whole-collection counts and
  reports), and DL002 leaves a `$lookup`'s foreign reads to DL007.
- DL003 reports only sorts an index can provide, or sorts that spilled to disk (not sorts
  on a text score, `$group` output or inside a `$lookup`).
- `deploylens eval-external` and `make eval-external`: workload, oracle ground truth and
  scoring on the sample datasets; `--rescore` scores another analysis of the saved
  snapshot.

## 1.0.0 (2026-12-09)

First release.

- Read-only collector: profiler, slow-query log (file or `getLog`), indexes and
  `$indexStats`, collection stats, schema sample, `explain` for the top shapes. Optional
  literal redaction.
- Query shapes stable across MongoDB 8.0 and 9.0 and across profiler and log; nearest-rank
  P50/P95.
- Ten rules (DL001–DL010) with ESR index recommendations and ERS alternatives.
- What-if verifier: shadow copy, hidden candidate indexes, interleaved replay, bootstrap
  95% CI, plan-equivalence check for index removal.
- Audited `apply` for verified `create_index` / `hide_index` with typed confirmation.
- Terminal table, self-contained HTML report, optional LLM explanations with number
  validation (any OpenAI-compatible endpoint; Ollama by default).
- Read-only MCP server.
- Docker lab with 13 scenarios and ground truth, `lab demo`, and an evaluation harness with
  an LLM baseline.
- CI: lint, unit tests (Python 3.11 and 3.13), integration tests against MongoDB 8.0 and
  9.0, end-to-end demo, and a release workflow that builds the package and attaches it
  to the GitHub release.
