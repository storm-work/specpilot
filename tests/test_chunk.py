import itertools

from specpilot.ingest.chunk import chunk_sections, estimate_tokens
from specpilot.ingest.models import Section


def _para(n: int, words: int = 60) -> str:
    return f"(p{n}) " + " ".join(["text"] * words)


def test_short_section_is_one_chunk() -> None:
    chunks = chunk_sections([Section("d", "1-1", "Purpose", "Short text.")])

    assert len(chunks) == 1
    assert chunks[0].chunk_id == "d:1-1:text"
    assert chunks[0].part == 1


def test_long_section_splits_at_lines_with_overlap_and_keeps_citation() -> None:
    text = "\n".join(_para(i) for i in range(12))  # ~950 tokens
    chunks = chunk_sections([Section("d", "3-4.2", "Design", text)], max_tokens=300)

    assert len(chunks) > 2
    assert all(c.section_path == "3-4.2" and c.heading == "Design" for c in chunks)
    assert all(c.tokens <= 300 for c in chunks)
    assert [c.part for c in chunks] == list(range(1, len(chunks) + 1))
    # overlap: each part starts with the last paragraph of the previous part
    for prev, nxt in itertools.pairwise(chunks):
        assert nxt.text.splitlines()[0] == prev.text.splitlines()[-1]


def test_single_huge_line_is_cut_by_words() -> None:
    chunks = chunk_sections([Section("d", "A-1", "Refs", " ".join(["w"] * 1000))], max_tokens=200)

    assert len(chunks) >= 5
    assert all(c.tokens <= 200 for c in chunks)


def test_tables_are_kept_whole_up_to_twice_the_limit() -> None:
    rows = "\n".join(f"row {i} | value {i}" for i in range(40))  # ~210 tokens
    assert estimate_tokens(rows) > 150

    chunks = chunk_sections(
        [Section("d", "1926.757(c)", "Joists", rows, kind="table")], max_tokens=150
    )

    assert len(chunks) == 1
    assert chunks[0].kind == "table"


def test_repeated_paths_get_unique_ids_and_ordinals_run_through() -> None:
    sections = [
        Section("d", "Appendix A", "Intro", "one"),
        Section("d", "Appendix A", "Examples", "two"),
        Section("d", "1-1", "Purpose", "three"),
    ]
    chunks = chunk_sections(sections)

    assert [c.chunk_id for c in chunks] == [
        "d:Appendix A:text",
        "d:Appendix A#2:text",
        "d:1-1:text",
    ]
    assert [c.ordinal for c in chunks] == [0, 1, 2]
