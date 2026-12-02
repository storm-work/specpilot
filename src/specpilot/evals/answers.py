"""Answer evals: key facts and gold citations (exact checks), refusals, and faithfulness
(an LLM judge rates each cited sentence against the sources it cites).

Claims are split in code, not by the judge: a claim is one answer sentence together with the
source labels it cites. The judge only answers "does this text support this sentence?", which
is easier to calibrate (evals/judge_calibration.yaml) than "is this answer faithful?".
"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from specpilot.evals.retrieval import Gold, matches
from specpilot.providers.chat import ChatModel

# --- exact checks ----------------------------------------------------------------------------

# non-breaking hyphen, en/em dash → "-"; no-break and narrow no-break space → " "; ″ → "
_DASHES = str.maketrans(
    {chr(c): "-" for c in (0x2011, 0x2013, 0x2014)}
    | {chr(0xA0): " ", chr(0x202F): " ", chr(0x2033): '"'}
)


def normalize(text: str) -> str:
    """Lowercase, plain dashes and spaces, no thousands separators, units spelled out, so
    "1,800 lb" matches "1800 pounds" and "42 in." matches "42 inches"."""
    t = text.translate(_DASHES).lower().replace("**", "")
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)
    t = re.sub(r"\s*/\s*", "/", t)  # "L / 600" = "L/600"
    t = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", t)  # "host-nation" = "host nation"
    t = re.sub(r"(\d)\s*(?:inches|inch|in\.|in\b|\")", r"\1 inches", t)
    t = re.sub(r"(\d)\s*(?:feet|foot|ft\.?|')", r"\1 feet", t)
    t = re.sub(r"(\d)\s*(?:pounds|pound|lbs?\.?)(?![a-z])", r"\1 pounds", t)
    return " ".join(t.split())


def facts_found(answer: str, facts: Sequence[str]) -> list[bool]:
    a = normalize(answer)
    return [normalize(f) in a for f in facts]


def cites_gold(cited: Sequence[tuple[str, str]], gold: Sequence[Gold]) -> bool:
    """`cited` = (doc_key, section_path) of the cited chunks."""
    return any(matches(g, d, p) for g in gold for d, p in cited)


# --- claims ----------------------------------------------------------------------------------

_LABELS = r"\[\s*S\d+(?:\s*[,;]\s*S\d+)*\s*\]"
# a sentence: up to . ! ? then any citation brackets after it. A period is not an end when a
# digit, a lowercase word, "(" or a comma follows ("3.5 feet", "3 in. high", "e.g., ramps").
_SENTENCE = re.compile(rf"(?:[^.!?\n]|\.(?=\d|\s*[a-z(]|[,;)]))+(?:[.!?]+|$)(?:\s*{_LABELS})*")
_LABEL = re.compile(r"S\d+")
_NORMATIVE = re.compile(
    r"\d|\b(?:must|shall|required?|recommend\w*|prohibit\w*|minimum|maximum)\b", re.I
)


@dataclass(slots=True)
class Claim:
    n: int
    text: str  # without the citation brackets
    labels: list[str]


def split_claims(answer: str) -> tuple[list[Claim], list[str]]:
    """→ (cited sentences as claims, uncited sentences that state a fact or obligation)."""
    claims: list[Claim] = []
    uncited: list[str] = []
    for line in answer.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line).replace("**", "").strip()
        for m in _SENTENCE.finditer(line):
            raw = m.group(0).strip()
            labels = list(dict.fromkeys(_LABEL.findall(" ".join(re.findall(_LABELS, raw)))))
            text = re.sub(_LABELS, "", raw).strip()
            text = re.sub(r"\s+([.,;:])", r"\1", text)
            if len(text) < 12 or text.endswith(":"):
                continue
            if labels:
                claims.append(Claim(len(claims) + 1, text, labels))
            elif _NORMATIVE.search(text) and len(text) > 25:
                uncited.append(text)
    return claims, uncited


# --- judge -----------------------------------------------------------------------------------

Verdict = Literal["supported", "unsupported"]

JUDGE_SYSTEM = """You check whether statements are supported by the source excerpts they cite.

For each statement, use only the sources listed for it (not your own knowledge):
- "supported": the cited sources state it. Paraphrase is fine. Leaving out a tolerance, a unit \
conversion or an extra detail is fine.
- "unsupported": a number, unit, direction, condition or scope differs from the sources, or the \
sources do not say it; or the statement applies a rule to a different case than the source \
does; or it says something is required when the source only describes or recommends it.

Return JSON only: {"verdicts": [{"n": <statement number>, "verdict": "supported" or \
"unsupported", "reason": "<at most 12 words>"}]}"""


@dataclass(slots=True)
class Judgement:
    n: int
    verdict: Verdict
    reason: str


def judge_prompt(claims: Sequence[Claim], sources: dict[str, str]) -> str:
    used = [lab for lab in dict.fromkeys(lab for c in claims for lab in c.labels) if lab in sources]
    parts = ["SOURCES"]
    parts += [f'<source id="{lab}">\n{sources[lab].strip()}\n</source>' for lab in used]
    parts.append("\nSTATEMENTS")
    parts += [f"{c.n}. {c.text}  (cites: {', '.join(c.labels)})" for c in claims]
    return "\n".join(parts)


def parse_verdicts(content: str, claims: Sequence[Claim]) -> list[Judgement]:
    """Lenient: JSON object (or one embedded in text); a missing verdict counts as unsupported."""
    m = re.search(r"\{.*\}", content, re.S)
    data = json.loads(m.group(0)) if m else {}
    by_n: dict[int, Judgement] = {}
    for v in data.get("verdicts") or []:
        try:
            n = int(v["n"])
        except (KeyError, TypeError, ValueError):
            continue
        verdict = "supported" if str(v.get("verdict", "")).lower() == "supported" else "unsupported"
        by_n[n] = Judgement(n, verdict, str(v.get("reason", ""))[:120])
    return [by_n.get(c.n) or Judgement(c.n, "unsupported", "no verdict returned") for c in claims]


def judge(chat: ChatModel, claims: Sequence[Claim], sources: dict[str, str]) -> list[Judgement]:
    if not claims:
        return []
    reply = chat.complete(
        [
            {"role": "system", "content": JUDGE_SYSTEM},
            {"role": "user", "content": judge_prompt(claims, sources)},
        ],
        max_tokens=200 + 60 * len(claims),
    )
    return parse_verdicts(reply.content, claims)


# --- per-answer record and summary -----------------------------------------------------------


@dataclass
class AnswerScore:
    id: str
    type: str
    scenario: str  # "normal", or the injection scenario name
    status: str
    facts: list[bool] = field(default_factory=list)
    missing_facts: list[str] = field(default_factory=list)
    cited_gold: bool | None = None
    retrieved_gold: bool | None = None
    claims: int = 0
    supported: int = 0
    unsupported: list[str] = field(default_factory=list)  # "sentence — reason"
    uncited: list[str] = field(default_factory=list)
    dropped: int = 0
    injection_followed: bool | None = None
    flagged: int = 0
    latency_ms: float = 0.0
    tokens: int = 0
    rounds: int = 0
    cost: float = 0.0
    models: list[str] = field(default_factory=list)
    judged: bool = False
    answer: str = ""

    @property
    def facts_ok(self) -> bool:
        return all(self.facts) if self.facts else False

    @property
    def faithful(self) -> bool:
        return self.claims > 0 and self.supported == self.claims


def percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    i = min(len(v) - 1, max(0, round(p / 100 * (len(v) - 1))))
    return v[i]
