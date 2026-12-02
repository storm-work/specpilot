"""Parse a WBDG "Export → JSON" file (a zip holding `content.json`) into UFC sections.

The export is a tree of nodes: `CHAPTER` → `HEADING` (label `1-4.2.1`, nested) → `TEXT` /
`TABLE`. Each heading with its own text becomes one Section with the heading's number as
its path, so citations look like `UFC 1-200-01 §1-4.2.1`. Tables become `kind="table"`
Sections under their parent heading. DoD commentary notes are kept, marked as commentary.
The export has no page numbers; citations link to the section instead.
"""

import html
import json
import re
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from specpilot.ingest.models import Section

_WS = re.compile(r"[ \t\r\f\v]+")
_TAG = re.compile(r"<[^>]+>")


@dataclass(frozen=True, slots=True)
class ExportInfo:
    designation: str  # "UFC 1-200-01"
    title: str
    version: str  # "September 30, 2026"
    status: str  # "ACTIVE"
    disposition: str | None  # "LATEST"


class _TableRows(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None and self.rows:
            self.rows[-1].append(" ".join("".join(self._cell).split()))
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _clean(text: str | None) -> str:
    if not text:
        return ""
    lines = (_WS.sub(" ", ln).strip() for ln in html.unescape(text).splitlines())
    return "\n".join(ln for ln in lines if ln)


def _strip_html(text: str | None) -> str:
    return _clean(_TAG.sub(" ", text or ""))


def table_text(table_html: str) -> str:
    parser = _TableRows()
    parser.feed(table_html)
    return "\n".join(" | ".join(r) for r in parser.rows if any(r))


def read_export(path: Path) -> tuple[ExportInfo, dict[str, Any]]:
    """Read the zip as exported (or an already extracted `content.json`)."""
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            content = json.loads(z.read("content.json"))
            names = z.namelist()
            disp = (
                json.loads(z.read("version-disposition.json"))
                if "version-disposition.json" in names
                else {}
            )
    else:
        content, disp = json.loads(path.read_text(encoding="utf-8")), {}
    c = content["criterion"]
    info = ExportInfo(
        designation=c["designation"],
        title=c["title"],
        version=c["versionNumber"],
        status=c.get("criterionStatus", ""),
        disposition=disp.get("disposition"),
    )
    return info, content


def parse_wbdg_export(
    path: Path, doc_key: str, *, expect_designation: str | None = None
) -> list[Section]:
    info, content = read_export(path)
    if expect_designation and info.designation != expect_designation:
        raise ValueError(
            f"{doc_key}: export is {info.designation!r}, manifest says {expect_designation!r}"
        )
    return parse_wbdg_content(content, doc_key)


def parse_wbdg_content(content: dict[str, Any], doc_key: str) -> list[Section]:
    out: list[Section] = []

    def visit(node: dict[str, Any], chapter: str) -> None:
        kind = node.get("type")
        if kind == "CHAPTER":
            # "CHAPTER 2" + "MODIFICATIONS TO IBC" → "Chapter 2 MODIFICATIONS TO IBC"
            label = (node.get("label") or "").capitalize()
            chapter = f"{label} {_clean(node.get('heading'))}".strip()
        elif kind == "HEADING":
            label = (node.get("label") or "").strip()
            title = _clean(node.get("heading")).rstrip(".")
            heading = f"{chapter}: {title}" if chapter else title
            children = node.get("children") or []
            texts = [_clean(c.get("content")) for c in children if c.get("type") == "TEXT"]
            notes = [_strip_html(n.get("content")) for n in node.get("commentary") or []]
            notes += [
                _strip_html(n.get("content"))
                for c in children
                if c.get("type") == "TEXT"
                for n in c.get("commentary") or []
            ]
            body = [f"{label} {title}.", *[t for t in texts if t]]
            body += [f"Commentary: {n}" for n in notes if n]
            anchor = node.get("id")  # WBDG node id → page link `versions/<v>#<id>`
            if len(body) > 1 and label:
                out.append(Section(doc_key, label, heading, "\n".join(body), anchor=anchor))
            for c in children:
                if c.get("type") == "TABLE":
                    rows = table_text((c.get("mediaAsset") or {}).get("content") or "")
                    name = f"{c.get('label') or 'Table'} {_clean(c.get('heading'))}".strip()
                    if rows:
                        out.append(
                            Section(
                                doc_key,
                                label,
                                f"{heading} ({name})",
                                f"{name}\n{rows}",
                                kind="table",
                                anchor=c.get("id") or anchor,
                            )
                        )
        for child in node.get("children") or []:
            if child.get("type") in ("CHAPTER", "HEADING"):
                visit(child, chapter)

    for top in content.get("sections") or []:
        visit(top, "")
    return out
