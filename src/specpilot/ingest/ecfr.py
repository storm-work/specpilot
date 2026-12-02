"""Parse eCFR full-text XML (one subpart) into sections at top-level paragraph granularity.

eCFR XML is already structured, so no layout guessing is needed:
- `DIV8 TYPE="SECTION" N="1926.502"` is a section; its `P` elements start with markers
  such as `(a)`, `(1)`, `(i)`, `(A)`. Each top-level paragraph `(a)`, `(b)`, ... becomes one
  Section with path `1926.502(d)`; text before the first `(a)` gets the bare section number.
- `DIV9 TYPE="APPENDIX"` is an appendix; it is split at `HD1`/`HD2` headings.
- `TABLE` elements become separate `kind="table"` Sections, rendered as pipe-separated rows.
"""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from specpilot.ingest.models import Section

_WS = re.compile(r"\s+")
_MARKER = re.compile(r"^\(([a-z]{1,2})\)")
_LEADING_MARKERS = re.compile(r"^(?:\(\w{1,4}\)\s*)+")
_NUMBERED = re.compile(r"^(?:\([a-z]{1,2}\)\s*)?\((\d+)\)")
# "(b) Scaffold platform construction. (1) Each platform ..." (title of at most ~12 words)
_INLINE_FIRST = re.compile(r"^\([a-z]{1,2}\)\s*(?:[^()]{0,100}?[.—]\s*)?\(1\)")
# A top-level paragraph longer than this is cut at its numbered sub-paragraphs (1), (2), ...
SPLIT_WORDS = 350
_SKIP = {"HEAD", "CITA", "AUTH", "SOURCE", "SECAUTH", "FTREF"}
_TEXT_TAGS = {"P", "HED", "PSPACE"}
_HEADING_TAGS = {"HD1", "HD2", "HD3"}


def _text(el: ET.Element) -> str:
    return _WS.sub(" ", " ".join(el.itertext())).strip()


def _table_text(table: ET.Element) -> str:
    rows = []
    for tr in table.iter("TR"):
        cells = [_text(c) for c in tr if c.tag in ("TH", "TD")]
        if any(cells):
            rows.append(" | ".join(cells))
    return "\n".join(rows)


def _next_letter(prev: str | None) -> str:
    """Expected next top-level marker: a, b, ..., z, aa, bb, ... (CFR style)."""
    if prev is None:
        return "a"
    if len(prev) == 1:
        return "aa" if prev == "z" else chr(ord(prev) + 1)
    return chr(ord(prev[0]) + 1) * 2


class _SectionBuilder:
    """Collects paragraphs of one DIV8/DIV9 and cuts them into Sections."""

    def __init__(self, doc_key: str, base_path: str, heading: str, *, by_letter: bool) -> None:
        self.doc_key = doc_key
        self.base_path = base_path
        self.base_heading = heading
        self.by_letter = by_letter
        self.out: list[Section] = []
        self._path = base_path
        self._heading = heading
        self._paras: list[str] = []
        self._letter: str | None = None

    def paragraph(self, text: str) -> None:
        if not text:
            return
        if self.by_letter:
            m = _MARKER.match(text)
            # "(i)" after "(h)" is the letter i; anywhere else it is a roman sub-paragraph.
            if m and m.group(1) == _next_letter(self._letter):
                self._flush()
                self._letter = m.group(1)
                self._path = f"{self.base_path}({self._letter})"
                self._heading = self._para_heading(text)
        self._paras.append(text)

    def heading(self, text: str) -> None:
        if not text:
            return
        self._flush()
        self._heading = f"{self.base_heading}: {text}"
        self._paras.append(text)

    def table(self, text: str) -> None:
        if text:
            self.out.append(Section(self.doc_key, self._path, self._heading, text, kind="table"))

    def finish(self) -> list[Section]:
        self._flush()
        return self.out

    def _flush(self) -> None:
        paras, self._paras = self._paras, []
        if not paras:
            return
        words = sum(len(p.split()) for p in paras)
        if self.by_letter and self._letter and words > SPLIT_WORDS:
            groups = self._numbered_groups(paras)
        else:
            groups = [(self._path, paras)]
        for path, group in groups:
            body = "\n".join(group).strip()
            if body:
                self.out.append(Section(self.doc_key, path, self._heading, body))

    def _numbered_groups(self, paras: list[str]) -> list[tuple[str, list[str]]]:
        """(b) ... (1) ... (2) ... → [("x(b)", lead-in), ("x(b)(1)", ...), ("x(b)(2)", ...)]."""
        # A real numbered list starts at once: "(b) Title. (1) ..." or "(b) Title." + "(1) ...".
        # Otherwise (e.g. a definitions list with "(1)" deep inside one entry) don't split.
        if _INLINE_FIRST.match(paras[0]):
            start = 0
        elif len(paras) > 1 and _NUMBERED.match(paras[1]) and _NUMBERED.match(paras[1])[1] == "1":
            start = 1
        else:
            return [(self._path, paras)]
        groups: list[tuple[str, list[str]]] = [(self._path, paras[:start])]
        expected = 1
        for i, p in enumerate(paras[start:]):
            m = _NUMBERED.match(p)
            if i == 0 or (m and int(m.group(1)) == expected):
                groups.append((f"{self._path}({expected})", []))
                expected += 1
            groups[-1][1].append(p)
        return [g for g in groups if g[1]]

    def _para_heading(self, text: str) -> str:
        # "(d) Personal fall arrest systems. (1) ..." → "<title>: Personal fall arrest systems"
        rest = _LEADING_MARKERS.sub("", text).strip()
        first = re.split(r"\.\s|—", rest, maxsplit=1)[0].rstrip(".").strip()
        if 0 < len(first) <= 80 and not first[:1].islower():
            return f"{self.base_heading}: {first}"
        return self.base_heading


def _walk(el: ET.Element, b: _SectionBuilder) -> None:
    for child in el:
        tag = child.tag
        if tag in _SKIP:
            continue
        if tag == "TABLE":
            b.table(_table_text(child))
        elif tag in _HEADING_TAGS:
            b.heading(_text(child))
        elif tag in _TEXT_TAGS or tag.startswith("FP"):
            b.paragraph(_text(child))
        else:  # containers: NOTE, FTNT, EXTRACT, EFFDNOT, DIV, GPOTABLE, ...
            _walk(child, b)


def parse_ecfr(xml: bytes | str | Path, doc_key: str) -> list[Section]:
    if isinstance(xml, Path):
        xml = xml.read_bytes()
    root = ET.fromstring(xml)
    sections: list[Section] = []
    for div in root.iter():
        kind = div.get("TYPE")
        if kind not in ("SECTION", "APPENDIX"):
            continue
        number = div.get("N", "").strip()
        head = div.find("HEAD")
        title = _text(head) if head is not None else number
        if kind == "SECTION":
            # "§ 1926.502 Fall protection systems criteria and practices." → keep the title only
            title = re.sub(r"^§\s*[\d.]+\s*", "", title).rstrip(".")
            path = number
        else:
            path = re.sub(r"\s+of Part \d+$", "", number)  # "Appendix A to Subpart P"
            # "Appendix A to Subpart M of Part 1926—Determining Roof Widths" → the title only
            title = re.sub(r"^.*?of Part \d+\s*[—–-]\s*", "", title)
        builder = _SectionBuilder(doc_key, path, title, by_letter=kind == "SECTION")
        _walk(div, builder)
        sections.extend(builder.finish())
    return sections
