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
  was −65%, but with small data the 95% interval did not stay below zero. This is the
  intended behaviour: when the noise is too large, the tool says so instead of claiming a
  win.
- Median P95 change of verified index fixes: −77.7%. Smaller collections leave less to
  gain.

### LLM baseline
<!-- BASELINE -->
`qwen3.5:2b` (Ollama, 16k context, thinking off) read the packs of the three held-out
seeds (101, 202, 303) on a free GitHub runner (`llm` workflow): 39 scenario runs and 33
seeded problems, the same ones DeployLens was scored on.

| | precision | recall | TP | FP | FN | false positives on healthy controls |
|---|---:|---:|---:|---:|---:|---:|
| DeployLens | 100% | 100% | 33 | 0 | 0 | 0 |
| LLM reads raw logs | 25% | 27% | 9 | 27 | 24 | 6 |

The result was the same on every seed. The model found the three problems per seed that are
visible in a single query: the `$lookup`, and the two regexes (recall 100% on DL006 and DL007,
0% on every other rule). It missed everything that needs aggregation or a second source: index
usage counts (unused index), prefix comparison between indexes (redundant index),
document sizes and array lengths, insert patterns, and in-memory sorts. It reported an
unindexed `$lookup` or a slow regex in 9 scenarios per seed that have neither, including
both healthy controls on every seed. The three seeds took 8,065 s on two CPUs (about 3.5 min
per scenario run), against a few hundred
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

The second run showed one more failure: the model copied the prompt's own instruction
("do not suggest one") into two explanations. The instruction was reworded and texts that
repeat prompt phrases are now rejected. In the third run, 15 of 16 explanations were
accepted and one was replaced by the template because it quoted a number (1204.4) that is
not in the facts. Some accepted texts still contain weak causal claims (for example, calling
a redundant index "slow"). A 2B model is a writing aid here, not a source of truth, which is
why the report marks every explanation as "LLM, numbers checked" or "template".

## External datasets
The lab above was designed by DeployLens's author, so it can only show that known problems
are still found. This section runs DeployLens on data and queries the author did not
design, and scores it against a ground truth that DeployLens does not compute.

### Method
- **Data.** MongoDB's public sample datasets, from the archive that Atlas "Load Sample
  Data" uses: `sample_mflix` (21,349 movies, 41,079 comments), `sample_airbnb` (5,555
  listings) and `sample_restaurants` (25,359 restaurants), with the indexes they ship with.
- **Workload.** 31 query templates copied from code MongoDB published for these datasets:
  the MongoDB University MFlix course application (17 templates: home page, search by cast
  and genre, full-text and faceted search, movie page with comments, login, sessions,
  comments), the Node.js Quick Start on `sample_airbnb` (5), the Node.js and PyMongo driver
  docs (4), the Python aggregation Quick Start (4) and the mongosh aggregation docs (1).
  Where the course leaves a TODO, the template does what the ticket text asks; the movie
  page uses the "expressive `$lookup`" (`let` and `pipeline`) the ticket names. Each
  template's source URL is in `src/deploylens/evaluation/external_workload.py`. Literal
  values (titles, actors, ids, markets) are sampled from the data. 3,000 operations run in
  a fixed shuffled order, weighted like an app whose pages are visited more than its
  reports (weights fixed before DeployLens ran). The profiler records every operation
  (`slowms` 0).
- **Ground truth (oracle).** For each template, the oracle measures the median latency of
  15 executions as found, then builds every index that can be made from the fields the query
  filters, sorts or joins on (every ordered subset of up to three fields, 1 to 85
  candidates), measures each and keeps the fastest. A template is a **real problem** when
  its best index makes it at least **2x faster** and saves at least **1 ms** per execution.
  The oracle does not use ESR or any DeployLens code. The bars were fixed before DeployLens
  was run on this data.
- **Scoring.** A hit is a performance finding (DL001, DL002, DL003, DL006, DL007) on the
  template's query shape (operations carry the template id as their `comment`). A finding on
  a template that is not a real problem is a false positive. The oracle also measures the
  index DeployLens recommends; a fix is "good" when it is within 25% (or 0.5 ms) of the
  oracle's best. Write-only templates (insert, update and delete of comments) are not scored.
- **Reproduce.** `make up && make eval-external` (downloads the 400 MB archive once,
  restores the three databases into the lab target, about 15 minutes). Output:
  [eval/external/results.md](../eval/external/results.md). The second column below used a
  standalone `mongo:8.0` on the same container host: [eval/external-8.0](../eval/external-8.0/).
  v1.0.0 was scored on the same snapshots with `scripts/analyze_v1_0_0.py` and
  `deploylens eval-external --rescore` (no new measurements).

### Results
28 templates are scored (3 are write-only); 15 or 16 of them are real problems, depending on
the run (below).

| | MongoDB 9.0 lab (`make eval-external`) | MongoDB 8.0 standalone |
|---|---|---|
| **v1.0.0** precision / recall | 68% / 100% (TP 15, FP 7, FN 0) | 73% / 100% (TP 16, FP 6, FN 0) |
| **after the fixes below** precision / recall | **88% / 100%** (TP 15, FP 2, FN 0) | **94% / 100%** (TP 16, FP 1, FN 0) |
| v1.0.0 fixes within 25% of the oracle's best | 11 of 15 | 13 of 16 |
| fixes within 25% of the oracle's best, after | 14 of 15 | 16 of 16 |
| recommendations verified on the shadow, after | 14 of 14 | 13 of 14 (1 inconclusive) |

The v1.0.0 fix counts are a lower bound: the rescore does not run the verifier, which
picks between the ESR and ERS key orders, so two templates (X19, X26) count against it with
the order the verifier would have discarded.

### What the external data found
1. **`scan` crashed on the first real query by `_id`.** Captured commands kept BSON values
   (ObjectId, Decimal128) that could not be written to `snapshot.json` or `scan.json`, and
   dates were written as strings, so a later `deploylens verify` would have replayed a date
   filter as a string comparison. None of the 13 lab scenarios filters on an ObjectId or a
   date, so 33/33 never saw it. Commands are now stored as MongoDB Extended JSON and read
   back into BSON types (only single-key wrappers such as `{"$oid": ...}` are decoded, so a
   `{$regex, $options}` filter stays a filter).
2. **The most frequent heavy query was diagnosed in the wrong place.** The MFlix movie page
   joins comments with a correlated `$lookup` (`let` and `$expr`), 317 executions at 12-14
   ms, fixed by `{movie_id: 1}` (about 13x). v1.0.0's DL007 only understood
   `localField`/`foreignField`, so it blamed the `movies._id` index (DL002, DL003, because
   the profiler counts the foreign reads in the outer command) and recommended nothing.
   DL007 now reads the correlated form and recommends `{movie_id: 1, date: -1}`, which also
   returns the comments already sorted. Verified on the shadow in every run.
3. **Five of the seven false positives were noise about work no index can remove:** a
   count of every movie, three whole-collection reports (`$group` with no `$match`) and the
   sort by text score. DL001 now skips shapes with no filter and no sort, and DL003 reports
   only sorts an index can provide (or a sort that spilled to disk).

### What it still gets wrong
- **Two false positives remain, and neither is clear-cut.** "First restaurant of a cuisine"
  (`find_one`, under 1 ms) and "all restaurants of a cuisine" (a real problem, 8-9 ms)
  differ only in their limit, which DeployLens's query shapes ignore, so the one finding on
  that shape counts as a hit for one template and a false positive for the other. "Movies
  per year" sits on the bar: its best index was 2.8x faster in the 8.0 run and 1.45x in the
  9.0 run, and DeployLens's verifier measured −67% and −33% at P95 for the same index. At a
  few milliseconds, timing noise moves a template across a 2x bar.
- **ESR does not weigh selectivity.** For "cheapest suburbs in a market" DeployLens
  recommends all five equality fields; two (`address.market`, `address.country`) are as fast
  or faster and smaller (2.0 ms against 1.3 ms in the 9.0 run).
- **Verification is conservative on small, fast queries.** In the 8.0 run the
  `{cuisine: 1}` index came back `inconclusive` (P95 −41%, but the 95% interval crossed zero
  with 5 rounds) although the oracle measured it 4.3x faster for the full query; in an
  earlier 8.0 run the home-page index (10x) did too. DeployLens says "inconclusive" rather
  than claiming a win, but a user would have to re-run with more rounds.
- **Not scored here.** No index-hygiene or schema finding was expected or raised: the only
  index unused during the capture on a collection with traffic is the airbnb `2dsphere`
  index, which DL005 skips by design (special indexes often serve a rare feature). The
  largest document is 480 KB and the longest array 533 elements, under DL008/DL009's
  thresholds, but those thresholds are DeployLens's own, so agreeing with them proves
  nothing.

### Limits of this test
- **The fixes were made after seeing this data,** so the "after" columns are not held-out.
  The v1.0.0 columns are. A second external workload is needed to confirm the fixes
  generalise; the lab evaluation above still passes (33/33, 18/18 verified) after them.
- **The author chose the sources and weights,** though not the queries. One application
  (MFlix) dominates the workload.
- **Small data.** The largest collection has 41k documents, so absolute times are small.
  With the profiler's default `slowms` of 100 ms, only one template (6.5 s, "5 movies with
  more than 2 comments") would have been captured at all.
- **The oracle** only tries indexes of up to three fields drawn from the query itself, and
  measures each with 15 executions on one machine.

## Threats to validity
- **The author wrote the scenarios.** The rules were tuned on them, and held-out seeds vary
  data and literals, not the kinds of problems. Read 100% as "no regression on known
  problems". It is not a claim of accuracy on unknown workloads; the external datasets
  above are the test of that.
- **DL002 has no scenario of its own.** It appears only as an acceptable side effect, so
  its precision is not measured here.
- **One machine.** Verification timings come from one container host, and laptops are
  noisier. The CI interval, the interleaving and the `inconclusive` verdict exist for this
  reason.
- **Synthetic workloads** have stable, repetitive shapes. Real workloads have long tails of
  rare shapes, which DeployLens ranks by their share of time.
- **Write cost of new indexes** is not measured (ADR 0002).
