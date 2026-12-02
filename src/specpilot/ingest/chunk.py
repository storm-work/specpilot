"""Turn parser Sections into retrievable Chunks of bounded size.

Sections are kept whole when they fit. Longer ones are cut at paragraph (line) boundaries
into parts of at most `max_tokens`, with the last paragraph of a part repeated at the start
of the next one (`overlap`) so a requirement split across the cut stays findable. Every part
keeps the section's path and heading, so its citation is still exact.
"""

from collections.abc import Iterable

from specpilot.ingest.models import Chunk, Section

DEFAULT_MAX_TOKENS = 450


def estimate_tokens(text: str) -> int:
    """Cheap, provider-neutral estimate (~1.3 tokens per English word)."""
    return max(1, round(len(text.split()) * 1.3))


def _split_long_line(line: str, max_tokens: int) -> list[str]:
    words = line.split()
    step = max(1, int(max_tokens / 1.3))
    return [" ".join(words[i : i + step]) for i in range(0, len(words), step)]


def _parts(text: str, max_tokens: int, overlap: bool) -> list[str]:
    lines: list[str] = []
    for line in (ln.strip() for ln in text.splitlines()):
        if not line:
            continue
        lines.extend(
            _split_long_line(line, max_tokens) if estimate_tokens(line) > max_tokens else [line]
        )

    parts: list[list[str]] = [[]]
    size = 0
    for line in lines:
        t = estimate_tokens(line)
        if parts[-1] and size + t > max_tokens:
            carry = parts[-1][-1:] if overlap else []
            if carry and estimate_tokens(carry[0]) + t > max_tokens:
                carry = []
            parts.append(list(carry))
            size = sum(estimate_tokens(c) for c in carry)
        parts[-1].append(line)
        size += t
    return ["\n".join(p) for p in parts if p]


def chunk_sections(
    sections: Iterable[Section],
    *,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    overlap: bool = True,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    ordinal = 0
    for s in sections:
        # Tables are kept whole up to 2x the limit; splitting rows loses the header.
        limit = max_tokens * 2 if s.kind == "table" else max_tokens
        texts = (
            [s.text] if estimate_tokens(s.text) <= limit else _parts(s.text, max_tokens, overlap)
        )
        for part, text in enumerate(texts, start=1):
            chunks.append(
                Chunk(
                    doc_key=s.doc_key,
                    section_path=s.section_path,
                    heading=s.heading,
                    text=text,
                    kind=s.kind,
                    ordinal=ordinal,
                    part=part,
                    tokens=estimate_tokens(text),
                    page_start=s.page_start,
                    page_end=s.page_end,
                    meta={"anchor": s.anchor} if s.anchor else {},
                )
            )
            ordinal += 1
    return _dedupe_ids(chunks)


def _dedupe_ids(chunks: list[Chunk]) -> list[Chunk]:
    """A path can appear twice (e.g. an appendix split at two headings). Number the repeats
    so every chunk_id stays unique: later occurrences continue the part numbering."""
    last_part: dict[tuple[str, str, str], int] = {}
    for c in chunks:
        key = (c.doc_key, c.section_path, c.kind)
        if key in last_part and c.part <= last_part[key]:
            c.part = last_part[key] + 1
        last_part[key] = c.part
    return chunks
