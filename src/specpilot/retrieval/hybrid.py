"""Hybrid retrieval: keyword (Postgres full-text) + vector (pgvector) + exact references,
fused with Reciprocal Rank Fusion (RRF).

Why three lists: building criteria are full of identifiers ("1926.502(d)(16)", "§ 3-4.2",
"UFC 3-301-01") that embeddings blur, while paraphrased questions ("how strong must a
guardrail be?") need the vector side. RRF needs no score calibration between the lists.
"""

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

import psycopg

from specpilot.providers.embeddings import Embedder
from specpilot.store.db import vector_literal

Mode = Literal["hybrid", "keyword", "vector"]
RRF_K = 60
# List weights in the fusion (ADR 0002, evals/results/retrieval_baseline.md). Measured on the
# 42-question set: equal weights MRR 0.684, keyword 0.3 → 0.790, keyword 0.1 → 0.885,
# vector + exact references only → 0.929 (vector alone 0.906). The OR'ed keyword list adds
# noise; an explicit identifier in the question is unambiguous and outranks everything.
# A weight of 0 skips that list entirely.
WEIGHTS: dict[str, float] = {"vector": 1.0, "keyword": 0.0, "exact": 2.0}
EQUAL_WEIGHTS: dict[str, float] = {"vector": 1.0, "keyword": 1.0, "exact": 1.0}

# 1926.502(d)(16), 1926.451 → CFR section / paragraph
_CFR_REF = re.compile(r"(?<![\w.-])(\d{4}\.\d{1,4})((?:\([a-zA-Z0-9]{1,4}\))*)")
# 3-4.2, A-1.3 (needs a dot), or §/para/section 3-4 → UFC paragraph; not "3-600-01"
_UFC_PARA = re.compile(r"(?<![\w-])((?:[1-9]\d?|[A-H])-\d{1,3}(?:\.\d{1,3})+)(?![\w-])")
_UFC_PARA_PREFIXED = re.compile(
    r"(?:§|\bpara(?:graph)?\.?|\bsection)\s*((?:[1-9]\d?|[A-H])-\d{1,3}(?:\.\d{1,3})*)(?![\w-])",
    re.IGNORECASE,
)
# UFC 3-301-01 / UFS 4-010-01 → restrict paragraph refs to that document
_DOC_NUMBER = re.compile(r"\b(UF[CS])\s*(\d-\d{3}-\d{2})\b", re.IGNORECASE)


@dataclass(slots=True)
class Hit:
    chunk_id: str
    doc_key: str
    doc_number: str
    section_path: str
    heading: str
    text: str
    kind: str
    link: str | None
    page_start: int | None
    binding: bool
    score: float
    ranks: dict[str, int] = field(default_factory=dict)  # list name → 1-based rank

    @property
    def citation(self) -> str:
        """`29 CFR 1926.502(d)(16)`, `UFC 3-301-01 §1-4.2`, `UFS 4-010-01 §6-4.1, p. 78`."""
        if " CFR " in self.doc_number:
            title = self.doc_number.split(" CFR ", 1)[0]
            if _CFR_REF.match(self.section_path):
                return f"{title} CFR {self.section_path}"
            # "Appendix C to Subpart M" → "29 CFR 1926, Appendix C to Subpart M"
            return f"{self.doc_number.split(' Subpart', 1)[0]}, {self.section_path}"
        page = f", p. {self.page_start}" if self.page_start else ""
        return f"{self.doc_number} §{self.section_path}{page}"


@dataclass(slots=True)
class SearchResult:
    hits: list[Hit]
    timings_ms: dict[str, float]
    refs: list[str]


def extract_refs(query: str) -> tuple[list[str], list[str], list[str]]:
    """→ (cfr paths, ufc paragraph paths, document numbers) mentioned in the query."""
    cfr = [m.group(1) + m.group(2) for m in _CFR_REF.finditer(query)]
    ufc = [m.group(1) for m in _UFC_PARA.finditer(query)]
    ufc += [m.group(1) for m in _UFC_PARA_PREFIXED.finditer(query) if m.group(1) not in ufc]
    docs = [f"{m.group(1).upper()} {m.group(2)}" for m in _DOC_NUMBER.finditer(query)]
    return cfr, ufc, docs


def rrf(
    lists: dict[str, Sequence[str]],
    k: int = RRF_K,
    weights: dict[str, float] | None = None,
) -> list[tuple[str, float, dict[str, int]]]:
    """Weighted Reciprocal Rank Fusion: score(c) = Σ w_list / (k + rank_list(c))."""
    scores: dict[str, float] = {}
    ranks: dict[str, dict[str, int]] = {}
    for name, ids in lists.items():
        w = (weights or {}).get(name, 1.0)
        for rank, cid in enumerate(ids, start=1):
            scores[cid] = scores.get(cid, 0.0) + w / (k + rank)
            ranks.setdefault(cid, {})[name] = rank
    ordered = sorted(scores, key=lambda c: (-scores[c], c))
    return [(c, scores[c], ranks[c]) for c in ordered]


def keyword_ids(
    conn: psycopg.Connection, query: str, limit: int, doc_keys: Sequence[str] | None
) -> list[str]:
    # plainto_tsquery ANDs every word; OR them instead and let ts_rank_cd reward coverage.
    rows = conn.execute(
        """
        WITH q AS (
            SELECT nullif(replace(plainto_tsquery('english', %(q)s)::text, ' & ', ' | '), '')
                   AS text
        )
        SELECT c.chunk_id
        FROM chunks c, q
        WHERE q.text IS NOT NULL
          AND c.tsv @@ to_tsquery('english', q.text)
          AND (%(docs)s::text[] IS NULL OR c.doc_key = ANY(%(docs)s::text[]))
        ORDER BY ts_rank_cd(c.tsv, to_tsquery('english', q.text), 1) DESC, c.chunk_id
        LIMIT %(limit)s
        """,
        {"q": query, "docs": list(doc_keys) if doc_keys else None, "limit": limit},
    ).fetchall()
    return [r[0] for r in rows]


def vector_ids(
    conn: psycopg.Connection,
    query_vector: Sequence[float],
    limit: int,
    doc_keys: Sequence[str] | None,
) -> list[str]:
    conn.execute("SET LOCAL hnsw.ef_search = 100")
    rows = conn.execute(
        """
        SELECT chunk_id FROM chunks
        WHERE embedding IS NOT NULL
          AND (%(docs)s::text[] IS NULL OR doc_key = ANY(%(docs)s::text[]))
        ORDER BY embedding <=> %(v)s::vector
        LIMIT %(limit)s
        """,
        {
            "v": vector_literal(query_vector),
            "docs": list(doc_keys) if doc_keys else None,
            "limit": limit,
        },
    ).fetchall()
    return [r[0] for r in rows]


def exact_ref_ids(
    conn: psycopg.Connection, query: str, limit: int, doc_keys: Sequence[str] | None
) -> tuple[list[str], list[str]]:
    cfr, ufc, doc_numbers = extract_refs(query)
    refs = cfr + ufc
    if not refs:
        return [], []
    rows = conn.execute(
        """
        SELECT c.chunk_id
        FROM chunks c JOIN documents d ON d.key = c.doc_key
        JOIN unnest(%(refs)s::text[]) WITH ORDINALITY AS r(path, n)
          ON lower(c.section_path) = lower(r.path)
          OR lower(c.section_path) LIKE lower(r.path) || '(%%'
          OR lower(c.section_path) LIKE lower(r.path) || '.%%'
        WHERE (%(docs)s::text[] IS NULL OR c.doc_key = ANY(%(docs)s::text[]))
          AND (%(nums)s::text[] IS NULL OR r.path ~ '^\\d+\\.' OR d.doc_number = ANY(%(nums)s))
        ORDER BY r.n, length(c.section_path), c.ordinal
        LIMIT %(limit)s
        """,
        {
            "refs": refs,
            "docs": list(doc_keys) if doc_keys else None,
            "nums": doc_numbers or None,
            "limit": limit,
        },
    ).fetchall()
    return [r[0] for r in rows], refs


def load_hits(
    conn: psycopg.Connection, fused: list[tuple[str, float, dict[str, int]]]
) -> list[Hit]:
    if not fused:
        return []
    rows = conn.execute(
        """
        SELECT c.chunk_id, c.doc_key, d.doc_number, c.section_path, c.heading, c.text, c.kind,
               c.link, c.page_start, d.binding
        FROM chunks c JOIN documents d ON d.key = c.doc_key
        WHERE c.chunk_id = ANY(%s)
        """,
        ([cid for cid, _, _ in fused],),
    ).fetchall()
    by_id = {r[0]: r for r in rows}
    return [
        Hit(*by_id[cid], score=score, ranks=ranks) for cid, score, ranks in fused if cid in by_id
    ]


def search(
    conn: psycopg.Connection,
    embedder: Embedder | None,
    query: str,
    *,
    k: int = 10,
    mode: Mode = "hybrid",
    doc_keys: Sequence[str] | None = None,
    candidates: int = 30,
    weights: dict[str, float] | None = None,
) -> SearchResult:
    """Top-k chunks for a query. `mode` exists so evals can compare the parts."""
    # Query embedding first, outside the transaction (network call).
    qvec = None
    timings: dict[str, float] = {}
    if mode in ("hybrid", "vector"):
        if embedder is None:
            raise ValueError("vector search needs an embedder")
        t = time.perf_counter()
        qvec = embedder.embed([query], "query")[0]
        timings["embed_ms"] = (time.perf_counter() - t) * 1000

    lists: dict[str, list[str]] = {}
    refs: list[str] = []
    with conn.transaction():  # short read transaction; SET LOCAL applies to it only
        # Weights only shape the hybrid fusion; a single-mode search keeps all its lists.
        w = (weights if weights is not None else WEIGHTS) if mode == "hybrid" else EQUAL_WEIGHTS
        if mode == "keyword" or (mode == "hybrid" and w.get("keyword", 1.0) > 0):
            t = time.perf_counter()
            lists["keyword"] = keyword_ids(conn, query, candidates, doc_keys)
            timings["keyword_ms"] = (time.perf_counter() - t) * 1000
        if mode in ("hybrid", "keyword"):
            t = time.perf_counter()
            exact, refs = exact_ref_ids(conn, query, candidates, doc_keys)
            if exact:
                lists["exact"] = exact
            timings["exact_ms"] = (time.perf_counter() - t) * 1000
        if qvec is not None:
            t = time.perf_counter()
            lists["vector"] = vector_ids(conn, qvec, candidates, doc_keys)
            timings["vector_ms"] = (time.perf_counter() - t) * 1000
        fused = rrf(lists, weights=w)[:k]
        hits = load_hits(conn, fused)
    return SearchResult(hits, timings, refs)
