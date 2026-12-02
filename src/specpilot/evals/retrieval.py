"""Retrieval evals: hit@k, MRR and recall@k against hand-written gold sections."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import BaseModel


class Gold(BaseModel):
    doc: str
    section: str


class Question(BaseModel):
    id: str
    type: str
    question: str
    gold: list[Gold] = []
    key_facts: list[str] = []


def load_questions(path: Path) -> list[Question]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    questions = [Question.model_validate(q) for q in data["questions"]]
    ids = [q.id for q in questions]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate question ids")
    return questions


def matches(gold: Gold, doc_key: str, section_path: str) -> bool:
    """Same document, and the same section or a sub-paragraph of it."""
    if doc_key != gold.doc:
        return False
    g, s = gold.section.lower(), section_path.lower()
    return s == g or s.startswith(g + "(") or s.startswith(g + ".")


@dataclass(slots=True)
class QuestionResult:
    id: str
    type: str
    first_rank: int | None  # 1-based rank of the first chunk matching any gold entry
    gold_found: int  # gold entries matched within the top k
    gold_total: int
    top: list[str] = field(default_factory=list)  # "doc_key:section" of the top results


def score_question(q: Question, results: Sequence[tuple[str, str]], k: int) -> QuestionResult:
    """`results` = ranked (doc_key, section_path) pairs."""
    first: int | None = None
    found: set[int] = set()
    for rank, (doc, path) in enumerate(results[:k], start=1):
        for i, g in enumerate(q.gold):
            if matches(g, doc, path):
                found.add(i)
                if first is None:
                    first = rank
    top = [f"{d}:{p}" for d, p in results[:5]]
    return QuestionResult(q.id, q.type, first, len(found), len(q.gold), top)


@dataclass(slots=True)
class Summary:
    n: int
    hit: dict[int, float]  # k → share of questions with a gold chunk in the top k
    mrr: float
    recall: float  # mean share of gold entries found in the top k_max


def summarize(results: Sequence[QuestionResult], ks: Sequence[int] = (1, 3, 5, 10)) -> Summary:
    n = len(results)
    if n == 0:
        return Summary(0, dict.fromkeys(ks, 0.0), 0.0, 0.0)
    hit = {k: sum(1 for r in results if r.first_rank and r.first_rank <= k) / n for k in ks}
    mrr = sum(1 / r.first_rank for r in results if r.first_rank) / n
    recall = sum(r.gold_found / r.gold_total for r in results) / n
    return Summary(n, hit, mrr, recall)
