# Contributing

- `make sync`, then `make lint test` before every commit. `make up test-integration` when
  you touch the collector or the verifier.
- Branch coverage of `deploylens.analysis` must stay at or above 90% (`make cov`).
- A new rule needs: a function in `analysis/rules/`, an entry in `RULES`, its thresholds in
  `Thresholds` and `docs/rules.md`, a lab scenario with ground truth, and a recorded
  snapshot in `tests/fixtures/snapshots/` (see `tests/golden`).
- Changing shape normalization changes shape ids. The cross-version golden tests must still
  pass.
- Line endings are LF (`.gitattributes`). On Windows, use Git Bash for `make`.
