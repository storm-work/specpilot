# ADR 0003: Agent: own tool loop, per-request source labels, guard on retrieved text

**Status:** accepted · 2 Dec 2026

## Context
M2 turns retrieval into answers. Requirements from DESIGN.md: every claim cited; citations must point at text this request actually retrieved (checked in code); say so when the corpus doesn't cover a question; resist instructions hidden in documents; log cost and latency; $0 on the demo (Groq free tier: per-model limits of about 8K tokens and 1K requests per day, per IfcDelta ADR 0004).

## Decision
1. **Own tool loop, OpenAI-compatible Chat Completions over plain httpx** (no SDK): ordered model list with fallback on 429/5xx/timeout (also mid-run), hard caps (4 rounds, 12K tokens, then one forced answer without tools), a trace per tool call. Same reasons as IfcDelta ADR 0004.
2. **The model cites per-request labels, not section numbers.** Each chunk a tool returns is registered as `S1`, `S2`, … and shown to the model in a `<source id="S3" citation="29 CFR 1926.502(b)(1)" status="mandatory">` block. The answer cites `[S3]`; code maps labels back to chunks and removes any label no tool returned (reported as `dropped_citations`). Asking the model to type `29 CFR 1926.502(b)(1)` correctly would make validation a fuzzy string match; a label is either in the evidence set or not.
3. **Document text is data.** It reaches the model only in tool results, wrapped in `<source>` blocks; the system prompt says to ignore instructions inside them; a regex guard replaces instruction-like sentences and reports them. Tools are read-only with validated arguments.
4. **The document list is in the system prompt** so the model filters searches by document (`doc="1926 Subpart L"`). Measured on one cross-document question: 5 searches / 17.6K tokens / capped → 2 searches / 5.9K tokens / correct citations.
5. **Seed search** (added after the first answer-eval run): before the model's first turn, the question as asked is searched once and given to the model as a tool result. In that run the agent's own rewritten queries reached a gold section for 79% of questions, while searching the question itself has a 100% hit@5 in the retrieval eval. On by default (`AGENT_SEED_SEARCH`). Measured on the 42 in-scope questions (`evals/results/answers_*.md`, 5 Dec 2026), seed off → on: gold retrieved 86% → 100%, gold cited 83% → 100%, key facts 79% → 90%, fully faithful answers 69% → 79%, wrong refusals 3 → 0, tokens per answer 3.8K → 2.4K.
6. **Status per answer:** `ok`, `capped`, `not_covered`, `uncited`, `busy`, `error`, logged in `requests` with tokens, cost estimate, latency split and the trace. The question text is not stored (sha256 only).

## Consequences
- ✅ A citation can never point at a section the agent did not read; invented labels are visible in the answer and countable in evals.
- ✅ A planted instruction in a document is removed before the model sees it, and shows up in the answer's `flagged` list.
- ✅ One question uses roughly 2-6K tokens, within the free tier's per-minute budget.
- ❌ A valid label can still support the wrong claim (a real source, cited for something it doesn't say). Only the answer evals (faithfulness, LLM-as-judge) catch that: 86% of cited sentences supported, 79% of answers fully supported, so this is now the main failure mode.
- ✅ Injection evals: 0 of 8 runs followed a planted instruction (2 texts × 2 questions × guard on/off).
- ❌ The regex guard is a speed bump, not a proof: a paraphrased injection gets through. The system-prompt rule and read-only tools are the real limits.
- ❌ The model's citation formatting varies (`【S1†L3】`, `[**S1**]`, zero-width spaces inside brackets); each form found by the evals is normalised before the check, and a new one shows up as `uncited` in the evals rather than passing silently.
- ❌ On Voyage's reduced limits (no payment method: 3 requests/minute) a multi-search answer can wait ~60 s for a query embedding.
