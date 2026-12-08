# 1. Compute query shapes and percentiles ourselves

Status: accepted

## Context
MongoDB 8.0+ has `queryShapeHash` and `$queryStats`. `$queryStats` is available only on
Atlas M10+ and reports sums, minimums, maximums and sums of squares, with no percentiles.
DeployLens must work on Community and Enterprise, and it reasons about P95.

## Decision
DeployLens normalizes each operation itself (see architecture.md) and computes
nearest-rank P50/P95 from profiler and slow-query log samples. It records `queryShapeHash`
when the server reports one, as a cross-reference only.

## Consequences
- The tool works on any 8.0/9.0 deployment, self-managed or Atlas.
- The shapes are a superset definition that we must keep stable. Golden tests pin them
  across server versions and sources.
- Percentiles reflect only captured operations, which depend on the profiler level and
  `slowms`. `doctor` shows the profiler level.
