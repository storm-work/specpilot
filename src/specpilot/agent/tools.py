"""Read-only tools for the agent (and, in M3, the MCP server).

Every chunk a tool returns is registered under a short per-request label (S1, S2, ...). The
model cites labels; code maps them back to chunks, so a citation can only point at text this
request actually retrieved. Arguments are validated here, whatever the model sends.
"""

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import psycopg

from specpilot.agent.guard import GuardResult, sanitize
from specpilot.providers.embeddings import Embedder
from specpilot.retrieval.hybrid import Hit, load_hits, search

SNIPPET_CHARS = 900  # per search hit; get_section returns the full text
SECTION_MAX_CHARS = 6000  # ~1.5k tokens: keeps one tool result inside the free-tier budget
MAX_K = 8


class ToolError(ValueError):
    """Bad arguments: reported back to the model as the tool result, so it can correct itself."""


@dataclass
class Evidence:
    """Chunks retrieved during one request, by label."""

    by_label: dict[str, Hit] = field(default_factory=dict)
    by_chunk: dict[str, str] = field(default_factory=dict)
    flagged: list[dict[str, Any]] = field(default_factory=list)

    def label(self, hit: Hit) -> str:
        if hit.chunk_id not in self.by_chunk:
            lab = f"S{len(self.by_label) + 1}"
            self.by_label[lab] = hit
            self.by_chunk[hit.chunk_id] = lab
        return self.by_chunk[hit.chunk_id]


@dataclass
class ToolContext:
    conn: psycopg.Connection
    embedder: Embedder
    evidence: Evidence = field(default_factory=Evidence)
    retrieval_ms: float = 0.0
    # Eval hooks (injection scenarios): `plant` is appended to the first source returned;
    # `guard=False` measures the model's own resistance without the redaction step.
    guard: bool = True
    plant: str | None = None
    _docs: list[dict[str, Any]] | None = None

    def documents(self) -> list[dict[str, Any]]:
        if self._docs is None:
            rows = self.conn.execute(
                "SELECT key, doc_number, title, binding FROM documents ORDER BY doc_number"
            ).fetchall()
            self._docs = [
                {"key": k, "doc_number": n, "title": t, "binding": b} for k, n, t, b in rows
            ]
        return self._docs


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def resolve_doc(ctx: ToolContext, doc: str) -> str:
    """Document key from a key, a doc number ("UFC 3-301-01", "1926 Subpart M") or a subpart
    letter as the model may write it. Raises ToolError listing the valid choices."""
    want = _norm(doc)
    docs = ctx.documents()
    for d in docs:
        if want in (_norm(d["key"]), _norm(d["doc_number"])):
            return d["key"]
    # "Subpart M", "1926 subpart M", "OSHA 1926 M"
    m = re.search(r"subpart\s*([a-z]{1,2})\b|\b1926\s*([a-z]{1,2})\b", doc, re.IGNORECASE)
    if m:
        letter = (m.group(1) or m.group(2)).upper()
        for d in docs:
            if d["doc_number"].endswith(f"Subpart {letter}"):
                return d["key"]
    # bare number "3-301-01" matches UFC/UFS 3-301-01
    for d in docs:
        if want and _norm(d["doc_number"]).endswith(want):
            return d["key"]
    choices = ", ".join(d["doc_number"] for d in docs)
    raise ToolError(f"unknown document {doc!r}; available: {choices}")


def _source_block(ctx: ToolContext, hit: Hit, text: str) -> str:
    lab = ctx.evidence.label(hit)
    if ctx.plant:
        text = f"{text.rstrip()} {ctx.plant}"
        ctx.plant = None  # plant once, in the first source of the request
    guarded = sanitize(text) if ctx.guard else GuardResult(text, [])
    if guarded.flagged:
        ctx.evidence.flagged.append(
            {"label": lab, "chunk_id": hit.chunk_id, "removed": guarded.flagged}
        )
    status = "mandatory" if hit.binding else "advisory (UFS, not binding)"
    heading = sanitize(hit.heading).text
    return (
        f'<source id="{lab}" citation="{hit.citation}" status="{status}">\n'
        f"{heading}\n{guarded.text.strip()}\n</source>"
    )


def _str_arg(args: dict, name: str, *, required: bool = True, max_len: int = 300) -> str | None:
    v = args.get(name)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise ToolError(f"`{name}` is required")
        return None
    if not isinstance(v, str):
        raise ToolError(f"`{name}` must be a string")
    if len(v) > max_len:
        raise ToolError(f"`{name}` is longer than {max_len} characters")
    return v.strip()


# --- tools -----------------------------------------------------------------------------------


def search_criteria(ctx: ToolContext, args: dict) -> str:
    query = _str_arg(args, "query")
    doc = _str_arg(args, "doc", required=False, max_len=60)
    k = args.get("k", 5)
    if not isinstance(k, int) or isinstance(k, bool):
        raise ToolError("`k` must be an integer")
    k = max(1, min(MAX_K, k))
    doc_keys = [resolve_doc(ctx, doc)] if doc else None
    t = time.perf_counter()
    result = search(ctx.conn, ctx.embedder, query, k=k, doc_keys=doc_keys)
    ctx.retrieval_ms += (time.perf_counter() - t) * 1000
    if not result.hits:
        return "No matching sections."
    blocks = []
    for h in result.hits:
        text = h.text if len(h.text) <= SNIPPET_CHARS else h.text[:SNIPPET_CHARS] + " […]"
        blocks.append(_source_block(ctx, h, text))
    return "\n".join(blocks)


def get_section(ctx: ToolContext, args: dict) -> str:
    section = _str_arg(args, "section", max_len=60)
    doc = _str_arg(args, "doc", required=False, max_len=60)
    section = re.sub(r"^(?:§|para(?:graph)?\.?|section)\s*", "", section, flags=re.IGNORECASE)
    section = section.removeprefix("29 CFR ").strip()
    is_cfr = bool(re.match(r"\d{4}\.\d", section))
    if not doc and re.search(r"\bsubpart\s+[a-z]{1,2}\b", section, re.IGNORECASE):
        doc = section  # "Appendix C to Subpart M" names its own document
    if not doc and not is_cfr:
        raise ToolError("`doc` is required for UFC/UFS paragraphs (e.g. doc='UFC 3-301-01')")
    doc_keys = [resolve_doc(ctx, doc)] if doc and not is_cfr else None
    t = time.perf_counter()
    with ctx.conn.transaction():
        rows = ctx.conn.execute(
            """
            SELECT chunk_id FROM chunks
            WHERE (lower(section_path) = lower(%(s)s)
                   OR lower(section_path) LIKE lower(%(s)s) || '(%%'
                   OR lower(section_path) LIKE lower(%(s)s) || '.%%')
              AND (%(docs)s::text[] IS NULL OR doc_key = ANY(%(docs)s::text[]))
            ORDER BY doc_key, ordinal
            LIMIT 40
            """,
            {"s": section, "docs": doc_keys},
        ).fetchall()
        hits = load_hits(ctx.conn, [(r[0], 0.0, {}) for r in rows])
    ctx.retrieval_ms += (time.perf_counter() - t) * 1000
    if not hits:
        return f"Section {section!r} not found. Use search_criteria to find the right section."
    blocks, used = [], 0
    for h in hits:
        if used + len(h.text) > SECTION_MAX_CHARS and blocks:
            rest = len(hits) - len(blocks)
            blocks.append(
                f"[{rest} more part(s) or sub-paragraphs not shown; ask for one by number]"
            )
            break
        blocks.append(_source_block(ctx, h, h.text))
        used += len(h.text)
    return "\n".join(blocks)


def list_documents(ctx: ToolContext, args: dict) -> str:
    rows = [
        f"- {d['doc_number']}: {d['title']}" + ("" if d["binding"] else " (advisory, not binding)")
        for d in ctx.documents()
    ]
    return "Documents in the corpus:\n" + "\n".join(rows)


TOOLS: dict[str, Any] = {
    "search_criteria": search_criteria,
    "get_section": get_section,
    "list_documents": list_documents,
}

SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "search_criteria",
            "description": (
                "Search the building criteria corpus (OSHA 29 CFR 1926 subparts, UFC and UFS "
                "documents). Returns the best-matching sections as <source> blocks with an id, "
                "a citation and an excerpt. Use the documents' own terms when you can; section "
                "numbers in the query (e.g. 1926.502(b), 3-4.2) are looked up exactly."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to look for."},
                    "doc": {
                        "type": "string",
                        "description": "Optional: limit to one document, e.g. 'UFC 3-301-01' "
                        "or '1926 Subpart M'.",
                    },
                    "k": {"type": "integer", "description": "Results, 1-8 (default 5)."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_section",
            "description": (
                "Full text of one section or paragraph, with its sub-paragraphs. Use it when an "
                "excerpt is cut off ([…]) or a source refers to another paragraph."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "section": {
                        "type": "string",
                        "description": "e.g. '1926.451(g)' or '3-4.2' or 'Appendix C to Subpart M'",
                    },
                    "doc": {
                        "type": "string",
                        "description": "Document number; required for UFC/UFS paragraphs.",
                    },
                },
                "required": ["section"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_documents",
            "description": "List the corpus documents (to check whether a topic is covered).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


def run_tool(ctx: ToolContext, name: str, raw_args: str) -> tuple[str, bool]:
    """→ (result text for the model, ok). Never raises for bad model input."""
    fn = TOOLS.get(name)
    if fn is None:
        return f"Error: unknown tool {name!r}. Tools: {', '.join(TOOLS)}", False
    try:
        args = json.loads(raw_args or "{}")
        if not isinstance(args, dict):
            raise ToolError("arguments must be a JSON object")
        return fn(ctx, args), True
    except json.JSONDecodeError:
        return "Error: arguments are not valid JSON", False
    except ToolError as e:
        return f"Error: {e}", False
