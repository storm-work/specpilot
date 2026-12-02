"""Parse a Unified Facilities Criteria (UFC) PDF into numbered sections.

UFC documents number every paragraph: `CHAPTER 3 ...`, `3-4 SPRINKLERS.`, `3-4.2 Design.`,
`APPENDIX A REFERENCES`, `A-1 ...`. A heading is a line that *starts* with such a number and
whose first span is bold, so cross-references in running text ("see 3-4.2") are not mistaken
for headings. Running headers/footers (repeated on many pages) and table-of-contents pages
(dot leaders) are dropped. Page numbers are physical, 1-based (what `#page=N` links use).
"""

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from specpilot.ingest.models import Section

# "3-4.2 Design." or just "3-4.2" (newer layouts put the title on the next line)
_NUMBERED = re.compile(r"^((?:[1-9]\d?|[A-H])-\d{1,3}(?:\.\d{1,3}){0,5})\.?(?:\s+(\S.*))?$")
_SENTENCE_END = (".", ":", ";", "?", "!")
# Placeholders printed by the UFC/UFS template, not content
_TEMPLATE_LINES = {"No Commentary", "Reserved", "Reserved."}
_CHAPTER = re.compile(r"^(CHAPTER\s+\d+|APPENDIX\s+[A-Z])\b[\s:.\-–—]*(.*)$", re.I)
_DOT_LEADER = re.compile(r"(\.\s?){5,}\s*\S*\d+\s*$")
_PAGE_NO = re.compile(r"^(?:page\s+)?[\divxlcIVXLC\-]{1,8}$", re.I)
_DIGITS = re.compile(r"\d+")
_BOLD = 1 << 4  # pymupdf span flag


@dataclass(slots=True)
class Line:
    text: str
    bold_start: bool
    page: int  # 1-based
    edge: bool = False  # in the top/bottom margin band, where running headers/footers live


_EDGE_BAND = 0.12  # fraction of page height (UFC headers are 2 lines: number + date)


def _page_lines(page: pymupdf.Page, page_no: int) -> list[Line]:
    out: list[Line] = []
    height = page.rect.height
    data = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
    for block in data["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = " ".join(" ".join(s["text"] for s in spans).split())
            bold = bool(spans[0]["flags"] & _BOLD) or "bold" in spans[0]["font"].lower()
            y0, y1 = line["bbox"][1], line["bbox"][3]
            edge = y1 < height * _EDGE_BAND or y0 > height * (1 - _EDGE_BAND)
            out.append(Line(text, bold, page_no, edge))
    return out


def _is_toc_page(lines: list[Line]) -> bool:
    leaders = sum(1 for ln in lines if _DOT_LEADER.search(ln.text))
    return leaders >= 5 or any(ln.text.upper() == "TABLE OF CONTENTS" for ln in lines[:8])


def _boilerplate(pages: list[list[Line]]) -> set[str]:
    """Margin lines that repeat on at least 30% of pages (digits ignored) are headers/footers.

    Only margin lines count: numbered body headings also look alike once digits are ignored."""
    counts: Counter[str] = Counter()
    for lines in pages:
        counts.update(
            {
                _DIGITS.sub("#", ln.text)
                for ln in lines
                if ln.edge and not _NUMBERED.match(ln.text) and not _CHAPTER.match(ln.text)
            }
        )
    threshold = max(3, int(len(pages) * 0.3))
    return {k for k, n in counts.items() if n >= threshold}


def _clean_heading(text: str) -> str:
    return text.strip().rstrip(".").strip()


def _is_bullet(text: str) -> bool:
    """A line holding only a bullet glyph (•, ▪, -, or a private-use symbol-font char)."""
    return len(text) <= 2 and not any(ch.isalnum() for ch in text)


def _append(body: list[str], text: str) -> None:
    """Rebuild paragraphs from visual lines: bullets start an item, wrapped lines are joined."""
    if _is_bullet(text):
        body.append("•")
    elif body and body[-1] == "•":
        body[-1] = f"• {text}"
    elif len(body) > 1 and not body[-1].endswith(_SENTENCE_END):
        body[-1] = f"{body[-1]} {text}"
    else:
        body.append(text)


def parse_ufc_lines(pages: list[list[Line]], doc_key: str) -> list[Section]:
    """Core of the parser, separated from pymupdf so it can be unit-tested with plain lines."""
    noise = _boilerplate(pages)
    sections: list[Section] = []
    path: str | None = None
    heading = ""
    chapter = ""
    body: list[str] = []
    first_page = last_page = 0
    started = False
    # The title on the line after a bare "CHAPTER 2" / "2-1.1" line
    pending: str | None = None  # "chapter" | "section" | None

    def flush() -> None:
        text = "\n".join(b for b in body if b != "•").strip()
        if path and text:
            full = f"{chapter}: {heading}" if chapter and heading else heading or chapter
            sections.append(Section(doc_key, path, full, text, "text", first_page, last_page))

    for lines in pages:
        if _is_toc_page(lines):
            continue
        for ln in lines:
            if ln.edge and (_DIGITS.sub("#", ln.text) in noise or _PAGE_NO.match(ln.text)):
                continue
            if pending and ln.bold_start and not _NUMBERED.match(ln.text):
                if pending == "chapter":
                    chapter = f"{chapter} {_clean_heading(ln.text).title()}"
                else:
                    heading = _clean_heading(ln.text)
                    body[0] = f"{body[0]} {ln.text}"
                pending = None
                continue
            pending = None
            chap = _CHAPTER.match(ln.text)
            num = _NUMBERED.match(ln.text)
            if chap and (ln.bold_start or ln.text.isupper()):
                flush()
                started = True
                label = chap.group(1).upper().replace("  ", " ")
                title = _clean_heading(chap.group(2)).title()
                chapter = f"{label.title()} {title}".strip()
                path, heading, body = None, "", []
                pending = None if title else "chapter"
                continue
            if num and ln.bold_start and started:
                flush()
                path = num.group(1)
                rest = num.group(2) or ""
                # "3-4.2 Design. The sprinkler system shall ..." → heading "Design", body keeps all
                title, _, _ = rest.partition(". ")
                heading = _clean_heading(title) if len(title) <= 90 else ""
                body = [f"{path} {rest}".strip()]
                first_page = last_page = ln.page
                pending = None if rest else "section"
                continue
            if path and ln.text not in _TEMPLATE_LINES:
                _append(body, ln.text)
                last_page = ln.page
    flush()
    return sections


def parse_ufc_pdf(pdf: Path, doc_key: str) -> list[Section]:
    with pymupdf.open(pdf) as doc:
        pages = [_page_lines(page, i + 1) for i, page in enumerate(doc)]
    return parse_ufc_lines(pages, doc_key)
