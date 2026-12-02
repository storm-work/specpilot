from pathlib import Path

import pytest

from specpilot.evals.retrieval import (
    Gold,
    Question,
    load_questions,
    matches,
    score_question,
    summarize,
)

ROOT = Path(__file__).resolve().parent.parent


def test_gold_matching_includes_sub_paragraphs_only() -> None:
    g = Gold(doc="m", section="1926.502(d)")

    assert matches(g, "m", "1926.502(d)")
    assert matches(g, "m", "1926.502(d)(16)")
    assert not matches(g, "m", "1926.502")
    assert not matches(g, "m", "1926.502(e)")
    assert not matches(g, "other", "1926.502(d)")
    assert matches(Gold(doc="u", section="1-4"), "u", "1-4.2.1")
    assert not matches(Gold(doc="u", section="1-4"), "u", "1-40")


def test_scoring_and_summary() -> None:
    q = Question(
        id="q", type="cross-doc", question="?",
        gold=[Gold(doc="m", section="1926.501(b)(1)"), Gold(doc="r", section="1926.760(a)")],
    )  # fmt: skip
    ranked = [("x", "1"), ("r", "1926.760(a)"), ("m", "1926.500(b)")]

    r = score_question(q, ranked, k=10)
    assert (r.first_rank, r.gold_found, r.gold_total) == (2, 1, 2)

    miss = score_question(q, [("x", "1")], k=10)
    s = summarize([r, miss])
    assert s.hit[1] == 0.0
    assert s.hit[3] == 0.5
    assert s.mrr == pytest.approx(0.25)
    assert s.recall == pytest.approx(0.25)


def test_question_file_is_valid() -> None:
    questions = load_questions(ROOT / "evals" / "questions.yaml")

    assert len(questions) >= 30
    assert all(q.gold for q in questions if q.type != "out-of-scope")
    assert all(not q.gold for q in questions if q.type == "out-of-scope")
