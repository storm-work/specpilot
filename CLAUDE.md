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
| M1 | Corpus manifest + download → PDF parsing → section-aware chunking → embeddings → hybrid retrieval + **eval baseline** (hit@k, MRR) | ☑ | 2 Dec 2026 |
| M2 | Agent with tools + citations + injection guard + cost/latency logging; answer evals (faithfulness, citation accuracy) | ☑ | 5 Dec 2026 |
| M3 | MCP server (same tools) + a test with an MCP client | ☑ | 5 Dec 2026 |
| M4 | Streamlit UI + Docker/CI green + README with eval table + Render deploy | ☑ | 10 Dec 2026 |
| M5 | Re-ranking as the measured improvement · video · blog post · CV/LinkedIn sync | ☐ | |
| M6 | (later) React UI on Cloudflare Pages | ☐ | |

## Status / next steps *(update at the end of every session)*
- **Where it stands (10 Dec 2026):** M0–M4 done. **Live:** UI https://specpilot-ui.onrender.com/ · API https://specpilot-api.onrender.com (Render free, Frankfurt; Neon `production`; deploys via `deploy.yml` after CI + Docker). Repo public: github.com/storm-work/specpilot. Answers ~1–2 s with Voyage card. Uncommitted: README live link + Mermaid architecture + known limitations + `docs/demo.gif` (recorded headless from the live UI with Playwright).
- **Numbers (for README / CV):**
  - Retrieval (42 questions, 12 docs): vector + exact references hit@1 88%, hit@5 100%, MRR 0.929 (ADR 0002).
  - Answers, seed search on (default), `gpt-oss-120b`, judge `qwen/qwen3.8-27b` (17/18 calibration, 0 false "supported"): key facts 90%, gold cited 100%, gold retrieved 100%, cited sentences supported 86%, fully faithful answers 79%, wrong refusals 0, out-of-scope refused 2/2, invented labels 0, injection followed 0/8, 2.4K tokens and 1.9 s p50 per answer, ~$0.0004 at list prices. Seed off for comparison: 79% / 83% / 86% / 84% / 69%, 3 wrong refusals, 3.8K tokens.
- **Built so far:** corpus 12 docs / 1,765 chunks (OSHA 1926 E, L, M, P, Q, R, X; UFC 1-200-01, 3-101-01, 3-301-01; UFS 3-600-01, 4-010-01 advisory) → Neon pgvector + Voyage `voyage-4-lite` → retrieval (vector + exact refs, RRF) → agent (own tool loop, seed search, `[S#]` labels checked in code, regex guard, request log) → `POST /api/ask`, CLI `ask` → MCP server (`specpilot mcp`, stdio + streamable HTTP; mcp SDK 2.3 `MCPServer`; retrieval tools only, ADR 0004) → evals (`evals/run_retrieval.py`, `evals/run_answers.py`, resumable).
- **M4 slice 1 done (7 Dec 2026, uncommitted):** rate limits on `/api/ask` (`ratelimit.py`: 3/min + 30/day per visitor, 200/day global, 429 + Retry-After; UI passes the visitor address with a shared `UI_API_TOKEN`), `GET /api/documents`, Streamlit UI (`ui/app.py` + tested helpers `ui/specpilot_ui.py`; `ui` uv group, default for dev, excluded from the API image), `ui/Dockerfile`, `render.yaml` (2 services, auto-deploy off), `deploy.yml` (hooks after CI + Docker, smoke test without AI calls), `docs/DEPLOY.md`. 79 tests. Checked live against Neon `dev`: answer + links + trace render, 429 works, Streamlit health ok.
- **Next (M4 slice 2, needs Alex):** Neon `production`: `migrate` + `load` (Voyage card makes it minutes) → Render Blueprint + secrets → GitHub secrets/variables for `deploy.yml` (DEPLOY.md §1–3) → ~~verify the visitor address~~ done 10 Dec: Render sits behind Cloudflare; XFF last hop is Render-internal (changes per request), first hop forgeable; `CF-Connecting-IP` is set by Cloudflare and can't be forged → default `CLIENT_IP_SOURCE` (`/api/whoami` to re-check) → README GIF + architecture diagram, live link. Decide MCP over HTTP (probably not public). **Live (10 Dec 2026):** API + UI on Render at `ac36ea3`; questions took 64–125 s because of Voyage's 3 RPM (no card) → shared query-cached embedder + clearer UI timeout messages (uncommitted). **Finding for M5:** search excerpts are cut at 900 chars (`SNIPPET_CHARS`), and the model rarely calls `get_section` on "[…]": `p-trench-egress` fails because the 25 ft limit is at char 1,136 of 1926.651(c). Try longer or query-centred excerpts, measured with the answer evals. Then M5: re-ranking aimed at faithfulness (remaining failures: added details, "recommended" vs "required").
- **Lessons:**
  - Groq free tier: the daily token limit is a rolling 24 h window per org (IfcDelta's demo probably shares it). Run answer evals **once in one go** after the budget has rested; a retry loop starves itself (each attempt spends the refill on half a question).
  - Voyage without a payment method: 3 requests/min, so searches can wait ~60 s. Adding a card (free tier still applies) lifts it; recommended before the public demo.
  - mcp 2.x renamed FastMCP to `MCPServer` (`mcp.server.mcpserver`); `Client` from `mcp` connects in-process, over stdio or HTTP.
- **Known gaps:** UFS 4-010-01 appendix tables are plain text; UFC figures not ingested; FEMA left out (fema.gov 403); OSHA documents have no document-level `url` (sidebar shows them unlinked; chunk links to eCFR work).
- **Open questions for Alex:** is `storm-work/specpilot` public yet? That triggers the CV/LinkedIn milestone sync (PLAYBOOK §8). Optional: add a Voyage payment method.
