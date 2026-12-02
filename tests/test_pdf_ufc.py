from pathlib import Path

import pymupdf

from specpilot.ingest.pdf_ufc import Line, parse_ufc_lines, parse_ufc_pdf

HEADER = "UFC 3-600-01 8 August 2016 Change 6, 1 May 2024"


def _page(n: int, *lines: tuple[str, bool]) -> list[Line]:
    header, page_no = Line(HEADER, False, n, edge=True), Line(str(n), False, n, edge=True)
    return [header, *(Line(t, b, n) for t, b in lines), page_no]


def _doc() -> list[list[Line]]:
    toc = [(f"1-{i} TOPIC ........ {i}", False) for i in range(6)]
    return [
        _page(1, ("TABLE OF CONTENTS", True), *toc),
        _page(2, ("CHAPTER 1 INTRODUCTION", True), ("1-1 PURPOSE AND SCOPE.", True),
              ("This UFC provides requirements. See 3-4.2 for sprinklers.", False)),
        _page(3, ("1-1.1 Applicability. This applies to all new buildings.", True),
              ("It continues here.", False),
              ("3-4.2 must not start a section when it is not bold.", False)),
        _page(4, ("APPENDIX A REFERENCES", True), ("A-1 GENERAL.", True), ("NFPA 13.", False)),
    ]  # fmt: skip


def test_numbered_bold_lines_start_sections_with_pages() -> None:
    sections = parse_ufc_lines(_doc(), "ufc")

    assert [s.section_path for s in sections] == ["1-1", "1-1.1", "A-1"]
    purpose, applic, ref = sections
    assert purpose.heading == "Chapter 1 Introduction: PURPOSE AND SCOPE"
    assert (purpose.page_start, purpose.page_end) == (2, 2)
    assert applic.heading == "Chapter 1 Introduction: Applicability"
    assert "3-4.2 must not start" in applic.text
    assert ref.heading == "Appendix A References: GENERAL"


def test_toc_headers_and_page_numbers_are_dropped() -> None:
    text = "\n".join(s.text for s in parse_ufc_lines(_doc(), "ufc"))

    assert "TOPIC ...." not in text
    assert HEADER not in text
    assert "\n2\n" not in f"\n{text}\n"


def test_newer_layout_number_and_title_on_separate_lines_with_bullets() -> None:
    pages = [
        _page(5, ("CHAPTER 2", True), ("FIRE PROTECTION SERVICES", True),
              ("2-1.1", True), ("Design Analysis", True),
              ("Include these minimum criteria, as", False), ("applicable:", False),
              ("•", False), ("Building code analysis.", False),
              ("No Commentary", False)),
        _page(6, ("2-1.2", True), ("Drawings.", True), ("Provide drawings.", False)),
        _page(7),  # headers must repeat on >= 3 pages to count as boilerplate
    ]  # fmt: skip

    sections = parse_ufc_lines(pages, "ufs")

    assert [s.section_path for s in sections] == ["2-1.1", "2-1.2"]
    first = sections[0]
    assert first.heading == "Chapter 2 Fire Protection Services: Design Analysis"
    assert first.text == (
        "2-1.1 Design Analysis\n"
        "Include these minimum criteria, as applicable:\n"
        "• Building code analysis."
    )
    assert sections[1].heading.endswith(": Drawings")


def test_real_pdf_bold_detection(tmp_path: Path) -> None:
    pdf = tmp_path / "ufc.pdf"
    doc = pymupdf.open()
    for n in range(1, 4):
        page = doc.new_page()
        page.insert_text((72, 40), HEADER, fontname="helv", fontsize=9)
        if n == 1:
            page.insert_text((72, 100), "CHAPTER 2 DESIGN", fontname="hebo", fontsize=12)
        page.insert_text((72, 130), f"2-{n} SECTION {n}.", fontname="hebo", fontsize=11)
        page.insert_text(
            (72, 150), f"Body of 2-{n}; see 2-9 for more.", fontname="helv", fontsize=11
        )
    doc.save(pdf)
    doc.close()

    sections = parse_ufc_pdf(pdf, "ufc")

    assert [(s.section_path, s.page_start) for s in sections] == [
        ("2-1", 1),
        ("2-2", 2),
        ("2-3", 3),
    ]
    assert sections[0].heading == "Chapter 2 Design: SECTION 1"
    assert HEADER not in sections[1].text
