# 4. The LLM explains, it never decides

Status: accepted

## Context
Small local models (qwen3.5:2b) can write clear explanations, but they also invent
numbers and causes. A performance tool that is confidently wrong is worse than none.

## Decision
- Rules produce findings, and the verifier produces verdicts. The LLM only rewrites the
  facts of one finding as 2 to 4 sentences, at temperature 0.
- The output is checked: every number in it must appear in the facts given to the model,
  after rounding to the precision the text uses. Think blocks and markdown are stripped.
  Any failure falls back to a deterministic template, and the report labels each
  explanation as "LLM, numbers checked" or "template".
- Any OpenAI-compatible endpoint works. The default is local Ollama, so no data leaves the
  machine.

## Consequences
- The report is identical in substance with or without a model.
- The evaluation compares DeployLens with a model that reads the raw profiler entries
  itself, to show why this split matters.
