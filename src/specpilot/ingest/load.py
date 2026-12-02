"""Load chunks into Postgres and embed the ones that are new or changed."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg

from specpilot.ingest.manifest import SourceDocument
from specpilot.ingest.pipeline import chunk_document
from specpilot.providers.embeddings import SAFETY, Embedder, batches, estimate_voyage_tokens
from specpilot.store.db import pending_embeddings, replace_chunks, store_embeddings, upsert_document

BATCH_ITEMS = 64
BATCH_TOKENS = 20_000  # per request; with a tokens-per-minute limit: 80% of that limit

Report = Callable[[str], None]


@dataclass(slots=True)
class LoadStats:
    documents: int = 0
    chunks: int = 0
    deleted: int = 0
    embedded: int = 0
    embed_batches: int = 0


def load_documents(
    conn: psycopg.Connection,
    docs: Sequence[SourceDocument],
    raw_dir: Path,
    *,
    prune: bool = False,
    report: Report = print,
) -> LoadStats:
    """Upsert documents and their chunks (one transaction per document).

    `prune` removes documents that are no longer in `docs` (use only when loading them all)."""
    stats = LoadStats()
    for doc in docs:
        chunks = chunk_document(doc, raw_dir)
        with conn.transaction():
            upsert_document(conn, doc, len(chunks))
            r = replace_chunks(conn, doc, chunks)
        stats.documents += 1
        stats.chunks += r.upserted
        stats.deleted += r.deleted
        report(f"  loaded   {doc.key:<24} {r.upserted:>5} chunks ({r.deleted} removed)")
    if prune:
        keys = [d.key for d in docs]
        with conn.transaction():
            cur = conn.execute("DELETE FROM documents WHERE NOT (key = ANY(%s))", (keys,))
        if cur.rowcount:
            report(f"  pruned   {cur.rowcount} document(s) no longer in the manifest")
    return stats


def embed_pending(
    conn: psycopg.Connection,
    embedder: Embedder,
    *,
    doc_keys: Sequence[str] | None = None,
    stats: LoadStats | None = None,
    report: Report = print,
) -> LoadStats:
    stats = stats or LoadStats()
    pending = pending_embeddings(conn, embedder.model, doc_keys)
    if not pending:
        report("  embeddings up to date")
        return stats
    tpm = getattr(embedder, "tpm", None)
    max_tokens = int(tpm * 0.8 / SAFETY) if tpm else BATCH_TOKENS
    sizes = [estimate_voyage_tokens([p.text]) for p in pending]
    groups = batches(pending, sizes, max_items=BATCH_ITEMS, max_tokens=max_tokens)
    report(f"  embedding {len(pending)} chunks in {len(groups)} batches with {embedder.model}")
    for n, idx in enumerate(groups, start=1):
        items = [pending[i] for i in idx]
        vectors = embedder.embed([p.text for p in items], "document")
        with conn.transaction():  # commit per batch: an interrupted run keeps its progress
            store_embeddings(conn, embedder.model, list(zip(items, vectors, strict=True)))
        stats.embedded += len(items)
        stats.embed_batches += 1
        if n % 5 == 0 or n == len(groups):
            report(f"    batch {n}/{len(groups)}  ({stats.embedded}/{len(pending)} chunks)")
    return stats
