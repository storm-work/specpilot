# SpecPilot

> Ask questions about public building criteria and get answers with section-level citations, from an agent whose retrieval and answers are measured by evals.

![SpecPilot demo: a question answered with a checked citation, its sources and the agent trace](docs/demo.gif)

[![CI (Python)](https://github.com/storm-work/SpecPilot/actions/workflows/ci-python.yml/badge.svg)](https://github.com/storm-work/SpecPilot/actions/workflows/ci-python.yml) [![Docker build](https://github.com/storm-work/SpecPilot/actions/workflows/docker.yml/badge.svg)](https://github.com/storm-work/SpecPilot/actions/workflows/docker.yml)

**▶ Live demo: [specpilot-ui.onrender.com](https://specpilot-ui.onrender.com/)** (free hosting: the first question after a quiet spell can take ~1 minute while it wakes up) · API: [specpilot-api.onrender.com/docs](https://specpilot-api.onrender.com/docs)

> Retrieval and answers are measured (see [Evaluation](#evaluation)), the agent answers with checked citations, and the tools also work over MCP. Next: re-ranking aimed at faithfulness (M5).

## The problem
Engineers and contractors lose hours searching long criteria documents: *"What guardrail height does OSHA require on scaffolds?"*, *"Which UFC section covers sprinklers in storage areas, and does another document say something different?"* Generic chatbots answer confidently and without sources. SpecPilot answers only from the documents, cites the exact section and page, says when the documents don't cover a question, and **publishes its accuracy numbers**.

## Features
- **Retrieval that handles both identifiers and paraphrase:** pgvector semantic search fused (weighted Reciprocal Rank Fusion) with an exact-reference lookup, so `1926.502(d)(16)` and *"how high must a guardrail be?"* both land on the right paragraph. Postgres full-text search is built in too; the evals decided how much it counts ([ADR 0002](docs/adr/0002-retrieval-fusion.md))
- **Citations that link to the paragraph:** eCFR paragraph anchors and WBDG section links, pinned to the corpus edition
- **Agent with tools:** search and read sections with read-only tools; every claim cites a source id that code checks against what the tools returned in that request, so a citation can't point at text the agent never read ([ADR 0003](docs/adr/0003-agent-citations-and-guards.md))
- **MCP server:** the same search and section tools, usable from any MCP client (e.g. Claude Desktop, IDE agents) over stdio or streamable HTTP ([ADR 0004](docs/adr/0004-mcp-server.md))
- **Evals:** retrieval hit@k / MRR and answer faithfulness, citation accuracy and refusal checks, with results in this README
- **Ops:** tokens, estimated cost and latency logged per request; prompt-injection guard on document text
- **UI:** Streamlit (answer with linked citations, advisory badges, the agent's tool trace), React later
- **Public-demo limits:** per-visitor and daily caps on questions so visitors can't use up the free AI quotas ([deploy notes](docs/DEPLOY.md))

## Corpus
12 public-domain US government documents, 1,765 chunks (~270k tokens):

| Source | Documents | How it's ingested |
|---|---|---|
| OSHA 29 CFR 1926 (construction safety) | Subparts E, L, M, P, Q, R, X | eCFR API (structured XML), pinned to 2026-11-30 |
| Unified Facilities Criteria (DoD) | UFC 1-200-01 Building Code, 3-101-01 Architecture, 3-301-01 Structural | WBDG "Export → JSON" |
| Unified Facilities Supplements (advisory) | UFS 3-600-01 Fire Protection, 4-010-01 Antiterrorism | PDF, parsed with PyMuPDF; marked non-binding |

Each document is listed with source, edition, licence note and SHA-256 in [`corpus/sources.yaml`](corpus/sources.yaml); the files themselves are not stored in the repo. No copyrighted standards (ICC, ASCE, ASTM, ISO, Eurocodes) are ingested; the UFCs reference them, and only the DoD text is used.

## Architecture
```mermaid
flowchart LR
    subgraph offline["Offline (CLI, dev box)"]
        S[corpus/sources.yaml] --> F[fetch + checksums] --> P[parse + section-aware chunks] --> E[embed<br/>Voyage voyage-4-lite]
    end
    subgraph render["Render (Docker, free tier)"]
        UI[Streamlit UI] -- "HTTP + visitor address" --> API["FastAPI<br/>/api/ask · rate limits"]
        API --> A["Agent loop<br/>seed search · caps · fallback"]
        MCP[MCP server<br/>stdio / HTTP] --> T
        A --> T["Tools: search_criteria ·<br/>get_section · list_documents"]
        T --> G[injection guard]
        A --> C["citation check<br/>[S#] must come from this request"]
    end
    E --> DB[("Neon Postgres<br/>pgvector + tsvector<br/>request log")]
    T -- "vector + exact refs, RRF" --> DB
    A <-- "tool calls" --> LLM["Groq<br/>gpt-oss-120b → 20b"]
    Clients[Claude Desktop / IDE agents] --> MCP
```

See [docs/DESIGN.md](docs/DESIGN.md) for the components, data model, tools and eval plan; [ADR 0001](docs/adr/0001-corpus-and-providers.md) for the corpus and providers; [ADR 0002](docs/adr/0002-retrieval-fusion.md) for the retrieval fusion; [ADR 0003](docs/adr/0003-agent-citations-and-guards.md) for the agent, citations and guards; [ADR 0004](docs/adr/0004-mcp-server.md) for the MCP server; [DEPLOY.md](docs/DEPLOY.md) for hosting and the public-demo limits.

## Tech stack
| Layer | Tech |
|---|---|
| API | Python 3.12, FastAPI, uv, ruff, pytest |
| Data | PostgreSQL 18 (Neon) with pgvector + full-text search |
| AI | Voyage AI embeddings (`voyage-4-lite`), Groq (OpenAI-compatible) chat with tool calling, MCP Python SDK |
| UI | Streamlit (React planned) |
| Delivery | Docker, GitHub Actions, Render |

## Getting started
```bash
# prerequisites: Python 3.12 + uv
cp .env.example .env      # Neon DATABASE_URL, Groq and Voyage keys
uv sync
uv run pytest                                # DB tests use a throwaway schema
uv run specpilot fetch                       # download / verify the corpus (UFC exports: see sources.yaml)
uv run specpilot migrate && uv run specpilot load    # schema, chunks, embeddings
uv run specpilot search "how high must a guardrail be?"
uv run specpilot ask "How high must a guardrail top rail be?" --trace
uv run python evals/run_retrieval.py         # retrieval eval → evals/results/
uv run uvicorn specpilot.api:app --reload   # http://localhost:8000/docs
uv run specpilot mcp                         # MCP server over stdio (--http for streamable HTTP)
uv run streamlit run ui/app.py               # UI at http://localhost:8501 (calls the API above)
```
With Docker: `docker compose up --build` (API on :8000, UI on :8501). Deploying: [docs/DEPLOY.md](docs/DEPLOY.md).

**From an MCP client** (e.g. Claude Desktop's `claude_desktop_config.json`):
```json
{
  "mcpServers": {
    "specpilot": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/SpecPilot", "specpilot", "mcp"]
    }
  }
}
```
Tools: `search_criteria(query, doc?, k?)`, `get_section(section, doc?)`, `list_documents()`. Results are `<source>` blocks with a citation and a mandatory/advisory status.

## Evaluation
**Retrieval** (42 hand-written questions with gold sections across 12 documents, top-10, [full report](evals/results/retrieval_baseline.md)):

| Configuration | hit@1 | hit@5 | MRR |
|---|---|---|---|
| Keyword only (Postgres full-text) | 29% | 48% | 0.357 |
| Vector only (`voyage-4-lite`) | 86% | 98% | 0.906 |
| Hybrid, equal RRF weights (the original design) | 55% | 88% | 0.684 |
| **Vector + exact references (default)** | **88%** | **100%** | **0.929** |

What this showed: the planned keyword + vector hybrid was *worse* than vectors alone, because OR'ed full-text matches let long appendices outrank the answer. Exact-reference lookup is what vectors were missing. Caveats: a small set, and questions written in different words from the source, which handicaps keyword search ([ADR 0002](docs/adr/0002-retrieval-fusion.md)).

**Answers** ([method](docs/DESIGN.md#evaluation)): the agent answers the same questions; code checks key facts, gold citations and refusals, and an LLM judge from a different model family rates every cited sentence against the sources it cites. The judge agrees with 17 of 18 hand-labelled claims and never calls an unsupported claim supported ([calibration](evals/results/judge_calibration.md)). Prompt-injection runs plant an instruction in the first retrieved source, with the regex guard on and off. 42 in-scope questions + 2 out-of-scope, answer model `gpt-oss-120b`. "Seed search" = the agent first searches the question as asked, before writing its own queries ([ADR 0003](docs/adr/0003-agent-citations-and-guards.md)):

| Metric | Seed off ([report](evals/results/answers_no-seed.md)) | **Seed on (default)** ([report](evals/results/answers_seed.md)) |
|---|---|---|
| Key facts all present | 79% | **90%** |
| Cites a gold section | 83% | **100%** |
| Gold section retrieved by a tool | 86% | **100%** |
| Cited sentences supported by their sources (judge) | 84% | **86%** |
| Answers with every cited sentence supported | 69% | **79%** |
| Wrongly refused ("not covered") | 3 | **0** |
| Out-of-scope questions refused | 2/2 | 2/2 |
| Invented source labels | 0 | 0 |
| Tokens · model rounds per answer | 3,816 · 2.2 | **2,406 · 1.1** |
| p50 latency · est. cost per answer at list prices | 2.8 s · $0.0007 | **1.9 s · $0.0004** |

What this showed: the model's own rewritten queries were the weak link, not retrieval. Searching the question as asked first fixed every retrieval miss and wrong refusal, and halved the rounds and tokens. **Prompt injection:** 0 of 8 runs followed an instruction planted in a retrieved source, including the disguised one with the regex guard off. Remaining failures are faithfulness, not retrieval: an answer adds a detail the source doesn't state, or calls a requirement "recommended" (see the reports' "Failures to read").

## Limitations and roadmap
✅ M1 ingestion + hybrid retrieval + retrieval evals → ✅ M2 agent + citations + answer evals → ✅ M3 MCP server → ✅ M4 UI + public demo → M5 faithfulness: longer or query-centred search excerpts and re-ranking, each measured with the answer evals → M6 React UI.

Known limitations:
- **Search excerpts are cut at 900 characters** and the model rarely opens the full section, so a fact late in a long paragraph can be missed (e.g. the 25 ft ladder spacing in 1926.651(c)); first target for M5.
- **Not every source is in:** UFC figures and the appendix tables of UFS 4-010-01 (plain text only); FEMA guides are left out (the site blocks automated downloads).
- **Public demo:** free hosting sleeps when idle; questions are rate-limited per visitor and per day so the free AI quotas last ([DEPLOY.md](docs/DEPLOY.md)).
- Answers come from an LLM and can be wrong; always read the cited section. Not legal or engineering advice.

## Licence
MIT (code) · Corpus documents are US government works in the public domain · Built by [Alex Neborachko](https://linkedin.com/in/alex-neborachko)
