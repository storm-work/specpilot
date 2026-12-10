"""The Streamlit UI: API client and formatting helpers, and the page run headless (AppTest)."""

import json
import sys
from pathlib import Path

import httpx
import pytest

UI = Path(__file__).resolve().parents[1] / "ui"
sys.path.insert(0, str(UI))

import specpilot_ui as ui  # noqa: E402

CITE = {
    "label": "S1",
    "citation": "29 CFR 1926.502(b)(1)",
    "doc_number": "29 CFR 1926 Subpart M",
    "section_path": "1926.502(b)(1)",
    "heading": "Guardrail systems",
    "link": "https://www.ecfr.gov/current/title-29/section-1926.502#p-1926.502(b)(1)",
    "binding": True,
    "chunk_id": "m:1926.502(b)(1):text",
}
ADVISORY = {
    **CITE,
    "label": "S2",
    "citation": "UFS 3-600-01 2-1",
    "link": None,
    "binding": False,
    "chunk_id": "ufs:2-1:text",
}
ANSWER = {
    "question": "How high?",
    "text": "The top rail must be 42 in. ± 3 in. high [S1]. Costs $5 to $9 [S1, S2].",
    "status": "ok",
    "citations": [CITE, ADVISORY],
    "retrieved": [CITE, ADVISORY, {**CITE, "chunk_id": "other", "label": "S3"}],
    "trace": [
        {
            "tool": "search_criteria",
            "arguments": '{"query":"top rail"}',
            "ok": True,
            "ms": 812.0,
            "sources": ["S1", "S2", "S3"],
        }
    ],
    "usage": {
        "rounds": 1,
        "prompt_tokens": 2000,
        "completion_tokens": 400,
        "latency_ms": 1900,
        "models": ["openai/gpt-oss-120b"],
    },
    "dropped_citations": ["S9"],
    "flagged": [{"chunk_id": "x"}],
}


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_answer_markdown_links_labels_and_escapes_dollars() -> None:
    md = ui.answer_markdown(ANSWER)
    assert f"[[S1]({CITE['link']})]" in md
    assert f"[[S1]({CITE['link']}), S2]" in md  # no link for S2: plain label
    assert r"\$5 to \$9" in md


def test_sources_split_cited_from_other_and_mark_advisory() -> None:
    cited, other = ui.source_rows(ANSWER)
    assert [c["label"] for c in cited] == ["S1", "S2"]
    assert [c["chunk_id"] for c in other] == ["other"]
    assert "advisory" in ui.source_line(ADVISORY) and "advisory" not in ui.source_line(CITE)
    assert ui.usage_line(ANSWER) == "1.9 s · 2,400 tokens · 1 model round(s) · gpt-oss-120b"


def test_ask_maps_api_responses(monkeypatch) -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        q = json.loads(request.read())["question"]
        if q == "limit":
            return httpx.Response(429, json={"detail": "Too many"}, headers={"retry-after": "30"})
        if q == "busy":
            return httpx.Response(503, json={"detail": "busy"}, headers={"retry-after": "12"})
        if q == "long":
            return httpx.Response(422, json={"detail": "Question too long"})
        return httpx.Response(200, json=ANSWER)

    monkeypatch.setattr(ui, "UI_API_TOKEN", "tok")
    with _client(handler) as c:
        assert ui.ask("ok", visitor="203.0.113.7", client=c).answer == ANSWER
        limited = ui.ask("limit", client=c)
        assert (limited.kind, limited.retry_after) == ("limited", 30)
        assert ui.ask("busy", client=c).kind == "busy"
        assert ui.ask("long", client=c).detail == "Question too long"
    assert sent[0].headers["x-specpilot-client"] == "203.0.113.7"
    assert "x-specpilot-token" not in sent[1].headers  # no visitor: nothing to vouch for

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with _client(down) as c:
        assert ui.ask("x", client=c).kind == "error"
        assert ui.documents(client=c) == []

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    def asleep(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("asleep")

    with _client(slow) as c:
        assert "took too long" in ui.ask("x", client=c).detail
    with _client(asleep) as c:
        assert ui.ask("x", client=c).detail == ui.WAKING


def test_page_renders_an_answer(monkeypatch) -> None:
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setattr(
        ui,
        "documents",
        lambda: [{"doc_number": "UFS 3-600-01", "title": "Fire", "binding": False, "url": None}],
    )
    monkeypatch.setattr(ui, "ask", lambda q, visitor=None: ui.Reply("answer", answer=ANSWER))

    at = testing.AppTest.from_file(str(UI / "app.py"), default_timeout=30)
    at.run()
    assert not at.exception
    at.text_area(key="question").input("How high is a top rail?")
    at.button[-1].click()  # the form's "Ask" button
    at.run()

    assert not at.exception
    page = " ".join(m.value for m in at.markdown)
    assert "42 in." in page and "29 CFR 1926.502(b)(1)" in page
    assert any("injection guard" in i.value for i in at.info)


def test_page_shows_rate_limit_message(monkeypatch) -> None:
    testing = pytest.importorskip("streamlit.testing.v1")
    monkeypatch.setattr(ui, "documents", lambda: [])
    monkeypatch.setattr(
        ui, "ask", lambda q, visitor=None: ui.Reply("limited", detail="Too many", retry_after=30)
    )
    at = testing.AppTest.from_file(str(UI / "app.py"), default_timeout=30)
    at.run()
    at.button[0].click()  # first example question
    at.run()
    assert not at.exception
    assert "retry in about 30 s" in at.warning[0].value


def test_visitor_address_follows_the_configured_source(monkeypatch) -> None:
    h = {"X-Forwarded-For": "203.0.113.7, 172.68.1.1", "CF-Connecting-IP": "203.0.113.7"}
    assert ui.visitor_address(h, "10.0.0.1") == "203.0.113.7"  # default: cf-connecting-ip
    monkeypatch.setattr(ui, "CLIENT_IP_SOURCE", "xff-last")
    assert ui.visitor_address(h, "10.0.0.1") == "172.68.1.1"
    assert ui.visitor_address({}, "10.0.0.1") == "10.0.0.1"
