# Changelog

## 1.0.0 (unreleased)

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
