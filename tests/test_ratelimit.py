"""Rate limits on POST /api/ask: sliding windows, client identity, the 429 response."""

import pytest
from fastapi.testclient import TestClient

from specpilot import api
from specpilot.agent.loop import Answer, Usage
from specpilot.ratelimit import RateLimited, RateLimiter, Rule, client_key


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_client_window_slides_and_rejections_are_not_counted() -> None:
    clock = _Clock()
    limiter = RateLimiter([Rule(2, 60, "client")], clock=clock)
    limiter.hit("a")
    clock.t += 10
    limiter.hit("a")
    limiter.hit("b")  # other clients have their own bucket
    with pytest.raises(RateLimited) as e:
        limiter.hit("a")
    assert e.value.retry_after == pytest.approx(50) and e.value.scope == "client"
    clock.t += 30
    with pytest.raises(RateLimited):  # the rejection above didn't extend the window
        limiter.hit("a")
    clock.t += 21  # the first hit is now older than 60 s
    limiter.hit("a")


def test_global_cap_applies_across_clients_and_zero_disables_a_rule() -> None:
    limiter = RateLimiter([Rule(0, 60, "client"), Rule(3, 86_400, "global")], clock=_Clock())
    for key in ("a", "b", "c"):
        limiter.hit(key)
    with pytest.raises(RateLimited) as e:
        limiter.hit("d")
    assert e.value.scope == "global"


def test_client_key_trusts_the_ui_header_only_with_the_token() -> None:
    ui = {"X-SpecPilot-Token": "s3cret", "X-SpecPilot-Client": "203.0.113.7"}
    assert client_key(ui, "10.0.0.1", ui_token="s3cret") == "ui:203.0.113.7"
    forged = {**ui, "X-SpecPilot-Token": "guess"}
    assert client_key(forged, "10.0.0.1", ui_token="s3cret") == "10.0.0.1"
    assert client_key(ui, "10.0.0.1", ui_token=None) == "10.0.0.1"
    # spoofed earlier hops are ignored: the last hop is the one the proxy added
    xff = {"X-Forwarded-For": "1.2.3.4, 198.51.100.9"}
    assert client_key(xff, "10.0.0.1", ui_token=None, source="xff-last") == "198.51.100.9"
    # default: Cloudflare's header; without it (locally) the socket peer, never the XFF
    assert client_key(xff, "10.0.0.1", ui_token=None) == "10.0.0.1"
    cf = {**xff, "CF-Connecting-IP": "203.0.113.9"}
    assert client_key(cf, "10.0.0.1", ui_token=None) == "203.0.113.9"
    assert client_key({}, None, ui_token=None) == "unknown"


def test_api_ask_returns_429_with_retry_after(monkeypatch) -> None:
    from specpilot.agent import loop

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    ok = Answer("q", "Rails are 42 in. [S1]", "ok", [], [], Usage())
    monkeypatch.setattr("specpilot.store.db.connect", lambda: _Conn())
    monkeypatch.setattr(loop, "ask", lambda q, conn: ok)
    api.set_limiter(RateLimiter([Rule(1, 60, "client"), Rule(5, 86_400, "global")]))
    try:
        client = TestClient(api.app)
        first = client.post("/api/ask", json={"question": "how high?"})
        second = client.post("/api/ask", json={"question": "how high?"})
    finally:
        api.set_limiter(None)

    assert first.status_code == 200
    assert second.status_code == 429
    assert 59 <= int(second.headers["retry-after"]) <= 60
    assert second.json()["scope"] == "client"


def test_query_cache_reuses_vectors_and_passes_documents_through() -> None:
    from specpilot.providers.embeddings import QueryCache

    calls: list[tuple[list[str], str]] = []

    class _Inner:
        def embed(self, texts, input_type):
            calls.append((list(texts), input_type))
            return [[float(len(t))] for t in texts]

    cache = QueryCache(_Inner(), size=2)
    assert cache.embed(["Top rail  height?"], "query") == [[17.0]]
    assert cache.embed(["top rail height?"], "query") == [[17.0]]  # same after normalising
    assert cache.embed(["a", "top rail height?"], "query") == [[1.0], [17.0]]
    cache.embed(["doc"], "document")
    cache.embed(["doc"], "document")  # documents are never cached
    assert calls == [
        (["Top rail  height?"], "query"),
        (["a"], "query"),
        (["doc"], "document"),
        (["doc"], "document"),
    ]
    assert cache.hits == 2
    cache.embed(["b"], "query")  # size 2: the least recently used ("top rail") goes
    cache.embed(["top rail height?"], "query")
    assert calls[-1] == (["top rail height?"], "query")


def test_address_source_is_configurable_and_whoami_echoes_it(monkeypatch) -> None:
    from specpilot.ratelimit import peer_address

    h = {"X-Forwarded-For": "203.0.113.7, 172.68.1.1", "CF-Connecting-IP": "203.0.113.7"}
    assert peer_address(h, "10.0.0.1", "xff-last") == "172.68.1.1"
    assert peer_address(h, "10.0.0.1", "xff-first") == "203.0.113.7"
    assert peer_address(h, "10.0.0.1", "cf-connecting-ip") == "203.0.113.7"
    assert peer_address({}, "10.0.0.1", "true-client-ip") == "10.0.0.1"

    r = TestClient(api.app).get("/api/whoami", headers=h)
    body = r.json()
    assert body["headers"]["cf-connecting-ip"] == "203.0.113.7"
    assert body["address"] == "203.0.113.7"  # default source: cf-connecting-ip
