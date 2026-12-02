"""End-to-end over a real Postgres + pgvector: load → embed → hybrid search."""

from pathlib import Path

import psycopg
import pytest

from specpilot.ingest.load import embed_pending, load_documents
from specpilot.ingest.manifest import SourceDocument
from specpilot.providers.embeddings import HashingEmbedder
from specpilot.retrieval.hybrid import search

pytestmark = pytest.mark.db

XML = """<?xml version="1.0"?>
<DIV6 N="M" TYPE="SUBPART">
<HEAD>Subpart M&#x2014;Fall Protection</HEAD>
<DIV8 N="1926.501" TYPE="SECTION">
<HEAD>&#xA7; 1926.501 Duty to have fall protection.</HEAD>
<P>(a) <I>General.</I> This section sets forth requirements for employers to provide fall
protection systems.</P>
<P>(b) <I>Unprotected sides and edges.</I> Each employee on a walking/working surface with an
unprotected side or edge which is 6 feet or more above a lower level shall be protected from
falling by the use of guardrail systems, safety net systems, or personal fall arrest
systems.</P>
</DIV8>
<DIV8 N="1926.502" TYPE="SECTION">
<HEAD>&#xA7; 1926.502 Fall protection systems criteria and practices.</HEAD>
<P>(a) <I>Guardrail systems.</I> Top edge height of top rails shall be 42 inches plus or minus
3 inches above the walking/working level.</P>
<P>(b) <I>Personal fall arrest systems.</I> Arresting force on an employee shall not exceed
1,800 pounds when used with a body harness.</P>
</DIV8>
</DIV6>
"""


@pytest.fixture
def corpus(tmp_path: Path) -> tuple[SourceDocument, Path]:
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "osha-m.xml").write_text(XML, encoding="utf-8")
    doc = SourceDocument.model_validate(
        {
            "key": "osha-m",
            "title": "Fall Protection",
            "doc_number": "29 CFR 1926 Subpart M",
            "source": "ecfr",
            "ecfr": {"title": 29, "part": "1926", "subpart": "M", "date": "2026-11-30"},
            "edition": "test",
            "licence": "public domain",
        }
    )
    return doc, raw


def _load(db: psycopg.Connection, corpus, embedder: HashingEmbedder) -> int:
    doc, raw = corpus
    load_documents(db, [doc], raw, report=lambda _: None)
    return embed_pending(db, embedder, report=lambda _: None).embedded


def test_load_embeds_once_and_reembeds_only_changed_chunks(db, corpus) -> None:
    embedder = HashingEmbedder()
    assert _load(db, corpus, embedder) == 4
    assert _load(db, corpus, embedder) == 0  # unchanged → nothing to embed

    _, raw = corpus
    xml = (raw / "osha-m.xml").read_text(encoding="utf-8").replace("42 inches", "43 inches")
    (raw / "osha-m.xml").write_text(xml, encoding="utf-8")
    assert _load(db, corpus, embedder) == 1


def test_hybrid_search_finds_paraphrase_exact_reference_and_links(db, corpus) -> None:
    embedder = HashingEmbedder()
    _load(db, corpus, embedder)

    result = search(db, embedder, "how high must the top rail of a guardrail be", k=3)
    assert result.hits[0].section_path == "1926.502(a)"
    assert result.hits[0].citation == "29 CFR 1926.502(a)"
    assert result.hits[0].link == (
        "https://www.ecfr.gov/on/2026-11-30/title-29/section-1926.502#p-1926.502(a)"
    )

    exact = search(db, embedder, "what does 1926.502(b) say", k=3)
    assert exact.refs == ["1926.502(b)"]
    assert exact.hits[0].section_path == "1926.502(b)"
    assert exact.hits[0].ranks["exact"] == 1


def test_modes_and_document_filter(db, corpus) -> None:
    embedder = HashingEmbedder()
    _load(db, corpus, embedder)

    kw = search(db, None, "body harness arresting force", k=2, mode="keyword")
    assert kw.hits[0].section_path == "1926.502(b)"
    assert set(kw.hits[0].ranks) == {"keyword"}

    vec = search(db, embedder, "body harness arresting force", k=2, mode="vector")
    assert set(vec.hits[0].ranks) == {"vector"}

    none = search(db, embedder, "guardrail", k=3, doc_keys=["other-doc"])
    assert none.hits == []
