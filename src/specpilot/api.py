"""HTTP API: health, info, and POST /api/ask (the agent)."""

import math
import os
import threading
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from specpilot import __version__
from specpilot.config import get_settings
from specpilot.ratelimit import (
    IP_HEADERS,
    RateLimited,
    RateLimiter,
    Rule,
    client_key,
    peer_address,
)

app = FastAPI(
    title="SpecPilot",
    version=__version__,
    summary="Ask questions about public building criteria; answers come with citations.",
)


@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/info", tags=["meta"])
def info() -> dict[str, object]:
    settings = get_settings()
    return {
        "name": "SpecPilot",
        "version": __version__,
        "environment": settings.app_env,
        # Render sets RENDER_GIT_COMMIT; used by the deploy workflow to confirm the live version.
        "commit": os.environ.get("RENDER_GIT_COMMIT"),
        "embedding_model": settings.embedding_model,
        "llm_models": settings.llm_models,
    }


@app.get("/api/documents", tags=["meta"])
def documents() -> list[dict[str, Any]]:
    """The corpus: one row per document (binding = mandatory criteria, else advisory)."""
    from specpilot.store.db import connect

    with connect() as conn:
        rows = conn.execute(
            "SELECT doc_number, title, edition, binding, url, chunk_count FROM documents"
            " ORDER BY doc_number"
        ).fetchall()
    keys = ("doc_number", "title", "edition", "binding", "url", "chunks")
    return [dict(zip(keys, r, strict=True)) for r in rows]


@app.get("/api/whoami", tags=["meta"])
def whoami(request: Request) -> dict[str, Any]:
    """Your own address as the API sees it (the proxy headers of this request), to check which
    source identifies a visitor behind the hosting proxy (CLIENT_IP_SOURCE)."""
    peer = request.client.host if request.client else None
    headers = dict(request.headers)
    return {
        "peer": peer,
        "headers": {k: request.headers[k] for k in IP_HEADERS if k in request.headers},
        "source": get_settings().client_ip_source,
        "address": peer_address(headers, peer, get_settings().client_ip_source),
    }


_limiter: RateLimiter | None = None
_limiter_lock = threading.Lock()


def get_limiter() -> RateLimiter:
    global _limiter
    with _limiter_lock:
        if _limiter is None:
            s = get_settings()
            _limiter = RateLimiter(
                [
                    Rule(s.rate_client_per_minute, 60, "client"),
                    Rule(s.rate_client_per_day, 86_400, "client"),
                    Rule(s.rate_global_per_day, 86_400, "global"),
                ]
            )
        return _limiter


def set_limiter(limiter: RateLimiter | None) -> None:
    """Tests: replace the limiter (None = rebuild from settings on the next request)."""
    global _limiter
    _limiter = limiter


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)  # the agent enforces the real limit


@app.post("/api/ask", tags=["agent"])
def ask_endpoint(req: AskRequest, request: Request) -> Any:
    """Answer with [S#] citations, the tool trace and usage. 429 + Retry-After over the
    per-client or daily limit; 503 + Retry-After when every model is rate-limited."""
    from specpilot.agent.guard import QuestionError
    from specpilot.agent.loop import ask
    from specpilot.store.db import connect

    settings = get_settings()
    token = settings.ui_api_token
    key = client_key(
        dict(request.headers),
        request.client.host if request.client else None,
        ui_token=token.get_secret_value() if token else None,
        source=settings.client_ip_source,
    )
    try:
        get_limiter().hit(key)
    except RateLimited as e:
        detail = (
            "The demo's question budget for today is used up; please try again later."
            if e.scope == "global"
            else "Too many questions; please wait a moment."
        )
        return JSONResponse(
            {"detail": detail, "scope": e.scope},
            status_code=429,
            headers={"Retry-After": str(max(1, math.ceil(e.retry_after)))},
        )

    try:
        with connect() as conn:
            answer = ask(req.question, conn=conn)
    except QuestionError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    body = answer.to_dict()
    if answer.status == "busy":
        wait = int(answer.retry_after or 30)
        return JSONResponse(
            {"detail": "The AI provider is busy; try again in a minute.", "answer": body},
            status_code=503,
            headers={"Retry-After": str(wait)},
        )
    if answer.status == "error":
        body["error"] = "internal error"  # details stay in the server log, not the response
        return JSONResponse({"detail": "The answer failed.", "answer": body}, status_code=502)
    return body
