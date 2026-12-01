from fastapi.testclient import TestClient

from specpilot import __version__
from specpilot.api import app

client = TestClient(app)


def test_health_returns_ok() -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_info_reports_version_and_models_without_secrets() -> None:
    body = client.get("/api/info").json()

    assert body["version"] == __version__
    assert body["embedding_model"]
    assert not any("key" in k.lower() for k in body)
