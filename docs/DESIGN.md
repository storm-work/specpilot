# SpecPilot: design

Decisions: [ADR 0001](adr/0001-corpus-and-providers.md). Scope and milestones: `../CLAUDE.md`.

## Architecture

```
                 ┌──────────── offline (CLI) ────────────┐
corpus/sources.yaml → fetch → parse (pymupdf) → chunk (section-aware) → embed (Voyage) → Postgres
                                                                                         │
 Streamlit UI ──HTTP──► FastAPI  /api/ask ─► Agent loop ─► tools ─► hybrid search ◄──────┤ pgvector + tsvector
 MCP clients  ──MCP───► MCP server ─────────────────────► tools ─┘                       │ (Neon)
                                    │
                                    └─► Groq (chat, tool calls)       request log (tokens, cost, latency)
```

## Package layout
```
src/specpilot/
├─ config.py          settings (.env / environment)
├─ api.py             FastAPI app
├─ ingest/            fetch, parse, chunk, embed (CLI: `uv run specpilot ingest`)
├─ store/             schema (Alembic migrations), repositories
├─ retrieval/         keyword, vector, hybrid (RRF), later rerank
├─ providers/         Embedder + ChatModel protocols; voyage, jina, openai_compat
├─ agent/             tool loop, tools, prompts, guards, citations
└─ mcp_server.py      FastMCP server exposing the same tools
evals/
├─ questions.yaml     30–50 questions with gold sections and key facts
├─ run_retrieval.py   hit@k, MRR, recall@k per config
├─ run_answers.py     faithfulness + citation accuracy (LLM-as-judge) + refusal checks
└─ results/           committed summaries (tables for the README)
```

## Data model (Postgres)
| Table | Columns (key ones) |
|---|---|
| `documents` | id, source_key, title, doc_number (e.g. `UFC 3-600-01`), edition, url, sha256, pages |
| `chunks` | id, document_id, section_path (e.g. `3-4.2`), heading, page_start/end, text, kind (`text`/`table`), tokens, `tsv tsvector` (generated, GIN index), `embedding vector(1024)` (HNSW, cosine), embedding_model |
| `requests` | id, created_at, question_hash, model, prompt/completion tokens, embed tokens, est_cost_usd, latency_ms (total / retrieval / llm), tool_calls jsonb, status |

## Retrieval
1. **Keyword:** `websearch_to_tsquery('english', q)` ranked by `ts_rank_cd`. Exact identifiers (`1926.451`, `UFC 3-600-01`) are also matched against `doc_number`/`section_path`.
2. **Vector:** query embedding (Voyage, `input_type=query`) → cosine top-k on HNSW.
3. **Fusion:** Reciprocal Rank Fusion (k = 60) of both lists → top-n chunks with scores from both sides (shown in the trace).
4. **M5:** Voyage rerank on the fused top-30, measured against the baseline.

## Agent tools (shared with MCP)
| Tool | Does | Guard |
|---|---|---|
| `search_criteria(query, doc?, k?)` | hybrid search, returns chunk ids + snippets + citations | k ≤ 10 |
| `get_section(doc_number, section)` | full text of a section (follows "see 3-4.2") | exact lookup only |
| `get_table(chunk_id)` | a table as rows/columns | table chunks only |
| `compare_requirements(topic, docs[])` | runs the search per document, then lines the results up | ≤ 4 docs |
| `calculate(expression, units?)` | safe arithmetic + unit conversion (no `eval`) | AST whitelist |

Answer rules: every claim cites `[doc_number §section, p. N]`; citations must refer to chunks returned by a tool in this request (checked in code, as in IfcDelta). If the corpus doesn't cover the question, the answer says so (eval questions cover this).

## Safety
- **Prompt injection:** document text is wrapped as data (delimited, never in the system role); the guard strips or flags instruction-like patterns in retrieved text; tools are read-only, so the worst case is a wrong sentence, never an action. There are eval questions for this (planted instruction in a test chunk).
- **Abuse limits** on the demo: rate limit per IP, max question length, caps on rounds and tokens (same pattern as IfcDelta M5).

## Evaluation
| Level | Metric | How |
|---|---|---|
| Retrieval | hit@1/5/10, MRR, recall@10 | gold `(doc_number, section)` per question; no LLM needed, cheap, run on every change |
| Answers | faithfulness (claims supported by cited chunks), citation accuracy, correctness on key facts, refusal when out of scope | LLM-as-judge with a rubric + exact checks on key facts; judge model ≠ answer model where possible |
| Ops | p50/p95 latency, tokens, est. cost per answer | from the `requests` table |

Question set: 30–50 questions written by hand from the documents (lookup, table, cross-reference, comparison, calculation, out-of-scope, injection). Results go into `evals/results/` and the README table; the M5 blog post compares baseline → hybrid → rerank.

## Deployment
Render free Docker web services in Frankfurt: API (`Dockerfile`) and later Streamlit; Neon `production` branch; ingestion runs offline from the dev box or a manual GitHub Actions job, never on the Render instance.
