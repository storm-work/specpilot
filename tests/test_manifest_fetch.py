import hashlib
from pathlib import Path

import httpx
import pytest

from specpilot.ingest.fetch import ChecksumMismatchError, fetch_document
from specpilot.ingest.manifest import SourceDocument, load_manifest, record_checksum

MANIFEST = """\
# comment kept
documents:
  - key: osha-1926-m
    title: "Fall Protection"
    doc_number: "29 CFR 1926 Subpart M"
    source: ecfr
    ecfr: { title: 29, part: "1926", subpart: M, date: 2026-11-30 }
    edition: "eCFR"
    licence: "public domain"
    sha256:

  - key: ufc-3-600-01
    title: "Fire Protection"
    doc_number: "UFC 3-600-01"
    source: pdf
    url: "https://example.test/ufc.pdf"
    edition: "2016, Change 6"
    licence: "public domain"
    sha256:
"""

PDF_BYTES = b"%PDF-1.7\nfake body"


def _client(body: bytes = PDF_BYTES, calls: list[str] | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(request.url))
        return httpx.Response(200, content=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def _pdf_doc(sha: str | None = None) -> SourceDocument:
    return SourceDocument(
        key="ufc-x", title="t", doc_number="UFC X", source="pdf",
        url="https://example.test/x.pdf", edition="e", licence="l", sha256=sha,
    )  # fmt: skip


def test_manifest_loads_and_builds_ecfr_url(tmp_path: Path) -> None:
    path = tmp_path / "sources.yaml"
    path.write_text(MANIFEST, encoding="utf-8")

    m = load_manifest(path)

    assert [d.key for d in m.documents] == ["osha-1926-m", "ufc-3-600-01"]
    assert m.get("osha-1926-m").download_url == (
        "https://www.ecfr.gov/api/versioner/v1/full/2026-11-30/title-29.xml?part=1926&subpart=M"
    )
    assert m.get("ufc-3-600-01").filename == "ufc-3-600-01.pdf"


def test_pdf_source_without_url_is_rejected() -> None:
    with pytest.raises(ValueError, match="needs `url`"):
        SourceDocument(key="x", title="t", doc_number="n", source="pdf", edition="e", licence="l")


def test_record_checksum_fills_only_that_document_and_keeps_comments(tmp_path: Path) -> None:
    path = tmp_path / "sources.yaml"
    path.write_text(MANIFEST, encoding="utf-8")

    record_checksum(path, "ufc-3-600-01", "ab" * 32)

    text = path.read_text(encoding="utf-8")
    assert text.startswith("# comment kept")
    m = load_manifest(path)
    assert m.get("ufc-3-600-01").sha256 == "ab" * 32
    assert m.get("osha-1926-m").sha256 is None
    with pytest.raises(ValueError, match="already recorded"):
        record_checksum(path, "ufc-3-600-01", "cd" * 32)


def test_first_fetch_reports_new_checksum_then_uses_cache(tmp_path: Path) -> None:
    calls: list[str] = []
    first = fetch_document(_pdf_doc(), tmp_path, _client(calls=calls))
    assert first.status == "new-checksum"
    assert first.sha256 == hashlib.sha256(PDF_BYTES).hexdigest()

    second = fetch_document(_pdf_doc(first.sha256), tmp_path, _client(calls=calls))

    assert second.status == "cached"
    assert len(calls) == 1


def test_changed_source_fails_and_keeps_no_file(tmp_path: Path) -> None:
    with pytest.raises(ChecksumMismatchError):
        fetch_document(_pdf_doc("00" * 32), tmp_path, _client())

    assert list(tmp_path.iterdir()) == []


def test_html_instead_of_pdf_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="expected a PDF"):
        fetch_document(_pdf_doc(), tmp_path, _client(b"<!doctype html><html></html>"))
