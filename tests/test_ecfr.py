from specpilot.ingest.ecfr import parse_ecfr

LONG = " ".join(["word"] * 200)

XML = f"""<?xml version="1.0"?>
<DIV6 N="M" TYPE="SUBPART">
<HEAD>Subpart M&#x2014;Fall Protection</HEAD>
<AUTH><HED>Authority:</HED><PSPACE>29 U.S.C. 653</PSPACE></AUTH>
<DIV8 N="1926.500" TYPE="SECTION">
<HEAD>&#xA7; 1926.500 Scope, application, and definitions.</HEAD>
<P>(a) <I>Scope and application.</I> (1) This subpart sets forth requirements.</P>
<P>(b) <I>Definitions.</I></P>
<P>Anchorage means a secure point of attachment.</P>
<P>Snaphook means a connector. Snaphooks are generally one of two types:</P>
<P>(1) The locking type {LONG}</P>
<P>(2) The non-locking type {LONG}</P>
<CITA>[59 FR 40730, Aug. 9, 1994]</CITA>
</DIV8>
<DIV8 N="1926.502" TYPE="SECTION">
<HEAD>&#xA7; 1926.502 Fall protection systems criteria and practices.</HEAD>
<P>Employers shall provide and install all fall protection systems.</P>
<P>(a) <I>Personal fall arrest systems.</I> (1) Connectors shall be drop forged. {LONG}</P>
<P>(i) roman sub-paragraph, not the letter i.</P>
<P>(2) Dee-rings and snaphooks shall have a minimum tensile strength. {LONG}</P>
<NOTE><HED>Note:</HED><P>A note inside paragraph (a)(2).</P></NOTE>
<DIV><TABLE><THEAD><TR><TH>Voltage</TH><TH>Distance</TH></TR></THEAD>
<TBODY><TR><TD>Less than 300 volts</TD><TD>3 feet</TD></TR></TBODY></TABLE></DIV>
<P>(b) <I>Positioning device systems.</I> Short paragraph.</P>
</DIV8>
<DIV9 N="Appendix A to Subpart M of Part 1926" TYPE="APPENDIX">
<HEAD>Appendix A to Subpart M of Part 1926&#x2014;Determining Roof Widths</HEAD>
<HD1>(1) Introduction</HD1>
<P>Intro text.</P>
<HD1>(2) Examples</HD1>
<P>Example text.</P>
</DIV9>
</DIV6>
"""


def _by_path(sections):
    return {(s.section_path, s.kind): s for s in sections}


def test_sections_split_at_top_level_letters_with_titles() -> None:
    s = _by_path(parse_ecfr(XML.encode(), "m"))

    assert (
        s[("1926.500(a)", "text")].heading
        == "Scope, application, and definitions: Scope and application"
    )
    assert s[("1926.502", "text")].text.startswith("Employers shall provide")
    assert s[("1926.502(b)", "text")].heading.endswith("Positioning device systems")
    assert not any("59 FR" in x.text for x in s.values())  # CITA is dropped


def test_long_paragraph_splits_at_numbered_subparagraphs() -> None:
    s = _by_path(parse_ecfr(XML.encode(), "m"))

    d1 = s[("1926.502(a)(1)", "text")]
    d2 = s[("1926.502(a)(2)", "text")]
    assert "(i) roman sub-paragraph" in d1.text  # (i) after (a) is roman, so it stays in (a)(1)
    assert "A note inside paragraph (a)(2)" in d2.text
    assert d1.heading.endswith("Personal fall arrest systems")


def test_definition_list_with_inner_numbers_is_not_split() -> None:
    s = _by_path(parse_ecfr(XML.encode(), "m"))

    assert ("1926.500(b)(1)", "text") not in s
    assert "non-locking type" in s[("1926.500(b)", "text")].text


def test_tables_become_table_sections_with_rows() -> None:
    s = _by_path(parse_ecfr(XML.encode(), "m"))

    table = s[("1926.502(a)", "table")]
    assert table.text == "Voltage | Distance\nLess than 300 volts | 3 feet"


def test_appendix_is_split_at_hd_headings() -> None:
    sections = [x for x in parse_ecfr(XML.encode(), "m") if x.section_path.startswith("Appendix")]

    assert [x.section_path for x in sections] == ["Appendix A to Subpart M"] * 2
    assert sections[1].heading.endswith("(2) Examples")
    assert "Example text." in sections[1].text
