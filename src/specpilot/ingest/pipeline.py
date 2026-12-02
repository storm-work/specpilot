"""Glue: manifest → raw file → Sections → Chunks."""

from pathlib import Path

from specpilot.ingest.chunk import chunk_sections
from specpilot.ingest.ecfr import parse_ecfr
from specpilot.ingest.manifest import SourceDocument
from specpilot.ingest.models import Chunk, Section
from specpilot.ingest.pdf_ufc import parse_ufc_pdf
from specpilot.ingest.wbdg import parse_wbdg_export


def parse_document(doc: SourceDocument, raw_dir: Path) -> list[Section]:
    path = raw_dir / doc.filename
    if not path.exists():
        raise FileNotFoundError(f"{doc.key}: {path} is missing; run `specpilot fetch` first")
    if doc.source == "ecfr":
        return parse_ecfr(path, doc.key)
    if doc.source == "wbdg-json":
        return parse_wbdg_export(path, doc.key, expect_designation=doc.doc_number)
    return parse_ufc_pdf(path, doc.key)


def chunk_document(doc: SourceDocument, raw_dir: Path) -> list[Chunk]:
    chunks = chunk_sections(parse_document(doc, raw_dir))
    for c in chunks:
        c.meta["doc_number"] = doc.doc_number
        c.meta["binding"] = "yes" if doc.binding else "no"
    return chunks
