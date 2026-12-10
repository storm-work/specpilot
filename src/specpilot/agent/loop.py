"""The agent: our own tool loop (hard caps, a trace, provider fallback mid-run).

question → [model ⇄ read-only tools]* → answer with [S#] citations → citations checked
against the evidence this request retrieved → request logged (tokens, cost, latency, trace).
"""

import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

import psycopg

from specpilot.agent import prompts
from specpilot.agent.guard import check_question
from specpilot.agent.tools import SCHEMAS, Evidence, ToolContext, run_tool
from specpilot.providers.chat import ChatModel, ChatReply, ProvidersBusyError, ToolCall
from specpilot.providers.embeddings import Embedder

Status = Literal["ok", "not_covered", "uncited", "capped", "busy", "error"]
COMPLETION_TOKENS = 1500  # per model call (includes gpt-oss reasoning tokens)
_CITE_GROUP = re.compile(r"\[\s*(S\d+(?:\s*[,;]\s*S\d+)*)\s*\]")
_LABEL = re.compile(r"S\d+")
_FULLWIDTH = re.compile(r"【([^】]*)】")
_ZERO_WIDTH = re.compile(r"[​‌‍⁠﻿]")
_BOLD_CITE = re.compile(r"\[\s*\*\*\s*(S\d+(?:\s*[,;]\s*S\d+)*)\s*\*\*\s*\]")


@dataclass(slots=True)
class Citation:
    label: str
    citation: str
    doc_number: str
    section_path: str
    heading: str
    link: str | None
    binding: bool
    chunk_id: str


@dataclass(slots=True)
class TraceStep:
    tool: str
    arguments: str
    ok: bool
    ms: float
    sources: list[str]  # labels this call returned


@dataclass
class Usage:
    rounds: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    embed_tokens: int = 0
    llm_ms: float = 0.0
    retrieval_ms: float = 0.0
    latency_ms: float = 0.0
    models: list[str] = field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class Answer:
    question: str
    text: str
    status: Status
    citations: list[Citation]
    trace: list[TraceStep]
    usage: Usage
    dropped_citations: list[str] = field(default_factory=list)  # labels the model invented
    flagged: list[dict[str, Any]] = field(default_factory=list)  # guard redactions
    retrieved: list[Citation] = field(default_factory=list)  # everything the tools returned
    error: str | None = None
    retry_after: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def check_citations(text: str, evidence: Evidence) -> tuple[str, list[str], list[str]]:
    """→ (text without unknown labels, cited labels in order, dropped labels).

    A label is valid only if a tool returned it in this request."""
    cited: list[str] = []
    dropped: list[str] = []
    # gpt-oss habits: 【S1】 or 【S1†L3-L5】 → [S1]; [**S1**] and zero-width spaces → [S1]
    text = _FULLWIDTH.sub(lambda m: "[" + re.sub(r"†[^,;]*", "", m.group(1)) + "]", text)
    text = _ZERO_WIDTH.sub("", text)
    text = _BOLD_CITE.sub(r"[\1]", text)

    def repl(m: re.Match[str]) -> str:
        keep = []
        for lab in _LABEL.findall(m.group(1)):
            if lab in evidence.by_label:
                keep.append(lab)
                if lab not in cited:
                    cited.append(lab)
            elif lab not in dropped:
                dropped.append(lab)
        return f"[{', '.join(keep)}]" if keep else ""

    cleaned = _CITE_GROUP.sub(repl, text)
    cleaned = re.sub(r"[ \t]+([.,;:])", r"\1", cleaned)  # "rail high ." after a dropped label
    return cleaned.strip(), cited, dropped


def _citation(label: str, evidence: Evidence) -> Citation:
    h = evidence.by_label[label]
    return Citation(
        label, h.citation, h.doc_number, h.section_path, h.heading, h.link, h.binding, h.chunk_id
    )


def run_agent(
    question: str,
    *,
    chat: ChatModel,
    conn: psycopg.Connection,
    embedder: Embedder,
    max_rounds: int = 4,
    max_tokens: int = 12_000,
    max_question_chars: int = 500,
    guard: bool = True,
    plant: str | None = None,
    seed_search: bool = True,
) -> Answer:
    """`seed_search`: search the question as asked before the model's first turn (the model's
    own rewritten queries retrieved the gold section less often; see ADR 0003).
    `guard` / `plant` exist for the injection evals (see ToolContext)."""
    t0 = time.perf_counter()
    q = check_question(question, max_question_chars)
    ctx = ToolContext(conn, embedder, guard=guard, plant=plant)
    usage = Usage()
    trace: list[TraceStep] = []
    embed_before = _embed_tokens(embedder)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": prompts.system_prompt(ctx.documents())},
        {"role": "user", "content": prompts.user_message(q)},
    ]
    final_text: str | None = None
    capped = False
    error: str | None = None
    retry_after: float | None = None
    try:
        if seed_search:
            seed = ToolCall("seed_0", "search_criteria", json.dumps({"query": q, "k": 5}))
            messages.append(ChatReply("", [seed], "", 0, 0, None).as_message())
            _execute(ctx, seed, trace, messages)
        while final_text is None:
            out_of_budget = usage.rounds >= max_rounds or usage.total_tokens >= max_tokens
            if out_of_budget:
                capped = True
                messages.append({"role": "user", "content": prompts.FINAL_NUDGE})
            t = time.perf_counter()
            reply = chat.complete(
                messages, None if out_of_budget else SCHEMAS, max_tokens=COMPLETION_TOKENS
            )
            usage.llm_ms += (time.perf_counter() - t) * 1000
            usage.rounds += 1
            usage.prompt_tokens += reply.prompt_tokens
            usage.completion_tokens += reply.completion_tokens
            if reply.model not in usage.models:
                usage.models.append(reply.model)
            if not reply.tool_calls or out_of_budget:
                final_text = reply.content
                break
            messages.append(reply.as_message())
            for call in reply.tool_calls:
                _execute(ctx, call, trace, messages)
    except ProvidersBusyError as e:
        error, retry_after = str(e), e.retry_after
    except Exception as e:  # provider 4xx, DB or embedding failure: report, don't crash the API
        error = f"{type(e).__name__}: {e}"

    usage.retrieval_ms = round(ctx.retrieval_ms, 1)
    usage.embed_tokens = _embed_tokens(embedder) - embed_before
    usage.llm_ms = round(usage.llm_ms, 1)
    retrieved = [_citation(lab, ctx.evidence) for lab in ctx.evidence.by_label]

    if final_text is None:
        status: Status = "busy" if retry_after is not None or "busy" in (error or "") else "error"
        usage.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        return Answer(
            q, "", status, [], trace, usage, flagged=ctx.evidence.flagged,
            retrieved=retrieved, error=error, retry_after=retry_after,
        )  # fmt: skip

    text, cited, dropped = check_citations(final_text, ctx.evidence)
    if prompts.NOT_COVERED.lower() in text.lower() and not cited:
        status = "not_covered"
    elif not cited:
        status = "uncited"
    elif capped:
        status = "capped"
    else:
        status = "ok"
    usage.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
    return Answer(
        q,
        text,
        status,
        [_citation(lab, ctx.evidence) for lab in cited],
        trace,
        usage,
        dropped_citations=dropped,
        flagged=ctx.evidence.flagged,
        retrieved=retrieved,
    )


def _execute(
    ctx: ToolContext, call: ToolCall, trace: list[TraceStep], messages: list[dict[str, Any]]
) -> None:
    before = set(ctx.evidence.by_label)
    t = time.perf_counter()
    result, ok = run_tool(ctx, call.name, call.arguments)
    new = [lab for lab in ctx.evidence.by_label if lab not in before]
    ms = round((time.perf_counter() - t) * 1000, 1)
    trace.append(TraceStep(call.name, call.arguments[:300], ok, ms, new))
    messages.append({"role": "tool", "tool_call_id": call.id, "content": result})


def _embed_tokens(embedder: Embedder) -> int:
    usage = getattr(embedder, "usage", None)
    return int(getattr(usage, "tokens", 0) or 0)


def estimate_cost(usage: Usage, price_in: float, price_out: float, embed_price: float) -> float:
    """USD at list prices (per 1M tokens)."""
    return (
        usage.prompt_tokens * price_in
        + usage.completion_tokens * price_out
        + usage.embed_tokens * embed_price
    ) / 1_000_000


def log_request(conn: psycopg.Connection, answer: Answer, est_cost_usd: float) -> None:
    """One row per question. The question itself is not stored, only its hash."""
    u = answer.usage
    trace = [asdict(s) for s in answer.trace]
    conn.execute(
        """
        INSERT INTO requests (question_hash, model, prompt_tokens, completion_tokens,
            embed_tokens, est_cost_usd, latency_ms, retrieval_ms, llm_ms, tool_calls, status)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
        """,
        (
            hashlib.sha256(answer.question.encode("utf-8")).hexdigest(),
            ",".join(u.models) or None,
            u.prompt_tokens,
            u.completion_tokens,
            u.embed_tokens,
            round(est_cost_usd, 6),
            int(u.latency_ms),
            int(u.retrieval_ms),
            int(u.llm_ms),
            json.dumps(trace),
            answer.status,
        ),
    )


def ask(question: str, *, conn: psycopg.Connection, chat=None, embedder=None, log: bool = True):
    """Production wiring: settings → providers → run → log."""
    from specpilot.config import get_settings
    from specpilot.providers.chat import make_chat
    from specpilot.providers.embeddings import shared_embedder

    s = get_settings()
    answer = run_agent(
        question,
        chat=chat or make_chat(),
        conn=conn,
        embedder=embedder or shared_embedder(),
        max_rounds=s.agent_max_rounds,
        max_tokens=s.agent_max_tokens,
        max_question_chars=s.max_question_chars,
        seed_search=s.agent_seed_search,
    )
    if log:
        cost = estimate_cost(answer.usage, s.llm_price_in, s.llm_price_out, s.embed_price)
        log_request(conn, answer, cost)
    return answer
