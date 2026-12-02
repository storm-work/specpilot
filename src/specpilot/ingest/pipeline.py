"""Glue: manifest → raw file → Sections → Chunks (with citation links)."""

import re
from pathlib import Path

from specpilot.ingest.chunk import chunk_sections
from specpilot.ingest.ecfr import parse_ecfr
from specpilot.ingest.manifest import SourceDocument
from specpilot.ingest.models import Chunk, Section
from specpilot.ingest.pdf_ufc import parse_ufc_pdf
from specpilot.ingest.wbdg import parse_wbdg_export

ECFR_WEB = "https://www.ecfr.gov/on"
_CFR_SECTION = re.compile(r"^(\d+)\.(\d+)")


def parse_document(doc: SourceDocument, raw_dir: Path) -> list[Section]:
    path = raw_dir / doc.filename
    if not path.exists():
        raise FileNotFoundError(f"{doc.key}: {path} is missing; run `specpilot fetch` first")
    if doc.source == "ecfr":
        return parse_ecfr(path, doc.key)
    if doc.source == "wbdg-json":
        return parse_wbdg_export(path, doc.key, expect_designation=doc.doc_number)
    return parse_ufc_pdf(path, doc.key)


def citation_link(doc: SourceDocument, chunk: Chunk) -> str | None:
    """Best deep link for a chunk: the paragraph where possible, else the document."""
    if doc.source == "ecfr" and doc.ecfr:
        base = f"{ECFR_WEB}/{doc.ecfr.date.isoformat()}/title-{doc.ecfr.title}"
        m = _CFR_SECTION.match(chunk.section_path)
        if m:  # 1926.502(d)(16) → section-1926.502#p-1926.502(d)(16)
            section = f"{m.group(1)}.{m.group(2)}"
            anchor = f"#p-{chunk.section_path}" if chunk.section_path != section else ""
            return f"{base}/section-{section}{anchor}"
        return f"{base}/part-{doc.ecfr.part}/subpart-{doc.ecfr.subpart}"
    if doc.source == "wbdg-json" and doc.url:
        page = doc.url.split("#", 1)[0]
        anchor = chunk.meta.get("anchor")
        return f"{page}#{anchor}" if anchor else page
    if doc.url:
        page = f"#page={chunk.page_start}" if chunk.page_start else ""
        return f"{doc.url}{page}"
    return None


def chunk_document(doc: SourceDocument, raw_dir: Path) -> list[Chunk]:
    chunks = chunk_sections(parse_document(doc, raw_dir))
    for c in chunks:
        c.meta["doc_number"] = doc.doc_number
        c.meta["binding"] = "yes" if doc.binding else "no"
        link = citation_link(doc, c)
        if link:
            c.meta["link"] = link
    return chunks
