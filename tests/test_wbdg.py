import json
import zipfile
from pathlib import Path

import pytest

from specpilot.ingest.fetch import ChecksumMismatchError, fetch_document
from specpilot.ingest.manifest import SourceDocument
from specpilot.ingest.wbdg import parse_wbdg_export, read_export, table_text


def _node(type_: str, label=None, heading=None, content=None, children=(), commentary=()):
    return {
        "type": type_,
        "label": label,
        "heading": heading,
        "content": content,
        "children": list(children),
        "commentary": [{"content": c} for c in commentary],
        "mediaAsset": None,
        "sentences": [],
    }


def _table(label: str, heading: str, html: str) -> dict:
    node = _node("TABLE", label, heading, heading)
    node["mediaAsset"] = {"content": html}
    return node


BG_TEXT = "The UFC program &quot;FC&quot; and O&amp;M.\nSecond paragraph."
TABLE_HTML = (
    "<table><tr><th>Employees</th><th>Stations</th></tr>"
    "<tr><td>Fewer than 100</td><td>1</td></tr></table>"
)

CONTENT = {
    "criterion": {
        "designation": "UFC 1-200-01",
        "title": "DoD Building Code",
        "versionNumber": "September 30, 2026",
        "criterionStatus": "ACTIVE",
    },
    "sections": [
        _node("CHAPTER", "CHAPTER 1", "INTRODUCTION", "INTRODUCTION", [
            _node("HEADING", "1-1", "Background.", "Background.", [
                _node("TEXT", content=BG_TEXT),
            ]),
            _node("HEADING", "1-4", "Applicability.", "Applicability.", [
                _node("HEADING", "1-4.2", "Levels of Construction.", None, [
                    _node("HEADING", "1-4.2.1", "Permanent Construction.", None, [
                        _node("TEXT", content="Permanent facilities must follow Chapter 2."),
                    ]),
                ]),
            ]),
            _node("HEADING", "1-5.5", "Photovoltaic Roofs.", None, [
                _node("TEXT", content="Consider integrated solar roofing."),
                _table("Table 1-1", "Stations", TABLE_HTML),
            ], commentary=["<p>Feasibility based on roof orientation.</p>"]),
        ]),
        _node("CHAPTER", "CHAPTER 2", "MODIFICATIONS TO IBC", None, [
            _node("HEADING", "2-1", "[IBC] CHAPTER 1 SCOPE [SUPPLEMENT].", None, [
                _node("TEXT", content="Use IBC Chapter 1 except as modified below."),
            ]),
        ]),
    ],
}  # fmt: skip


def _export(tmp_path: Path, content: dict = CONTENT) -> Path:
    path = tmp_path / "ufc-1-200-01.json.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("content.json", json.dumps(content))
        z.writestr("version-disposition.json", json.dumps({"disposition": "LATEST"}))
    return path


def _by_path(sections):
    return {(s.section_path, s.kind): s for s in sections}


def test_export_metadata_is_read_from_the_zip(tmp_path: Path) -> None:
    info, _ = read_export(_export(tmp_path))

    assert (info.designation, info.version, info.disposition) == (
        "UFC 1-200-01",
        "September 30, 2026",
        "LATEST",
    )


def test_headings_become_cited_sections_with_chapter_context(tmp_path: Path) -> None:
    s = _by_path(parse_wbdg_export(_export(tmp_path), "ufc"))

    bg = s[("1-1", "text")]
    assert bg.heading == "Chapter 1 INTRODUCTION: Background"
    assert bg.text == '1-1 Background.\nThe UFC program "FC" and O&M.\nSecond paragraph.'
    assert s[("1-4.2.1", "text")].text.endswith("must follow Chapter 2.")
    # headings with no text of their own are not separate sections
    assert ("1-4", "text") not in s
    assert ("1-4.2", "text") not in s
    assert s[("2-1", "text")].heading.startswith("Chapter 2 MODIFICATIONS TO IBC: [IBC]")


def test_tables_and_commentary(tmp_path: Path) -> None:
    s = _by_path(parse_wbdg_export(_export(tmp_path), "ufc"))

    pv = s[("1-5.5", "text")]
    assert "Commentary: Feasibility based on roof orientation." in pv.text
    table = s[("1-5.5", "table")]
    assert table.text == "Table 1-1 Stations\nEmployees | Stations\nFewer than 100 | 1"
    assert table.heading.endswith("(Table 1-1 Stations)")


def test_wrong_document_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="manifest says"):
        parse_wbdg_export(_export(tmp_path), "ufc", expect_designation="UFC 3-600-01")


def test_table_text_handles_colspan_rows() -> None:
    html = '<table><tr><th colspan="2">Title</th></tr><tr><td>a</td><td> b  c </td></tr></table>'

    assert table_text(html) == "Title\na | b c"


def test_manual_export_is_verified_not_downloaded(tmp_path: Path) -> None:
    doc = SourceDocument(
        key="ufc-1-200-01", title="t", doc_number="UFC 1-200-01", source="wbdg-json",
        edition="e", licence="l",
    )  # fmt: skip
    with pytest.raises(FileNotFoundError, match="by hand"):
        fetch_document(doc, tmp_path, client=None)  # type: ignore[arg-type]  # never used

    _export(tmp_path)
    first = fetch_document(doc, tmp_path, client=None)  # type: ignore[arg-type]
    assert first.status == "new-checksum"
    doc.sha256 = first.sha256
    assert fetch_document(doc, tmp_path, client=None).status == "verified"  # type: ignore[arg-type]

    doc.sha256 = "00" * 32
    with pytest.raises(ChecksumMismatchError):
        fetch_document(doc, tmp_path, client=None)  # type: ignore[arg-type]
