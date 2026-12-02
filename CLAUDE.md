# Project context: SpecPilot

> Loaded automatically for sessions in this folder (after `Alex/CLAUDE.md` and `Portfolios-IT/CLAUDE.md`).
> Design: `docs/DESIGN.md` · ADRs: `docs/adr/` · Plan: `../PORTFOLIO_PLAN.md` §2 P2.

## One-liner
An agentic RAG assistant that answers questions about public US building criteria (UFC, OSHA construction, FEMA guides) with section-level citations, measured by an eval harness, with its tools also exposed as an MCP server.

## Why it exists (portfolio purpose)
- **Proves CV claim(s):** agentic RAG (hybrid retrieval, tool-calling, citations), **evaluation** (retrieval hit@k, LLM-as-judge faithfulness), **MCP**, Python/FastAPI backend, cost/latency logging, prompt-injection defence. Fills the "RAG is thin" and "no public Python repo" gaps in `../../Job/A_Software-AI-Engineer/CV/FOCUS_KITS.md`.
- **Target roles:** IT-2 / IT-3 (AI engineer, Python backend) ★★★ · X-5 (AI for AEC) ★★ · IT-1 ★
- **Type:** NEW · Tag **A** (an AEC-flavoured corpus, but the skills shown are general AI engineering)

## Scope
- **MVP (M1–M4):** ingest ~15–25 public PDFs → section-aware chunks → hybrid search (Postgres full-text + pgvector, fused with RRF) → agent with tools and citations → MCP server → Streamlit UI → eval harness with results in the README.
- **Stretch (M5+):** re-ranking (Voyage rerank) as the measured "X% → Y%" improvement, React UI on Cloudflare Pages (replaces Streamlit), blog post + video.
- **Out of scope:** user accounts, user uploads (fixed corpus only), copyrighted standards (Eurocodes, ISO, ASTM, ICC codes), OCR of scanned PDFs, fine-tuning.

## Stack and key decisions
| Decision | Choice | Why |
|---|---|---|
| Backend | Python 3.12, FastAPI, uv, ruff, pytest | Plan default; Render image `python:3.12-slim` |
| Corpus | UFC (wbdg.org) + OSHA 29 CFR 1926 (eCFR) + FEMA building-science guides | Public domain, AEC tie-in, many tables and cross-references. ADR 0001 |
| Database | Neon project `specpilot`: `production` = demo, `dev` = development; pgvector + Postgres full-text search | One store for vectors, keywords and metadata |
| Retrieval | Hybrid: `tsvector` (BM25-like) + pgvector HNSW, Reciprocal Rank Fusion | Standards are full of exact terms ("UFC 3-600-01", "1926.451") that vectors miss |
| Embeddings | **Voyage AI `voyage-4-lite`** (hosted free tier: 200M tokens/account), 1024 dims; Jina as fallback behind the same interface | Alex's choice (1 Dec 2026): $0 and light on Render RAM. ADR 0001 |
| Chat model | OpenAI-compatible Chat Completions, **Groq** `gpt-oss-120b` → `gpt-oss-20b` fallback | $0; same approach as IfcDelta ADR 0004; provider swappable via base URL |
| Agent | Own tool loop (hard caps on rounds/tokens, tool trace, provider fallback) | Same reasons as IfcDelta ADR 0004; trace is scored by evals |
| MCP | Official Python `mcp` SDK (FastMCP), stdio + streamable HTTP | Same tool functions as the agent, no duplication |
| UI | **Streamlit now, React later** (Alex, 1 Dec 2026) | Ship M4 fast; React on Cloudflare Pages after the evals |
| Hosting | Render free Docker web services (API, Streamlit), Frankfurt | Same as IfcDelta |
| CI | `ci-python.yml` (ruff + pytest, Postgres 18 service), `docker.yml` | No local Docker |

## Clean-room note
New project; not a re-implementation of client or employer work (PMtech's AI tools stay private; this shows the skill on public data). Corpus: US government works only (public domain), each listed in `corpus/sources.yaml` with URL, licence note and checksum. Raw PDFs are downloaded by script and **not committed**. Check each document's front matter for "Approved for public release; distribution unlimited" and leave out any third-party copyrighted figures or tables.

## Milestones
| # | Milestone | Done? | Date |
|---|---|---|---|
| M0 | Scaffold: FastAPI skeleton, CI, Dockerfile, docs | ☑ | 1 Dec 2026 |
| M1 | Corpus manifest + download → PDF parsing → section-aware chunking → embeddings → hybrid retrieval + **eval baseline** (hit@k, MRR) | ☐ | |
| M2 | Agent with tools + citations + injection guard + cost/latency logging; answer evals (faithfulness, citation accuracy) | ☐ | |
| M3 | MCP server (same tools) + a test with an MCP client | ☐ | |
| M4 | Streamlit UI + Docker/CI green + README with eval table + Render deploy | ☐ | |
| M5 | Re-ranking as the measured improvement · video · blog post · CV/LinkedIn sync | ☐ | |
| M6 | (later) React UI on Cloudflare Pages | ☐ | |

## Status / next steps *(update at the end of every session)*
- **Last session (1–2 Dec 2026):** `Continue project`, M1 slice 1 (corpus → parse → chunk). Done:
  - CLI `uv run specpilot fetch|parse` (`src/specpilot/cli.py`, `ingest/`). Fetch verifies/records sha256 in `corpus/sources.yaml`; parse writes `data/local/chunks.jsonl` (git-ignored).
  - Corpus frozen at **12 documents, 1,765 chunks, ~270k tokens**: OSHA 1926 E, L, M, P, Q, R, X via the eCFR API (`ingest/ecfr.py`, citations like `1926.502(d)(16)`) · UFC 1-200-01, 3-101-01, 3-301-01 via WBDG **Export → JSON** zips saved by hand (`ingest/wbdg.py`) · UFS 3-600-01, 4-010-01 as PDFs saved by hand (`ingest/pdf_ufc.py`), `binding: false` (UFS are advisory).
  - Findings (in ADR 0001): wbdg.org is a JS app, current UFCs have no PDF, don't scrape its private API; UFC 3-600-01 and 4-010-01 have no export (only the UFS PDFs); fema.gov returns 403 → FEMA left out for now. PyMuPDF is AGPL (fine for a public repo).
  - Config accepts `GROQ_API_KEY` as an alias of `LLM_API_KEY`. Neon `dev` URL, Voyage and Groq keys are in `.env`; repo `storm-work/specpilot` exists.
  - 28 tests, ruff clean. `httpx2` checked: genuine (pydantic/httpx2, by httpx's author); switch deferred, warning only.
- **Next (M1 slice 2):** Alembic schema on Neon `dev` (`documents`, `chunks` with generated `tsvector` + `vector(1024)` HNSW, upsert by `chunk_id`) → `specpilot load` with Voyage embeddings (batched, back-off; embed text = doc number + section path + heading + text) → hybrid search (keyword + vector + RRF, exact-id match on section paths) → 30–50 eval questions with gold sections (include "is this mandatory?" UFS questions) → baseline hit@k / MRR in `evals/results/`.
- **Known gaps:** UFS 4-010-01 appendix tables are plain text; UFC figures (images) not ingested; WBDG page links (`url:`) for the 3 UFC entries are still empty (Alex to paste via "Copy link").
- **Open questions for Alex:** none blocking. Optional: more UFC exports later (candidates listed in `sources.yaml`).
