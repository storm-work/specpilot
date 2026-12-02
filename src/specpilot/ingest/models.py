"""Data passed between the ingest steps: parse → Section → chunk → Chunk."""

from dataclasses import asdict, dataclass, field
from typing import Literal

Kind = Literal["text", "table"]


@dataclass(slots=True)
class Section:
    """One logical unit of a source document, as found by a parser.

    `section_path` is the citable address inside the document: `3-4.2` for a UFC,
    `1926.502(d)` for a CFR section paragraph, `Appendix A to Subpart P` for an appendix.
    """

    doc_key: str
    section_path: str
    heading: str
    text: str
    kind: Kind = "text"
    page_start: int | None = None
    page_end: int | None = None
    anchor: str | None = None  # source-specific id for deep links (WBDG node id)


@dataclass(slots=True)
class Chunk:
    """A retrievable piece of text: a whole section, or one part of a long section."""

    doc_key: str
    section_path: str
    heading: str
    text: str
    kind: Kind
    ordinal: int  # position of the chunk within its document (0-based)
    part: int  # 1-based part number when a section was split, else 1
    tokens: int
    page_start: int | None = None
    page_end: int | None = None
    meta: dict[str, str] = field(default_factory=dict)

    @property
    def chunk_id(self) -> str:
        """Stable id: same input → same id, so re-ingesting can upsert."""
        suffix = f"#{self.part}" if self.part > 1 else ""
        return f"{self.doc_key}:{self.section_path}{suffix}:{self.kind}"

    def to_dict(self) -> dict[str, object]:
        return {"chunk_id": self.chunk_id, **asdict(self)}
