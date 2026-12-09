"""Plain-language explanations of findings, optionally written by a local LLM.

The LLM never decides anything: rules produce findings, the verifier produces
verdicts. The model only rewrites the facts of one finding as a short
paragraph. Its output is checked: every number in the text must appear in the
facts it was given (after rounding to the precision the text uses). Text that
fails the check, or any error talking to the model, falls back to a
deterministic template, so the report never depends on the model being right
or even present.

Any OpenAI-compatible chat endpoint works. The default is a local Ollama.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx

from deploylens.analysis.esr import format_keys
from deploylens.models import Finding, Recommendation, VerificationResult

DEFAULT_BASE_URL = "http://localhost:11434/v1"
DEFAULT_MODEL = "qwen3.5:2b"

_NUMBER = re.compile(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?")
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)

SYSTEM_PROMPT = (
    "You explain MongoDB performance findings to a developer. Write 2 to 4 plain sentences: "
    "what is slow, why, and what the recommended change does. Use only the facts given. "
    "Do not invent numbers: every number you write must appear in the facts. "
    "When the recommendations field is a list, describe what those changes do. When it is a "
    "sentence starting with none, repeat that sentence and propose nothing else. "
    "Copy names (collections, indexes, fields) exactly as written. "
    "No markdown, no lists, no headings."
)


@dataclass(frozen=True)
class Explanation:
    finding_id: str
    text: str
    source: Literal["llm", "template"]
    note: str = ""


class ChatClient(Protocol):
    def complete(self, system: str, user: str) -> str: ...


class OpenAICompatibleClient:
    """Minimal client for ``POST {base_url}/chat/completions``."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        api_key: str | None = None,
        timeout: float = 60.0,
        reasoning_effort: str | None = "none",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        # Thinking models (qwen3.5) spend minutes "thinking" on a CPU before a 3-sentence
        # answer. "none" turns it off on Ollama; servers that reject the field get a retry
        # without it.
        self.reasoning_effort = reasoning_effort
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = httpx.Client(timeout=timeout, headers=headers)

    def complete(self, system: str, user: str) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if self.reasoning_effort is not None:
            body["reasoning_effort"] = self.reasoning_effort
        url = f"{self.base_url}/chat/completions"
        response = self._http.post(url, json=body)
        if response.status_code == 400 and "reasoning_effort" in body:
            body.pop("reasoning_effort")
            self.reasoning_effort = None
            response = self._http.post(url, json=body)
        if response.is_error:
            raise httpx.HTTPStatusError(
                f"{response.status_code} from {url}: {response.text[:300]}",
                request=response.request,
                response=response,
            )
        content = response.json()["choices"][0]["message"]["content"]
        return str(content or "")

    def available(self) -> bool:
        try:
            return self._http.get(f"{self.base_url}/models", timeout=3.0).status_code == 200
        except httpx.HTTPError:
            return False


def facts_for(
    finding: Finding,
    recommendations: Sequence[Recommendation],
    verification: VerificationResult | None,
) -> dict[str, Any]:
    """The only information the model sees about a finding."""
    facts: dict[str, Any] = {
        "rule": finding.rule_id,
        "title": finding.title,
        "severity": finding.severity,
        "namespace": finding.ns,
        "summary": finding.summary,
        "evidence": finding.evidence,
    }
    if finding.index_name:
        facts["index"] = finding.index_name
    recs = [r for r in recommendations if r.rec_id in finding.recommendation_ids]
    if recs:
        facts["recommendations"] = [
            {
                "change": r.title,
                "why": r.rationale,
                **({"keys": format_keys(r.keys)} if r.keys else {}),
            }
            for r in recs
        ]
    else:
        facts["recommendations"] = "none: no automatic fix is proposed for this finding"
    if verification is not None:
        v: dict[str, Any] = {"verdict": verification.verdict, "reason": verification.reason}
        same_plan = bool(
            verification.comparisons
            and all(c.before.plan == c.after.plan for c in verification.comparisons)
        )
        if same_plan and any(r.kind == "hide_index" for r in recs):
            v["effect"] = "every affected query keeps the same plan with the index hidden"
        elif verification.comparisons:
            c = verification.comparisons[0]
            v["p95_before_ms"] = c.before.p95_ms
            v["p95_after_ms"] = c.after.p95_ms
            v["p95_change_pct"] = round(c.p95_change_pct, 1)
            v["docs_examined_before"] = c.before.docs_examined
            v["docs_examined_after"] = c.after.docs_examined
        facts["verification"] = v
    return facts


def _numbers(text: str) -> list[str]:
    return [m.group(0).replace(",", "").lstrip("+") for m in _NUMBER.finditer(text)]


def _decimals(token: str) -> int:
    return len(token.split(".", 1)[1]) if "." in token else 0


def unsupported_numbers(text: str, facts: dict[str, Any]) -> list[str]:
    """Numbers in ``text`` that do not appear in ``facts`` (rounding allowed)."""
    allowed: set[float] = set()
    for token in _numbers(json.dumps(facts, default=str)):
        try:
            value = float(token)
        except ValueError:
            continue
        allowed.add(value)
        allowed.add(abs(value))
    bad: list[str] = []
    for token in _numbers(text):
        try:
            value = abs(float(token))
        except ValueError:
            bad.append(token)
            continue
        places = _decimals(token)
        if not any(abs(round(a, places) - value) < 1e-9 for a in allowed):
            bad.append(token)
    return bad


def template_text(
    finding: Finding,
    recommendations: Sequence[Recommendation],
    verification: VerificationResult | None,
) -> str:
    parts = [finding.summary.rstrip(".") + "."]
    recs = [r for r in recommendations if r.rec_id in finding.recommendation_ids]
    for r in recs:
        parts.append(f"Recommendation: {r.title.rstrip('.')}.")
    same_plan = bool(
        verification is not None
        and verification.comparisons
        and all(c.before.plan == c.after.plan for c in verification.comparisons)
        and any(r.kind == "hide_index" for r in recs)
    )
    if verification is not None and same_plan:
        parts.append(
            f"With the index hidden on the shadow copy every affected query kept the same plan, "
            f"verdict: {verification.verdict}."
        )
    elif verification is not None and verification.comparisons:
        c = verification.comparisons[0]
        parts.append(
            f"On the shadow copy P95 went from {c.before.p95_ms:g} ms to {c.after.p95_ms:g} ms "
            f"({c.p95_change_pct:+.1f}%), verdict: {verification.verdict}."
        )
    elif verification is not None:
        parts.append(f"Verification: {verification.verdict}. {verification.reason}")
    return " ".join(parts)


def _clean(text: str) -> str:
    """Strip think blocks and markdown emphasis, but keep underscores inside names such as
    dl_s09.orders or status_1."""
    text = _THINK.sub("", text)
    text = re.sub(r"[*`#]+", "", text)
    text = re.sub(r"(?<!\w)_+|_+(?!\w)", "", text)
    return " ".join(text.split())


_INDEX_ADVICE = re.compile(r"\b(create|add|build)\b[^.]*\bindex\b", re.IGNORECASE)


_LEAKED_INSTRUCTIONS = (
    "do not suggest",
    "propose nothing else",
    "use only the facts",
    "facts given",
    "recommendations field",
)


def unsupported_claims(text: str, facts: dict[str, Any]) -> list[str]:
    """Cheap checks for advice the facts do not support (numbers are checked separately)."""
    problems: list[str] = []
    recs = facts.get("recommendations")
    if not isinstance(recs, list):
        recs = []
    if not any("keys" in r for r in recs) and _INDEX_ADVICE.search(text):
        problems.append("suggests creating an index, but no index is recommended")
    for phrase in _LEAKED_INSTRUCTIONS:
        if phrase in text.lower():
            problems.append(f"repeats an instruction ({phrase!r})")
    known = json.dumps(facts, default=str)
    for name in re.findall(r"\b[a-z][a-z0-9]*_[A-Za-z0-9_.]+\b", text):
        if name.rstrip(".") not in known:
            problems.append(f"unknown name {name}")
    return problems


def explain_findings(
    findings: Iterable[Finding],
    recommendations: Sequence[Recommendation],
    verifications: dict[str, VerificationResult] | None = None,
    client: ChatClient | None = None,
) -> list[Explanation]:
    """Explain each finding with the LLM when ``client`` is given, else with templates."""
    verifications = verifications or {}
    out: list[Explanation] = []
    for finding in findings:
        verification = next(
            (verifications[r] for r in finding.recommendation_ids if r in verifications), None
        )
        fallback = template_text(finding, recommendations, verification)
        if client is None:
            out.append(Explanation(finding.finding_id, fallback, "template"))
            continue
        facts = facts_for(finding, recommendations, verification)
        try:
            raw = client.complete(SYSTEM_PROMPT, "Facts:\n" + json.dumps(facts, indent=1))
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            out.append(Explanation(finding.finding_id, fallback, "template", f"LLM error: {exc}"))
            continue
        text = _clean(raw)
        bad = unsupported_numbers(text, facts)
        claims = unsupported_claims(text, facts)
        if text and not bad and claims:
            note = "LLM text rejected: " + "; ".join(claims[:3])
            out.append(Explanation(finding.finding_id, fallback, "template", note))
            continue
        if not text:
            out.append(Explanation(finding.finding_id, fallback, "template", "empty LLM answer"))
        elif bad:
            note = "LLM text rejected: unsupported numbers " + ", ".join(bad[:5])
            out.append(Explanation(finding.finding_id, fallback, "template", note))
        else:
            out.append(Explanation(finding.finding_id, text, "llm"))
    return out
