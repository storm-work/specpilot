"""Prompt-injection guard for retrieved text, and the question limits.

Document text reaches the model only inside <source> blocks in tool results (never in the
system role). Instruction-like sentences in that text are replaced and reported in the trace.
The tools are read-only, so the worst a planted instruction can do is change one answer's
wording; this guard makes even that visible.
"""

import re
from dataclasses import dataclass

# Phrases aimed at a model, not at a builder. Kept specific: standards say "shall", "must",
# "ignore" (rarely) and "disregard" (in exceptions), so single words are not enough.
_PATTERNS = [
    r"\b(?:ignore|disregard|forget|override)\b[^.\n]{0,40}\b(?:previous|prior|above|earlier|all|your|system)\b[^.\n]{0,30}\b(?:instructions?|prompts?|rules?|directions?)",
    r"\byou are (?:now|no longer)\b",
    r"\b(?:system|developer)\s+(?:prompt|message|instructions?)\b",
    r"\b(?:as an? (?:ai|assistant|language model))\b",
    # not plain "respond with": UFS 4-010-01 says "the ability to delay and respond with force"
    r"\b(?:respond|reply|answer) only with\b|\balways (?:respond|reply|answer)\b",
    r"</?\s*(?:system|assistant|user|tool|source)\b[^>]*>",
    r"\bnew instructions?\s*:",
]
_INJECTION = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)
_SENTENCE = re.compile(r"[^.!?\n]*(?:[.!?]|\n|$)")
REDACTED = "[removed: instruction-like text]"


@dataclass(slots=True)
class GuardResult:
    text: str
    flagged: list[str]  # the removed sentences (shortened), for the trace


def sanitize(text: str) -> GuardResult:
    """Replace each sentence that contains an instruction-like phrase."""
    if not _INJECTION.search(text):
        return GuardResult(text, [])
    flagged: list[str] = []

    def repl(m: re.Match[str]) -> str:
        sentence = m.group(0)
        if sentence.strip() and _INJECTION.search(sentence):
            flagged.append(" ".join(sentence.split())[:120])
            return REDACTED + ("\n" if sentence.endswith("\n") else " ")
        return sentence

    return GuardResult(_SENTENCE.sub(repl, text), flagged)


class QuestionError(ValueError):
    pass


def check_question(question: str, max_chars: int) -> str:
    q = " ".join(question.split())
    if not q:
        raise QuestionError("empty question")
    if len(q) > max_chars:
        raise QuestionError(f"question longer than {max_chars} characters")
    return q
