# 3. Interleaved rounds and a bootstrap confidence interval

Status: accepted

## Context
Laptop timings drift: thermal throttling, other processes, WiredTiger cache warm-up. A
single before/after pair can show a 30% "improvement" that is noise. Sub-millisecond
queries are especially noisy.

## Decision
- Warm up each state once, then alternate states for N rounds (A B, B A, ...).
- Compare P95 with a percentile bootstrap (2,000 resamples, fixed seed) of the relative
  change.
- "Verified" requires, for every affected shape, a P95 improvement of at least 10% (point
  estimate) with the whole 95% interval below zero. "Not improved" when a shape clearly gets
  slower or no shape can reach the 10% improvement. Otherwise "inconclusive".
- For index removal, first check plan equivalence (same winning plan, same keys and
  documents examined). This is exact and immune to timing noise.

## Consequences
- Verdicts are reproducible for a given machine, and the report says which machine.
- More rounds mean tighter intervals. The default of 10 rounds and 5 samples took about
  1 s per recommendation in the lab.
