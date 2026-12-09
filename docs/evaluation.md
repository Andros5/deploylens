# Evaluation

## Question
Does DeployLens find the problems that are really there, avoid inventing ones that are
not, recommend the right index, and are its fixes real when measured?

## Method
- **Ground truth.** There are 13 lab scenarios (`deploylens lab list`): 11 seeded problems
  and 2 healthy controls. Each one lists the findings a correct tool must report
  (`expected`, with collection, index name or index keys) and the findings that are true
  side effects of the same problem (`acceptable`). A `$lookup` that scans, for example,
  also shows a collection scan. Acceptable findings count as neither true nor false
  positives.
- **Held-out seeds.** Seeds 101, 202 and 303 were not used while the rules were written
  (development used 1, 7, 11 and 42). The seed changes the data and the query literals.
- **Scoring.** A finding is a pair (rule, collection). Precision and recall are counted per
  rule and in total. Index keys are compared with the expected keys. Every verifiable fix
  for an expected finding is measured on a shadow (5 interleaved rounds), and the share
  verified is reported with the median P95 change.
- **Baseline.** The same evaluation runs against `qwen3.5:2b` reading what a person would
  paste into a chatbot: the 300 slowest profiler entries (as many as fit in 12,000
  characters), each collection's indexes, its size and newest document. The prompt is
  about 6,000 tokens, so Ollama needs a context of at least 8k
  (`OLLAMA_CONTEXT_LENGTH=16384`; the default 4k rejects it). The model must
  answer with problems from the same taxonomy. It runs only after all measurements
  (ADR 0005), from saved packs.
- **Reproduce.** `make up && make eval` (MongoDB 9.0, full scale, about 2 minutes plus the
  model).

## Results

### MongoDB 9.0, full scale (seeds 101, 202, 303)

| rule | TP | FP | FN | precision | recall |
|---|---:|---:|---:|---:|---:|
| DL001 | 3 | 0 | 0 | 100% | 100% |
| DL003 | 6 | 0 | 0 | 100% | 100% |
| DL004 | 3 | 0 | 0 | 100% | 100% |
| DL005 | 3 | 0 | 0 | 100% | 100% |
| DL006 | 6 | 0 | 0 | 100% | 100% |
| DL007 | 3 | 0 | 0 | 100% | 100% |
| DL008 | 3 | 0 | 0 | 100% | 100% |
| DL009 | 3 | 0 | 0 | 100% | 100% |
| DL010 | 3 | 0 | 0 | 100% | 100% |
| **all** | **33** | **0** | **0** | **100%** | **100%** |

- Recommended index keys equal to ground truth: 12/12.
- False positives on the healthy controls: 0.
- Verified fixes: 18/18. Median P95 change of verified index fixes: **−95.0%**.

### MongoDB 8.0, small scale (same seeds)
- Precision and recall: 100% / 100% (33/33, 0 FP).
- Verified fixes: 17/18. One fix was `inconclusive`: S09 with seed 303. Its point estimate
  was −65%, but with small data the interval crossed the −10% threshold. This is the
  intended behaviour: when the noise is too large, the tool says so instead of claiming a
  win.
- Median P95 change of verified index fixes: −77.7%. Smaller collections leave less to
  gain.

### LLM baseline
<!-- BASELINE -->
`qwen3.5:2b` (Ollama, 16k context, thinking off) read the packs of seed 101 on a free
GitHub runner (`llm` workflow). That is one held-out seed, 13 scenarios and 11 seeded
problems. DeployLens found 11 of 11 on the same seed.

| | precision | recall | TP | FP | FN | false positives on healthy controls |
|---|---:|---:|---:|---:|---:|---:|
| DeployLens | 100% | 100% | 11 | 0 | 0 | 0 |
| LLM reads raw logs | 25% | 27% | 3 | 9 | 8 | 2 |

The model found the three problems that are visible in a single query: the `$lookup`, and
the two regexes. It missed everything that needs aggregation or a second source: index
usage counts (unused index), prefix comparison between indexes (redundant index),
document sizes and array lengths, insert patterns, and in-memory sorts. It reported an
unindexed `$lookup` or a slow regex in 9 scenarios that have neither, including both
healthy controls. It took about 72 s per scenario on two CPUs, against a few hundred
milliseconds for the DeployLens analysis.

### LLM explanations
The same model wrote the plain-language explanations for a 16-finding report. In the first
run, all 16 passed the number check. Reading them, though, showed what the number check
cannot see:

- It dropped underscores from names (`dl_s09` became `dls09`). That was DeployLens's own
  markdown stripping, now fixed.
- It suggested "create a new index on the email field" for a finding that has no index
  recommendation.
- It described hiding a redundant index as something that "increases P95 latency". The raw
  sub-millisecond P95 values it was given were noise.

DeployLens now also rejects explanations that suggest an index when none is recommended
or that use a collection or index name not in the facts. Hidden-index verdicts are given
to the model as "same plan" instead of latencies. The lesson matches ADR 0004: numbers can
be checked mechanically, but claims need their own checks, or a template.

## Threats to validity
- **The author wrote the scenarios.** The rules were tuned on them, and held-out seeds vary
  data and literals, not the kinds of problems. Read 100% as "no regression on known
  problems". It is not a claim of accuracy on unknown workloads.
- **DL002 has no scenario of its own.** It appears only as an acceptable side effect, so
  its precision is not measured here.
- **One machine.** Verification timings come from one container host, and laptops are
  noisier. The CI interval, the interleaving and the `inconclusive` verdict exist for this
  reason.
- **Synthetic workloads** have stable, repetitive shapes. Real workloads have long tails of
  rare shapes, which DeployLens ranks by their share of time.
- **Write cost of new indexes** is not measured (ADR 0002).
