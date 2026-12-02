# ADR 0002: Retrieval fusion: vector + exact references (keyword list off by default)

**Status:** accepted · 2 Dec 2026

## Context
DESIGN.md planned hybrid retrieval: Postgres full-text (keyword) + pgvector (vector), fused with Reciprocal Rank Fusion, on the expectation that standards are full of exact terms that embeddings miss. M1 added a third list, **exact references**: identifiers in the question (`1926.502(d)(16)`, `§ 3-4.2`, `UFC 3-301-01 1-4.2`) looked up directly on `section_path`.

The first retrieval eval (42 hand-written questions with gold sections over 12 documents, `evals/questions.yaml`) measured each list and several fusions.

## Measurements (`evals/results/retrieval_baseline.md`)
| Configuration | hit@1 | hit@5 | MRR |
|---|---|---|---|
| keyword only (OR'ed terms, `ts_rank_cd`) | 29% | 48% | 0.357 |
| vector only (`voyage-4-lite`, HNSW cosine) | 86% | 98% | 0.906 |
| hybrid, equal RRF weights | 55% | 88% | 0.684 |
| hybrid, keyword 0.3 · exact 2.0 | 69% | 88% | 0.790 |
| hybrid, keyword 0.1 · exact 2.0 | 81% | 98% | 0.885 |
| **vector + exact references (keyword 0)** | **88%** | **100%** | **0.929** |

Why the keyword list hurts: questions rarely contain every word of a section, so terms are OR'ed, and then long sections (appendices, definitions lists) match on common words ("feet", "employee", "protection") and outrank the answer. With equal weights that noise pulls good vector hits down. Exact references fix the one thing vectors miss: on exact-reference questions vector-only finds the cited paragraph in 1 of 2, fusion with exact references in 2 of 2.

## Decision
Default fusion: **vector (weight 1.0) + exact references (weight 2.0)**; the keyword list has weight 0 and is skipped. It stays available (`--mode keyword`, `weights=`), and the eval keeps reporting every configuration, so the choice can be revisited with data.

## Caveats (stated in the README too)
- **Small set, chosen on the same data.** Six configurations compared on 42 questions; the gap between the top two (0.929 vs 0.906) is two or three questions. The choice is structural (drop a list that measurably adds noise), not a fine-tuned weight.
- **The questions favour paraphrase.** They were written to avoid copying the source wording, which handicaps keyword search. Next: add questions in the documents' own terms (as an expert would type them) and re-run; if keyword search earns its place there, it comes back with a small weight.
- Re-ranking (M5) is the next measured step; a reranker over vector + exact candidates may change this picture again.

## Consequences
- ✅ Better ranking (MRR 0.684 → 0.929 vs the planned design) and one query fewer per search.
- ✅ Exact identifiers still work, through their own list, which is what keyword search was meant to provide.
- ❌ Depends more on the embedding provider: if Voyage is down, search degrades to exact references only (planned fallback: switch to keyword mode on embedding errors).
