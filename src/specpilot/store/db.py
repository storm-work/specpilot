"""Postgres access (psycopg 3, plain SQL) and migrations (Alembic)."""

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config

from specpilot.config import get_settings
from specpilot.ingest.manifest import SourceDocument
from specpilot.ingest.models import Chunk

MIGRATIONS = Path(__file__).parent / "migrations"


def database_url(url: str | None = None) -> str:
    if url:
        return url
    secret = get_settings().database_url
    if secret is None:
        raise RuntimeError("DATABASE_URL is not set (see .env.example)")
    return secret.get_secret_value()


def sqlalchemy_url(url: str | None = None) -> str:
    """Neon gives `postgresql://...`; SQLAlchemy needs the driver named."""
    raw = database_url(url)
    for prefix in ("postgresql://", "postgres://"):
        if raw.startswith(prefix):
            return "postgresql+psycopg://" + raw[len(prefix) :]
    return raw


def connect(url: str | None = None) -> psycopg.Connection:
    """Autocommit connection: each `with conn.transaction():` block is a real transaction.

    (Without autocommit, psycopg opens an implicit transaction on the first query and every
    later `conn.transaction()` becomes a savepoint inside it, so nothing commits until close.)
    """
    return psycopg.connect(database_url(url), connect_timeout=15, autocommit=True)


def migrate(url: str | None = None, revision: str = "head") -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    # ConfigParser interpolation: a literal % in a password must be doubled.
    cfg.set_main_option("sqlalchemy.url", sqlalchemy_url(url).replace("%", "%%"))
    command.upgrade(cfg, revision)


# --- embedding input -------------------------------------------------------------------------


def embed_text(doc_number: str, section_path: str, heading: str, text: str) -> str:
    """What gets embedded: the citation context + the text, so a chunk 'knows' where it is."""
    return f"{doc_number} § {section_path}: {heading}\n{text}"


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"


# --- writes ----------------------------------------------------------------------------------


def upsert_document(conn: psycopg.Connection, doc: SourceDocument, chunk_count: int) -> None:
    conn.execute(
        """
        INSERT INTO documents (key, doc_number, title, source, edition, url, sha256, binding,
                               chunk_count, loaded_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        ON CONFLICT (key) DO UPDATE SET
            doc_number = EXCLUDED.doc_number, title = EXCLUDED.title, source = EXCLUDED.source,
            edition = EXCLUDED.edition, url = EXCLUDED.url, sha256 = EXCLUDED.sha256,
            binding = EXCLUDED.binding, chunk_count = EXCLUDED.chunk_count, loaded_at = now()
        """,
        (
            doc.key, doc.doc_number, doc.title, doc.source, doc.edition, doc.url, doc.sha256,
            doc.binding, chunk_count,
        ),
    )  # fmt: skip


@dataclass(slots=True)
class ReplaceStats:
    upserted: int
    deleted: int


def replace_chunks(
    conn: psycopg.Connection, doc: SourceDocument, chunks: Sequence[Chunk]
) -> ReplaceStats:
    """Make the stored chunks of `doc` equal to `chunks`. Embeddings of unchanged chunks are
    kept (same chunk_id and same content_hash), so a re-load only re-embeds what changed."""
    rows = [
        (
            c.chunk_id, doc.key, c.section_path, c.heading, c.text, c.kind, c.ordinal, c.part,
            c.tokens, c.page_start, c.page_end, c.meta.get("link"),
            content_hash(embed_text(doc.doc_number, c.section_path, c.heading, c.text)),
        )
        for c in chunks
    ]  # fmt: skip
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO chunks (chunk_id, doc_key, section_path, heading, text, kind, ordinal,
                                part, tokens, page_start, page_end, link, content_hash)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (chunk_id) DO UPDATE SET
                doc_key = EXCLUDED.doc_key, section_path = EXCLUDED.section_path,
                heading = EXCLUDED.heading, text = EXCLUDED.text, kind = EXCLUDED.kind,
                ordinal = EXCLUDED.ordinal, part = EXCLUDED.part, tokens = EXCLUDED.tokens,
                page_start = EXCLUDED.page_start, page_end = EXCLUDED.page_end,
                link = EXCLUDED.link, content_hash = EXCLUDED.content_hash
            """,
            rows,
        )
        cur.execute(
            "DELETE FROM chunks WHERE doc_key = %s AND NOT (chunk_id = ANY(%s))",
            (doc.key, [r[0] for r in rows]),
        )
        deleted = cur.rowcount
    return ReplaceStats(len(rows), deleted)


@dataclass(slots=True)
class PendingChunk:
    chunk_id: str
    text: str  # the embedding input
    hash: str
    tokens: int


def pending_embeddings(
    conn: psycopg.Connection, model: str, doc_keys: Iterable[str] | None = None
) -> list[PendingChunk]:
    keys = list(doc_keys) if doc_keys else None
    rows = conn.execute(
        """
        SELECT c.chunk_id, d.doc_number, c.section_path, c.heading, c.text, c.content_hash,
               c.tokens
        FROM chunks c JOIN documents d ON d.key = c.doc_key
        WHERE (c.embedding IS NULL OR c.embedded_hash IS DISTINCT FROM c.content_hash
               OR c.embedding_model IS DISTINCT FROM %s)
          AND (%s::text[] IS NULL OR c.doc_key = ANY(%s::text[]))
        ORDER BY c.doc_key, c.ordinal
        """,
        (model, keys, keys),
    ).fetchall()
    return [
        PendingChunk(cid, embed_text(num, path, heading, text), h, tokens)
        for cid, num, path, heading, text, h, tokens in rows
    ]


def store_embeddings(
    conn: psycopg.Connection,
    model: str,
    items: Sequence[tuple[PendingChunk, Sequence[float]]],
) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            """
            UPDATE chunks SET embedding = %s::vector, embedding_model = %s, embedded_hash = %s
            WHERE chunk_id = %s
            """,
            [(vector_literal(vec), model, p.hash, p.chunk_id) for p, vec in items],
        )
