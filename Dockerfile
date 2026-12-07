# SpecPilot API (FastAPI, managed with uv).
# Built in CI and by Render (no local Docker on the dev box).

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    APP_MODULE=specpilot.api:app \
    PORT=8000

RUN pip install --no-cache-dir uv \
    && useradd --create-home appuser

WORKDIR /app

# Dependencies first (better layer caching)
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-default-groups --no-install-project

COPY src ./src
RUN uv sync --frozen --no-default-groups

USER appuser
EXPOSE 8000
# Render sets $PORT; default 8000 locally
CMD ["sh", "-c", "uv run --no-sync uvicorn $APP_MODULE --host 0.0.0.0 --port ${PORT}"]
