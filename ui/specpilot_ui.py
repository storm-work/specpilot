"""The UI's API client and formatting helpers: no Streamlit here, so they are unit-tested.

The UI is a thin client of the SpecPilot API (`SPECPILOT_API_URL`); it has no database or
AI keys of its own.
"""

import os
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

API_URL = os.environ.get("SPECPILOT_API_URL", "http://127.0.0.1:8000").rstrip("/")
# Shared with the API (UI_API_TOKEN there): lets the UI pass the visitor's address so the
# API rate-limits each visitor rather than the UI server as a whole.
UI_API_TOKEN = os.environ.get("UI_API_TOKEN", "")
# Same meaning as the API's CLIENT_IP_SOURCE: xff-last, xff-first or a header name.
CLIENT_IP_SOURCE = os.environ.get("CLIENT_IP_SOURCE", "cf-connecting-ip").lower()
# The agent can take several model rounds; Render free instances also wake up slowly.
TIMEOUT = httpx.Timeout(120.0, connect=60.0)

WAKING = "The API is waking up (the free hosting sleeps when idle). Please try again in a minute."

_GROUP = re.compile(r"\[(S\d+(?:\s*,\s*S\d+)*)\]")


@dataclass
class Reply:
    kind: str  # "answer" | "limited" | "busy" | "invalid" | "error"
    answer: dict[str, Any] | None = None
    detail: str = ""
    retry_after: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def ask(question: str, visitor: str | None = None, client: httpx.Client | None = None) -> Reply:
    headers = {}
    if UI_API_TOKEN and visitor:
        headers = {"X-SpecPilot-Token": UI_API_TOKEN, "X-SpecPilot-Client": visitor}
    http = client or httpx.Client(timeout=TIMEOUT)
    try:
        r = http.post(f"{API_URL}/api/ask", json={"question": question}, headers=headers)
    except httpx.ConnectTimeout:
        return Reply("error", detail=WAKING)
    except httpx.TimeoutException:
        return Reply(
            "error",
            detail="The answer took too long (the free AI tiers slow down when busy). "
            "Please try again in a minute.",
        )
    except httpx.HTTPError:
        return Reply("error", detail="The SpecPilot API can't be reached right now.")
    finally:
        if client is None:
            http.close()
    retry = r.headers.get("retry-after")
    retry_after = int(retry) if retry and retry.isdigit() else None
    body = _json(r)
    detail = str(body.get("detail", "")) if isinstance(body, dict) else ""
    if r.status_code == 200:
        return Reply("answer", answer=body)
    if r.status_code == 429:
        return Reply("limited", detail=detail, retry_after=retry_after)
    if r.status_code == 503:
        return Reply("busy", detail=detail, retry_after=retry_after)
    if r.status_code == 422:
        return Reply("invalid", detail=_validation_message(body))
    return Reply("error", detail=detail or f"The API answered {r.status_code}.")


def documents(client: httpx.Client | None = None) -> list[dict[str, Any]]:
    http = client or httpx.Client(timeout=TIMEOUT)
    try:
        r = http.get(f"{API_URL}/api/documents")
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError):
        return []
    finally:
        if client is None:
            http.close()


def _json(r: httpx.Response) -> Any:
    try:
        return r.json()
    except ValueError:
        return {}


def _validation_message(body: Any) -> str:
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list) and detail and isinstance(detail[0], dict):
        return str(detail[0].get("msg", "Invalid question."))
    return "Invalid question."


def answer_markdown(answer: dict[str, Any]) -> str:
    """Answer text with each [S#] label linked to its section (when the source has a link).
    `$` is escaped: Streamlit would render text between two dollar signs as LaTeX."""
    links = {c["label"]: c.get("link") for c in answer.get("citations", [])}

    def repl(m: re.Match[str]) -> str:
        labels = [s.strip() for s in m.group(1).split(",")]
        parts = [f"[{lab}]({links[lab]})" if links.get(lab) else lab for lab in labels]
        return "[" + ", ".join(parts) + "]"

    text = answer.get("text", "").replace("$", r"\$")
    return _GROUP.sub(repl, text)


STATUS_NOTES = {
    "not_covered": ("info", "The documents in the corpus don't cover this question."),
    "uncited": (
        "info",
        "This reply doesn't cite the documents, so nothing in it is checked against them.",
    ),
    "capped": (
        "warning",
        "The agent hit its search or token limit; the answer may be incomplete.",
    ),
}


def source_rows(answer: dict[str, Any]) -> tuple[list[dict], list[dict]]:
    """→ (cited sources, other retrieved sources), each in the order the agent saw them."""
    cited = answer.get("citations", [])
    cited_ids = {c["chunk_id"] for c in cited}
    seen: set[str] = set()
    other = []
    for c in answer.get("retrieved", []):
        if c["chunk_id"] not in cited_ids and c["chunk_id"] not in seen:
            seen.add(c["chunk_id"])
            other.append(c)
    return cited, other


def source_line(c: dict[str, Any]) -> str:
    title = c["citation"] + (f" · {c['heading']}" if c.get("heading") else "")
    title = title.replace("$", r"\$")
    head = f"[{title}]({c['link']})" if c.get("link") else title
    badge = "" if c.get("binding", True) else " :orange-badge[advisory, not binding]"
    label = f"**{c['label']}** " if c.get("label") else ""
    return f"{label}{head}{badge}"


def usage_line(answer: dict[str, Any]) -> str:
    u = answer.get("usage", {})
    tokens = u.get("prompt_tokens", 0) + u.get("completion_tokens", 0)
    models = ", ".join(dict.fromkeys(m.split("/")[-1] for m in u.get("models", [])))
    secs = u.get("latency_ms", 0) / 1000
    return f"{secs:.1f} s · {tokens:,} tokens · {u.get('rounds', 0)} model round(s)" + (
        f" · {models}" if models else ""
    )


def visitor_address(headers: dict[str, str], peer: str | None) -> str | None:
    """The visitor's address from the UI's own proxy headers (see CLIENT_IP_SOURCE)."""
    h = {k.lower(): v for k, v in headers.items()}
    if CLIENT_IP_SOURCE in ("xff-last", "xff-first"):
        hops = [p.strip() for p in h.get("x-forwarded-for", "").split(",") if p.strip()]
        if hops:
            return hops[-1] if CLIENT_IP_SOURCE == "xff-last" else hops[0]
    elif h.get(CLIENT_IP_SOURCE, "").strip():
        return h[CLIENT_IP_SOURCE].split(",")[0].strip()
    return peer
