# 5. A small lab, and the LLM only after measuring

Status: accepted

## Context
In a previous project, a lite stack of about 5 GB froze an 8 GB Windows laptop, and running
a local model next to the workload starved everything on a two-CPU CI runner.

## Decision
- The default lab is one single-node replica set plus one shadow, each with a 0.25 GB
  WiredTiger cache and a hard memory limit (1 GB and 768 MB). The measured peak for the
  full demo is 640 MB plus 230 MB. A three-node replica set is opt-in (`--replica`).
- `lab demo` uses small data when Docker has less than 4 GiB.
- The evaluation saves what the baseline model will read ("packs") and calls the model only
  after all measurements. `eval --baseline-only` replays the packs later, for example on
  another machine.
- CI runs at small scale with no LLM.

## Consequences
- Timings are never polluted by model inference.
- The LLM baseline can run where the model is, separately from where MongoDB runs.
