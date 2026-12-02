"""HTTP API: health, info, and POST /api/ask (the agent)."""

import os
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from specpilot import __version__
from specpilot.config import get_settings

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


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)  # the agent enforces the real limit


@app.post("/api/ask", tags=["agent"])
def ask_endpoint(req: AskRequest) -> Any:
    """Answer with [S#] citations, the tool trace and usage. 503 + Retry-After when every
    model is rate-limited. (Per-IP rate limits arrive with the public deploy, M4.)"""
    from specpilot.agent.guard import QuestionError
    from specpilot.agent.loop import ask
    from specpilot.store.db import connect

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
