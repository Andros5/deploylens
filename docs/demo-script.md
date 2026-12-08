# Demo script (3 minutes)

**Setup before recording:** `make up`, run `deploylens lab run` once so the images and data
are warm, have Ollama running with `qwen3.5:2b`, and use a 120-column terminal.

1. **The problem (20 s).** "Most MongoDB advisors say *consider adding an index*. Whether it
   helps is left to you, in production. DeployLens proves it first."
2. **Scan (30 s).** `deploylens lab list`, then
   `deploylens scan --db dl_s01 --db dl_s09 --db dl_s02`. Point at the table: the rule,
   the namespace, and the ESR index for S09, `{ status: 1, createdAt: -1 }`. Mention that
   the scan is read only and that a test proves it.
3. **Verify (40 s).** `deploylens verify --rounds 6`. Explain the steps while it runs:
   copy to a shadow, build the index hidden, flip visibility, replay the captured queries
   in interleaved rounds, then a bootstrap CI. Show "verified 18.8 → 0.9 ms" and, for the
   redundant index, "verified: same plan".
4. **Report (40 s).** `deploylens report --llm`, then open the HTML. Show a finding card:
   the explanation labelled *LLM, numbers checked*, the evidence grid, the before/after
   bars, the CI, and the plan after.
5. **MCP (30 s).** In an MCP client, ask "Which fixes are verified and how much faster?".
   It calls `list_recommendations` and `get_verification`, and the answer quotes the real
   numbers.
6. **Evaluation (20 s).** Show `eval/results/results.md`: 33/33 with 0 false positives on
   held-out seeds, 18/18 verified, median P95 −95%, and the LLM-only baseline next to it.
   Close with: "Rules decide, measurements prove, the LLM only explains."
