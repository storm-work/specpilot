"""Initial schema: documents, chunks (full-text + vector), requests log.

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

EMBEDDING_DIMS = 1024  # voyage-4-lite default; a new model with other dims = new migration


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.execute(
        """
        CREATE TABLE documents (
            key          text PRIMARY KEY,
            doc_number   text NOT NULL,
            title        text NOT NULL,
            source       text NOT NULL,
            edition      text NOT NULL,
            url          text,
            sha256       text,
            binding      boolean NOT NULL DEFAULT true,
            chunk_count  integer NOT NULL DEFAULT 0,
            loaded_at    timestamptz NOT NULL DEFAULT now()
        )
        """
    )

    # tsv: heading weighted above body text. The generated column keeps it in sync on upsert.
    op.execute(
        f"""
        CREATE TABLE chunks (
            chunk_id        text PRIMARY KEY,
            doc_key         text NOT NULL REFERENCES documents(key) ON DELETE CASCADE,
            section_path    text NOT NULL,
            heading         text NOT NULL,
            text            text NOT NULL,
            kind            text NOT NULL CHECK (kind IN ('text', 'table')),
            ordinal         integer NOT NULL,
            part            integer NOT NULL DEFAULT 1,
            tokens          integer NOT NULL,
            page_start      integer,
            page_end        integer,
            link            text,
            content_hash    text NOT NULL,
            embedding       vector({EMBEDDING_DIMS}),
            embedding_model text,
            embedded_hash   text,
            tsv tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english', coalesce(heading, '')), 'A') ||
                setweight(to_tsvector('english', coalesce(text, '')), 'B')
            ) STORED
        )
        """
    )
    op.execute("CREATE INDEX chunks_doc_ordinal ON chunks (doc_key, ordinal)")
    op.execute("CREATE INDEX chunks_section_path ON chunks (lower(section_path))")
    op.execute("CREATE INDEX chunks_tsv ON chunks USING gin (tsv)")
    op.execute("CREATE INDEX chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops)")

    # One row per answered question (filled from M2): cost, latency, tool trace.
    op.execute(
        """
        CREATE TABLE requests (
            id                 bigserial PRIMARY KEY,
            created_at         timestamptz NOT NULL DEFAULT now(),
            question_hash      text NOT NULL,
            model              text,
            prompt_tokens      integer,
            completion_tokens  integer,
            embed_tokens       integer,
            est_cost_usd       numeric(10, 6),
            latency_ms         integer,
            retrieval_ms       integer,
            llm_ms             integer,
            tool_calls         jsonb,
            status             text NOT NULL
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS requests")
    op.execute("DROP TABLE IF EXISTS chunks")
    op.execute("DROP TABLE IF EXISTS documents")
