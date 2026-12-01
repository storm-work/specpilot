# ADR 0001: Public building-criteria corpus, Voyage embeddings, Groq chat

**Status:** accepted · 1 Dec 2026

## Context
SpecPilot needs (1) a document corpus that can be published, (2) an embedding model and (3) a chat model. The constraints: $0 running cost on the demo, nothing copyrighted in the repo, a small enough store for Neon's free tier, and a 512 MB Render instance.

## Decision

### Corpus: US government building criteria (public domain)
| Source | Examples | Licence |
|---|---|---|
| **Unified Facilities Criteria** (DoD, published on wbdg.org) | UFC 1-200-01 General Building Requirements, UFC 3-600-01 Fire Protection Engineering, UFC 3-101-01 Architecture, UFC 3-301-01 Structural Engineering | US government work; "Approved for public release; distribution unlimited" (check each document) |
| **OSHA 29 CFR Part 1926** (construction safety, from eCFR) | Subparts L (scaffolds), M (fall protection), P (excavations) | US federal regulation, public domain |
| **FEMA building-science guides** | e.g. safe-room and flood-resistant design guides | US government work (check for third-party figures) |

About 15–25 documents. Each goes into `corpus/sources.yaml` with URL, title, edition date, licence note and SHA-256. PDFs are downloaded by script, not committed. Third-party copyrighted standards (ICC, ASTM, ISO, Eurocodes) are referenced by UFCs but never ingested.

Why this corpus: it's realistic (engineers really do search these), full of exact identifiers and tables (a real test for hybrid search and table extraction), cross-referenced between documents (good for a multi-step agent), and it links Alex's AEC background to AI engineering.

### Embeddings: Voyage AI `voyage-4-lite`, hosted free tier
- Voyage's pricing page gives every account its first **200M tokens free** on the voyage-4 models (incl. `voyage-4-lite`) and some rerankers. Embedding the whole corpus is a few million tokens, so many re-indexing experiments fit.
- 1024 dimensions (the model supports smaller sizes if Neon storage gets tight).
- Behind an `Embedder` protocol. **Jina** (free key) is the documented fallback. Changing provider means re-embedding, and the `chunks` table records the model name and dimension of each vector.
- Chosen over a local model (fastembed) to keep the Render instance's RAM free, and over OpenAI to stay at $0.

### Chat: Groq, OpenAI-compatible Chat Completions
Same as IfcDelta ADR 0004: `openai/gpt-oss-120b`, then `gpt-oss-20b` on 429/5xx, base URL configurable (OpenAI or Gemini are a config change). Our own tool loop.

## Consequences
- ✅ $0 to run; corpus fully publishable; provider swaps are config changes.
- ✅ Re-ranking (Voyage rerank, free tokens) is available for the M5 "what improved retrieval" story without a new vendor.
- ❌ Two external AI vendors at query time (embedding the query, then chat): two failure points, two rate limits. Mitigation: timeouts, retries, and clear "busy" errors, like IfcDelta.
- ❌ Free tiers can change. The eval harness makes a provider switch measurable rather than a guess.
- ❌ Voyage accounts without a payment method may have low rate limits; ingestion batches and backs off, and runs offline (not on Render).
- ❌ Using one model family as both answerer and judge biases LLM-as-judge scores. The README says so; where possible, the judge uses a different model from the answerer.
