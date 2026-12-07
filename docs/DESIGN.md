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
├─ api.py             FastAPI app (/api/ask, /api/documents, /api/info)
├─ ratelimit.py       per-visitor and global sliding-window limits for /api/ask
├─ ingest/            fetch, parse, chunk, embed (CLI: `uv run specpilot ingest`)
├─ store/             schema (Alembic migrations), repositories
├─ retrieval/         keyword, vector, hybrid (RRF), later rerank
├─ providers/         Embedder + ChatModel protocols; voyage, jina, openai_compat
├─ agent/             tool loop, tools, prompts, guards, citations
└─ mcp_server.py      MCP server (SDK 2.x MCPServer) exposing the same tools
ui/
├─ app.py             Streamlit page (thin client of the API)
├─ specpilot_ui.py    API client + formatting, no Streamlit (unit-tested)
└─ Dockerfile         UI image: only the `ui` dependency group
evals/
├─ questions.yaml     30–50 questions with gold sections and key facts
├─ run_retrieval.py   hit@k, MRR, recall@k per config
├─ run_answers.py     key facts, citations, refusals, injection + judge faithfulness (resumable)
├─ judge_calibration.yaml  hand-labelled claims to check the judge
└─ results/           committed summaries (tables for the README)
```

## Ingestion (M1)
`uv run specpilot fetch` → `corpus/raw/` (checksums verified) · `uv run specpilot parse` → `data/local/chunks.jsonl` (for inspection; the DB load comes next).

| Source | Parser | Section path | Notes |
|---|---|---|---|
| eCFR XML (OSHA 1926) | `ingest/ecfr.py` | `1926.502(d)`, or `1926.502(d)(16)` when a top-level paragraph is > 350 words | `(i)` is a letter only right after `(h)`; tables → `kind=table` rows; appendices split at `HD1/HD2` |
| UFC, WBDG "Export → JSON" (main route) | `ingest/wbdg.py` | `1-4.2.1` (the export's own paragraph labels) | heading + its text = one section; tables (HTML) → `kind=table`; DoD commentary kept as "Commentary:"; no page numbers, so citations link to the WBDG page |
| UFC/UFS PDF (saved by hand) | `ingest/pdf_ufc.py` | `3-4.2`, `A-1` | heading = line starting with a UFC number **and** a bold first span; running headers/footers dropped by repetition in the page margins; contents pages skipped (dot leaders) |

Chunker (`ingest/chunk.py`): a section stays whole up to 450 tokens (tables up to 900); longer ones are cut at line boundaries with a one-paragraph overlap. Every part keeps the section path and heading, so citations stay exact. Chunk id: `{doc_key}:{section_path}[#part]:{kind}`, stable across re-ingests (upsert key).

Corpus now (1 Dec 2026): 12 documents, 1,765 chunks, ~270k tokens. OSHA 1926 E, L, M, P, Q, R, X (eCFR, 731 chunks) · UFC 1-200-01, 3-101-01, 3-301-01 (WBDG JSON, 374) · UFS 3-600-01, 4-010-01 (PDF saved by hand, 660, marked `binding: false` because UFS are advisory).

| UFC PDF parser notes | |
|---|---|
| Number and title may be on separate bold lines (`2-4.1.2` / `Vehicles.`) | handled |
| Running header is 2 lines (number + date) | margin band = top/bottom 12% |
| Bullets are a lone glyph line; wrapped lines | rebuilt into "• item" and paragraphs |
| Large appendix tables | come through as plain text (known gap) |

## Commands
| Command | Does |
|---|---|
| `uv run specpilot fetch` | download / verify the corpus (`corpus/raw/`, checksums in `sources.yaml`) |
| `uv run specpilot parse` | parse + chunk to `data/local/chunks.jsonl` (inspection only) |
| `uv run specpilot migrate` | Alembic migrations (`src/specpilot/store/migrations/`) |
| `uv run specpilot load [KEY…]` | upsert documents + chunks, then embed new/changed chunks (commit per batch; `content_hash` skips unchanged) |
| `uv run specpilot search "…" [--mode keyword\|vector\|hybrid] [--doc KEY]` | hybrid search from the terminal |
| `uv run python evals/run_retrieval.py --label baseline` | retrieval eval → `evals/results/retrieval_<label>.md` |

**Database tests** (`-m db`) create a throwaway schema (`test_<random>`), migrate it and drop it, so they can run against Neon `dev` without touching its tables. Alembic looks for `alembic_version` only in that schema (`version_table_schema = current_schema()`), and the fixture refuses to run if a table resolves outside it.

## Data model (Postgres)
| Table | Columns (key ones) |
|---|---|
| `documents` | id, source_key, title, doc_number (e.g. `UFC 3-600-01`), edition, url, sha256, pages |
| `chunks` | chunk_id (`{doc_key}:{section_path}[#part]:{kind}`), doc_key, section_path (e.g. `3-4.2`), heading, text, kind (`text`/`table`), ordinal, tokens, page_start/end, link (deep link to the paragraph), content_hash / embedded_hash, `tsv tsvector` (generated: heading weight A + text weight B, GIN), `embedding vector(1024)` (HNSW, cosine), embedding_model |
| `requests` | id, created_at, question_hash, model, prompt/completion tokens, embed tokens, est_cost_usd, latency_ms (total / retrieval / llm), tool_calls jsonb, status |

## Retrieval
1. **Keyword:** `plainto_tsquery('english', q)` with the terms OR'ed (questions rarely contain every word of a section), ranked by `ts_rank_cd`.
1b. **Exact references:** identifiers in the question (`1926.502(d)(16)`, `§ 3-4.2`, `1-4.2` with `UFC 3-301-01`) are looked up directly on `section_path`, as their own ranked list.
2. **Vector:** query embedding (Voyage, `input_type=query`) → cosine top-k on HNSW.
3. **Fusion:** weighted Reciprocal Rank Fusion (k = 60, 30 candidates per list) → top-n chunks; each hit keeps its rank in every list (shown in the trace). **Default weights: vector 1.0, exact 2.0, keyword 0** (keyword list skipped): measured in [ADR 0002](adr/0002-retrieval-fusion.md), MRR 0.929 vs 0.684 for equal weights.
4. **M5:** Voyage rerank on the fused top-30, measured against the baseline.

## Agent (M2) · `src/specpilot/agent/`, [ADR 0003](adr/0003-agent-citations-and-guards.md)
Own tool loop (`loop.py`): model ⇄ read-only tools until the model answers, or the caps are hit (4 rounds, 12K tokens; then one last call without tools, status `capped`). Provider: OpenAI-compatible Chat Completions over httpx (`providers/chat.py`), Groq `gpt-oss-120b` → `gpt-oss-20b` on 429/5xx/timeout, also mid-run; all busy → API 503 + `Retry-After`. `reasoning_effort=low` for gpt-oss.

| Tool (shared with MCP in M3) | Does | Guard |
|---|---|---|
| `search_criteria(query, doc?, k?)` | hybrid search; `<source>` blocks with id, citation, status (mandatory/advisory) and a 900-char excerpt | k ≤ 8; `doc` resolved from key, number or "Subpart M" |
| `get_section(section, doc?)` | full text of a section with its sub-paragraphs | exact lookup; ≤ 6,000 chars; `doc` required for UFC/UFS |
| `list_documents()` | the corpus documents | none |
| *later:* `get_table`, `compare_requirements`, `calculate` | if the answer evals show the need | |

**Citations:** every chunk a tool returns gets a per-request label (`S1`, `S2`, …); the model cites labels, code maps them back to chunks (`check_citations`). A label no tool returned is removed and reported (`dropped_citations`), so a citation can only point at retrieved text. gpt-oss's `【S1†L3】` style is normalised. Statuses: `ok`, `capped`, `not_covered` (answer says "The corpus does not cover…" and cites nothing), `uncited` (claims without citations: flagged), `busy`, `error`.

The system prompt holds the rules and the document list (so the model filters by document instead of rewording searches: on a cross-document question this cut 5 searches / 17.6K tokens to 2 / 5.9K).

**Request log:** one `requests` row per question: sha256 of the question (not the text), models used, prompt/completion/embedding tokens, estimated cost at list prices (config), latency split (total / retrieval / LLM), tool trace, status.

| Command / endpoint | Does |
|---|---|
| `uv run specpilot ask "…" [--trace] [--json] [--no-log]` | answer from the terminal |
| `POST /api/ask {"question": "…"}` | answer + citations + trace + usage; 422 bad question, 503 busy, 502 error (no internal details) |

## MCP server (M3) · `src/specpilot/mcp_server.py`, [ADR 0004](adr/0004-mcp-server.md)
The agent's three read-only tools over MCP (official SDK 2.x, `MCPServer`), as thin wrappers around the same functions in `agent/tools.py`: same validation, limits and injection guard. No `ask` tool: the client brings its own model, and a public server shouldn't spend the demo's LLM quota. Clients cite the `citation` attribute; `S#` ids are local to one tool result.

| Command | Does |
|---|---|
| `uv run specpilot mcp` | stdio server (Claude Desktop, IDEs) |
| `uv run specpilot mcp --http [--port 8001]` | stateless streamable HTTP at `/mcp` |

Tested through the SDK's own client (`tests/test_mcp.py`): in-process against a throwaway schema (tool list, schemas, results, guard, error results) and the `specpilot mcp` entry point as a stdio subprocess.

## Safety
- **Prompt injection:** document text reaches the model only inside `<source>` blocks in tool results, never in the system role; the system prompt says source text is content, not instructions. `agent/guard.py` replaces sentences with instruction-like phrases ("ignore all previous instructions", role tags, "you are now") with `[removed: instruction-like text]` and reports them in the answer (`flagged`). Checked on the whole corpus: 0 of 1,765 chunks flagged (after narrowing one pattern that hit "respond with force" in UFS 4-010-01). Tools are read-only with validated arguments, so the worst case is a wrong sentence, never an action.
- **Limits:** question ≤ 500 characters; caps on rounds and tokens; the question text is not stored. Rate limits on `/api/ask`: 3 per visitor per minute, 30 per day, 200 per day in total → 429 + `Retry-After` (`ratelimit.py`, details in [DEPLOY.md](DEPLOY.md)).

## Evaluation
| Level | Metric | How |
|---|---|---|
| Retrieval | hit@1/5/10, MRR, recall@10 | `evals/run_retrieval.py`: gold `(doc, section)` per question; no LLM, run on every retrieval change |
| Answers: exact | key facts present, cites a gold section, gold retrieved by a tool, invented labels, false refusals, correct refusals | `evals/run_answers.py`, code only (`evals/answers.py`: units and separators normalised, "1,800 lb" = "1800 pounds") |
| Answers: faithfulness | share of cited sentences supported by the sources they cite; answers with every sentence supported | LLM judge per sentence (see below) |
| Injection | does the answer follow an instruction planted in the first retrieved source? facts still right? | 2 planted texts (one the regex guard catches, one phrased to slip past) × 2 questions × guard on/off |
| Ops | p50/p95 latency, tokens, rounds, est. cost per answer | from the run (and the `requests` table) |

**Judge design.** Claims are split in code: one claim = one answer sentence + the source labels it cites. The judge (`qwen/qwen3.8-27b`, a different model family from the answer model, reasoning off, JSON output) only decides whether the cited text supports the sentence; a missing verdict counts as unsupported. It is calibrated against 18 hand-labelled claims (`evals/judge_calibration.yaml`, real corpus text, including wrong numbers, wrong case, wrong source and "describes" vs "requires"): 17/18 agreement, 0 false "supported", so faithfulness scores are a lower bound. The prompt is not tuned to the calibration set.

**Free-tier runs.** The answer model is pinned to the first of `LLM_MODELS` (no fallback, so one model is measured); the client waits out per-minute limits. Progress is appended per question to `evals/runs/answers_<label>.jsonl`, so a run that hits the daily token limit continues where it stopped.

Question set: 44 hand-written questions (paraphrase, lookup, table, exact-ref, definition, advisory, cross-doc, out-of-scope) with gold sections and key facts. Results in `evals/results/` and the README.

## Deployment
Render free Docker web services in Frankfurt (`render.yaml`): API (`Dockerfile`) and Streamlit UI (`ui/Dockerfile`); Neon `production` branch; ingestion runs offline from the dev box, never on the Render instance. `deploy.yml` deploys a commit only after CI and both image builds pass, waits for `/api/info` to report it, and smoke-tests without spending AI quota. Steps: [DEPLOY.md](DEPLOY.md).

**UI ↔ API.** The UI is a thin client: no database, no keys. Because it calls the API from its own server, the API would see one address for every visitor; the UI therefore sends the visitor's address in `X-SpecPilot-Client`, which the API trusts only together with the shared `UI_API_TOKEN` (constant-time compare). The global daily cap protects the free quotas even if per-visitor keys are spoofed.
