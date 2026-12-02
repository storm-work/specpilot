"""Retrieval and provider logic that needs no database or network."""

import math

import httpx
import pytest

from specpilot.ingest.manifest import SourceDocument
from specpilot.ingest.models import Chunk
from specpilot.ingest.pipeline import citation_link
from specpilot.providers.embeddings import EmbeddingError, HashingEmbedder, VoyageEmbedder, batches
from specpilot.retrieval.hybrid import Hit, extract_refs, rrf


def test_extract_refs_finds_cfr_ufc_and_document_numbers() -> None:
    cfr, ufc, docs = extract_refs("Compare 1926.502(d)(16) with UFC 3-301-01 1-4.2 and § 2-1")

    assert cfr == ["1926.502(d)(16)"]
    assert ufc == ["1-4.2", "2-1"]
    assert docs == ["UFC 3-301-01"]


def test_document_numbers_are_not_paragraph_refs() -> None:
    cfr, ufc, _ = extract_refs("What does UFC 3-600-01 require? See 29 CFR 1926")

    assert cfr == []
    assert ufc == []


def test_rrf_rewards_agreement_between_lists() -> None:
    fused = rrf({"keyword": ["a", "b", "c"], "vector": ["c", "a", "d"]})

    assert [cid for cid, _, _ in fused] == ["a", "c", "b", "d"]
    assert fused[0][2] == {"keyword": 1, "vector": 2}
    assert fused[0][1] == pytest.approx(1 / 61 + 1 / 62)


def _hit(doc_number: str, path: str, page: int | None = None) -> Hit:
    return Hit("id", "k", doc_number, path, "h", "t", "text", None, page, True, 0.0)


def test_citations() -> None:
    assert _hit("29 CFR 1926 Subpart M", "1926.502(d)(16)").citation == "29 CFR 1926.502(d)(16)"
    assert (
        _hit("29 CFR 1926 Subpart M", "Appendix C to Subpart M").citation
        == "29 CFR 1926, Appendix C to Subpart M"
    )
    assert _hit("UFC 3-301-01", "1-4.2").citation == "UFC 3-301-01 §1-4.2"
    assert _hit("UFS 4-010-01", "6-4.1", 78).citation == "UFS 4-010-01 §6-4.1, p. 78"


def test_citation_links_for_wbdg_and_ecfr() -> None:
    wbdg = SourceDocument(
        key="ufc-x", title="t", doc_number="UFC 1-200-01", source="wbdg-json", edition="e",
        licence="l", url="https://digital.wbdg.org/versions/v1#first-node",
    )  # fmt: skip
    chunk = Chunk("ufc-x", "1-4.2.1", "h", "t", "text", 0, 1, 1, meta={"anchor": "node-9"})
    assert citation_link(wbdg, chunk) == "https://digital.wbdg.org/versions/v1#node-9"

    ecfr = SourceDocument.model_validate({
        "key": "m", "title": "t", "doc_number": "29 CFR 1926 Subpart M", "source": "ecfr",
        "ecfr": {"title": 29, "part": "1926", "subpart": "M", "date": "2026-11-30"},
        "edition": "e", "licence": "l",
    })  # fmt: skip
    appendix = Chunk("m", "Appendix C to Subpart M", "h", "t", "text", 0, 1, 1)
    assert citation_link(ecfr, appendix) == (
        "https://www.ecfr.gov/on/2026-11-30/title-29/part-1926/subpart-M"
    )


def test_batches_respect_item_and_token_limits() -> None:
    groups = batches(list(range(6)), [100, 100, 900, 50, 50, 50], max_items=2, max_tokens=1000)

    assert groups == [[0, 1], [2, 3], [4, 5]]
    assert batches([0], [5000], max_items=10, max_tokens=1000) == [[0]]


def test_hashing_embedder_is_normalised_and_similarity_follows_shared_words() -> None:
    e = HashingEmbedder(dimensions=256)
    guard, rail, harness = e.embed(
        ["guardrail top rail height", "top rail height inches", "body harness force"], "document"
    )

    def cos(a, b):
        return sum(x * y for x, y in zip(a, b, strict=True))

    assert math.isclose(sum(v * v for v in guard), 1.0, rel_tol=1e-9)
    assert cos(guard, rail) > cos(guard, harness)


def _voyage(handler, sleeps: list[float] | None = None) -> VoyageEmbedder:
    return VoyageEmbedder(
        api_key="test",
        dimensions=3,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=(sleeps.append if sleeps is not None else lambda _: None),
    )


def test_voyage_orders_by_index_counts_usage_and_retries_429() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "7"}, text="slow down")
        body = request.read().decode()
        assert '"input_type":"query"' in body.replace(" ", "")
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 1, "embedding": [0.0, 1.0, 0.0]},
                    {"index": 0, "embedding": [1.0, 0.0, 0.0]},
                ],
                "usage": {"total_tokens": 12},
            },
        )

    sleeps: list[float] = []
    voyage = _voyage(handler, sleeps)
    vectors = voyage.embed(["a", "b"], "query")

    assert vectors == [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    assert sleeps == [7.0]
    assert (voyage.usage.requests, voyage.usage.tokens, voyage.usage.retries) == (1, 12, 1)


def test_voyage_does_not_retry_auth_errors() -> None:
    voyage = _voyage(lambda r: httpx.Response(401, text="invalid key"))

    with pytest.raises(EmbeddingError, match="401"):
        voyage.embed(["a"], "document")


def test_voyage_paces_requests_under_rpm_and_tpm() -> None:
    now = {"t": 0.0}
    sleeps: list[float] = []

    def sleep(s: float) -> None:
        sleeps.append(s)
        now["t"] += s

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"data": [{"index": 0, "embedding": [1.0]}], "usage": {"total_tokens": 6000}}
        )

    voyage = VoyageEmbedder(
        api_key="k", dimensions=1, rpm=3, tpm=10_000, sleep=sleep, clock=lambda: now["t"],
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )  # fmt: skip
    voyage.embed(["x" * 100], "document")
    assert sleeps == []  # first request: budget free
    voyage.embed(["x" * 100], "document")  # 6000 + est. > 10K? no: est. ~29 tokens → fits
    assert sleeps == []
    voyage.embed(["x" * 100], "document")  # 12K used in the window → must wait ~60 s
    assert len(sleeps) == 1 and 59 < sleeps[0] <= 61
