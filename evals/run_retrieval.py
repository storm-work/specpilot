"""Retrieval eval: compare keyword, vector and hybrid search on evals/questions.yaml.

    uv run python evals/run_retrieval.py [--label baseline] [-k 10]

Needs DATABASE_URL (loaded, embedded corpus) and VOYAGE_API_KEY (query embeddings: about one
call per question, cached across modes). Writes evals/results/retrieval_<label>.md (committed)
and evals/runs/retrieval_<label>.json (per-question detail, git-ignored).
"""

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from specpilot.evals.retrieval import (
    QuestionResult,
    Summary,
    load_questions,
    matches,
    score_question,
    summarize,
)
from specpilot.providers.embeddings import Embedder, InputType, make_embedder
from specpilot.retrieval.hybrid import EQUAL_WEIGHTS, WEIGHTS, search
from specpilot.store.db import connect

ROOT = Path(__file__).resolve().parent.parent
# name → (search mode, fusion weights)
MODES = {
    "keyword": ("keyword", None),
    "vector": ("vector", None),
    "hybrid (equal RRF)": ("hybrid", EQUAL_WEIGHTS),
    "hybrid (keyword 0.3)": ("hybrid", {"vector": 1.0, "keyword": 0.3, "exact": 2.0}),
    "hybrid (keyword 0.1)": ("hybrid", {"vector": 1.0, "keyword": 0.1, "exact": 2.0}),
    "vector + exact (default)": ("hybrid", WEIGHTS),
}


class CachedEmbedder:
    """Embeds each query once; the cache is kept on disk (git-ignored) so re-runs are free."""

    def __init__(self, inner: Embedder, path: Path) -> None:
        self.inner, self.model, self.dimensions = inner, inner.model, inner.dimensions
        self.path = path
        self.cache: dict[str, list[float]] = (
            json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        )

    def _key(self, text: str, input_type: str) -> str:
        return f"{self.model}|{self.dimensions}|{input_type}|{text}"

    def embed(self, texts, input_type: InputType):
        missing = [t for t in texts if self._key(t, input_type) not in self.cache]
        if missing:
            for t, v in zip(missing, self.inner.embed(missing, input_type), strict=True):
                self.cache[self._key(t, input_type)] = v
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.cache), encoding="utf-8")
        return [self.cache[self._key(t, input_type)] for t in texts]


def check_gold_exists(conn, questions) -> list[str]:
    rows = conn.execute("SELECT doc_key, section_path FROM chunks").fetchall()
    missing = []
    for q in questions:
        for g in q.gold:
            if not any(matches(g, d, p) for d, p in rows):
                missing.append(f"{q.id}: {g.doc} {g.section}")
    return missing


def table(summaries: dict[str, Summary], ks=(1, 3, 5, 10)) -> str:
    head = "| Mode | " + " | ".join(f"hit@{k}" for k in ks) + " | MRR | recall@10 |"
    sep = "|---|" + "---|" * (len(ks) + 2)
    lines = [head, sep]
    for mode, s in summaries.items():
        cells = " | ".join(f"{s.hit[k]:.0%}" for k in ks)
        lines.append(f"| {mode} | {cells} | {s.mrr:.3f} | {s.recall:.0%} |")
    return "\n".join(lines)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="baseline")
    ap.add_argument("-k", type=int, default=10)
    args = ap.parse_args()

    questions = [q for q in load_questions(ROOT / "evals" / "questions.yaml") if q.gold]
    embedder = CachedEmbedder(make_embedder(), ROOT / "evals" / "runs" / "query_embeddings.json")
    per_mode: dict[str, list[QuestionResult]] = {}
    with connect() as conn:
        missing = check_gold_exists(conn, questions)
        if missing:
            print("Gold sections not found in the database:\n  " + "\n  ".join(missing))
            return 2
        for name, (mode, weights) in MODES.items():
            per_mode[name] = []
            for q in questions:
                res = search(conn, embedder, q.question, k=args.k, mode=mode, weights=weights)
                ranked = [(h.doc_key, h.section_path) for h in res.hits]
                per_mode[name].append(score_question(q, ranked, args.k))

    overall = {m: summarize(r) for m, r in per_mode.items()}
    by_type: dict[str, dict[str, Summary]] = defaultdict(dict)
    types = sorted({q.type for q in questions})
    for mode, results in per_mode.items():
        for t in types:
            by_type[t][mode] = summarize([r for r in results if r.type == t])

    when = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    md = [
        f"# Retrieval eval: {args.label}",
        "",
        f"{when} · {len(questions)} questions with gold sections · top-{args.k} · "
        f"embeddings `{embedder.model}` · RRF k=60, 30 candidates per list",
        "",
        "## Overall",
        "",
        table(overall),
        "",
        "## By question type (hit@5)",
        "",
        "| Type | n | " + " | ".join(MODES) + " |",
        "|---|---|" + "---|" * len(MODES),
    ]
    for t in types:
        s = by_type[t]
        n = next(iter(s.values())).n
        md.append(f"| {t} | {n} | " + " | ".join(f"{s[m].hit[5]:.0%}" for m in MODES) + " |")
    default = "vector + exact (default)"
    misses = [r for r in per_mode[default] if not (r.first_rank and r.first_rank <= 5)]
    md += ["", f"## Misses of {default} (gold not in top 5)", ""]
    md += [
        f"- `{r.id}` (rank {r.first_rank or '>10'}): top = {', '.join(r.top[:3])}" for r in misses
    ]
    if not misses:
        md.append("- none")
    report = "\n".join(md) + "\n"

    out_md = ROOT / "evals" / "results" / f"retrieval_{args.label}.md"
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(report, encoding="utf-8")
    out_json = ROOT / "evals" / "runs" / f"retrieval_{args.label}.json"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(
        json.dumps({m: [asdict(r) for r in rs] for m, rs in per_mode.items()}, indent=1),
        encoding="utf-8",
    )
    print(report)
    print(f"-> {out_md.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
