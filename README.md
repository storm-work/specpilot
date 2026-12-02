# SpecPilot

> Ask questions about public building criteria and get answers with section-level citations, from an agent whose retrieval and answers are measured by evals.

<!-- ![demo](docs/demo.gif)  (added in M4) -->

[![CI (Python)](https://github.com/storm-work/SpecPilot/actions/workflows/ci-python.yml/badge.svg)](https://github.com/storm-work/SpecPilot/actions/workflows/ci-python.yml) [![Docker build](https://github.com/storm-work/SpecPilot/actions/workflows/docker.yml/badge.svg)](https://github.com/storm-work/SpecPilot/actions/workflows/docker.yml)

> 🚧 **Work in progress.** Corpus fetch, parsing and section-aware chunking work (OSHA 29 CFR 1926 via the eCFR API); embeddings and hybrid retrieval are next.

## The problem
Engineers and contractors lose hours searching long criteria documents: *"What guardrail height does OSHA require on scaffolds?"*, *"Which UFC section covers sprinklers in storage areas, and does another document say something different?"* Generic chatbots answer confidently and without sources. SpecPilot answers only from the documents, cites the exact section and page, says when the documents don't cover a question, and **publishes its accuracy numbers**.

## Features (planned)
- **Hybrid retrieval:** Postgres full-text search + pgvector, fused with Reciprocal Rank Fusion, so exact identifiers like `1926.451` and paraphrased questions both work
- **Agent with tools:** search, read a section, extract a table, compare documents, calculate; every claim is cited and checked against what the tools returned
- **MCP server:** the same tools, usable from any MCP client (e.g. Claude Desktop, IDE agents)
- **Evals:** retrieval hit@k / MRR and answer faithfulness, citation accuracy and refusal checks, with results in this README
- **Ops:** tokens, estimated cost and latency logged per request; prompt-injection guard on document text
- **UI:** Streamlit first, React later

## Corpus
Public-domain US government documents only: Unified Facilities Criteria (wbdg.org), OSHA 29 CFR 1926 (construction) and FEMA building-science guides. Each is listed with URL, licence note and checksum in [`corpus/sources.yaml`](corpus/sources.yaml); PDFs are downloaded by script, not stored in the repo. No copyrighted standards (ICC, ASTM, ISO, Eurocodes) are included.

## Architecture
See [docs/DESIGN.md](docs/DESIGN.md) for the components, data model, tools and eval plan, and [ADR 0001](docs/adr/0001-corpus-and-providers.md) for the corpus and provider choices.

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
uv run pytest
uv run uvicorn specpilot.api:app --reload   # http://localhost:8000/docs
```
With Docker: `docker compose up --build`.

## Evaluation
*Results table added in M1 (retrieval baseline) and M2 (answers).*

## Limitations and roadmap
M1 ingestion + hybrid retrieval + retrieval evals → M2 agent + citations + answer evals → M3 MCP server → M4 UI + public demo → M5 re-ranking ("what improved retrieval from X% to Y%").

## Licence
MIT (code) · Corpus documents are US government works in the public domain · Built by [Alex Neborachko](https://linkedin.com/in/alex-neborachko)
