"""HTTP API. M0: health + info only; retrieval and the agent arrive in M1/M2."""

import os

from fastapi import FastAPI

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
