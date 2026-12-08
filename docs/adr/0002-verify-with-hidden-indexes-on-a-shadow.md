# 2. Verify with hidden indexes on a shadow copy

Status: accepted

## Context
A recommendation is only useful if it holds on this data and this workload. Building
indexes on production to test them is unacceptable. Comparing two separate collections
(with and without an index) adds noise from different cache states.

## Decision
- Copy the affected collections to a separate `mongod`, refusing to run when it is the
  same process as the target.
- Build each candidate index once, hidden. Hidden indexes are maintained but ignored by
  the planner. Switch between "before" and "after" with `collMod` and clear the plan cache.
- Removing an index is tested the same way, by hiding it.

## Consequences
- The before/after switch is a metadata change, so many rounds are cheap.
- The shadow holds a sample (default ≤ 500k documents per collection). Very selective
  effects that depend on the full size may be understated. The report shows how many
  documents were copied.
- Write overhead of a new index is not measured yet. The verdict concerns reads.
