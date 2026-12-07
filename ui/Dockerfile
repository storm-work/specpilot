# SpecPilot demo UI (Streamlit). Build from the repo root: docker build -f ui/Dockerfile .
# A thin client of the API: no database, no AI keys; only SPECPILOT_API_URL (+ UI_API_TOKEN).

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PORT=8501

RUN pip install --no-cache-dir uv \
    && useradd --create-home appuser

WORKDIR /app

# Only the `ui` dependency group (streamlit, httpx); the API's packages are not installed.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --only-group ui --no-install-project

COPY ui ./ui

USER appuser
EXPOSE 8501
CMD ["sh", "-c", "uv run --no-sync streamlit run ui/app.py --server.port ${PORT} --server.address 0.0.0.0 --server.headless true --browser.gatherUsageStats false"]
