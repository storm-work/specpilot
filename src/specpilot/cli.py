"""Command line: `uv run specpilot <command>`.

fetch [KEY ...]       download the corpus to corpus/raw/ and verify checksums
parse [KEY ...]       parse + chunk to data/local/chunks.jsonl and print statistics
migrate               apply database migrations (DATABASE_URL)
load [KEY ...]        parse + upsert into Postgres, then embed new/changed chunks
search "QUESTION"     hybrid search from the command line (--mode, -k, --doc)
ask "QUESTION"        agent answer with citations (--trace, --json, --no-log)
"""

import argparse
import json
import sys
from pathlib import Path

from specpilot.ingest.fetch import ChecksumMismatchError, fetch_document, make_client
from specpilot.ingest.manifest import Manifest, SourceDocument, load_manifest, record_checksum
from specpilot.ingest.pipeline import chunk_document

ROOT = Path.cwd()
MANIFEST = ROOT / "corpus" / "sources.yaml"
RAW_DIR = ROOT / "corpus" / "raw"
OUT_DIR = ROOT / "data" / "local"


def _select(manifest: Manifest, keys: list[str]) -> list[SourceDocument]:
    return [manifest.get(k) for k in keys] if keys else manifest.documents


def cmd_fetch(args: argparse.Namespace) -> int:
    manifest = load_manifest(MANIFEST)
    failed = 0
    with make_client() as client:
        for doc in _select(manifest, args.keys):
            try:
                result = fetch_document(doc, RAW_DIR, client, force=args.force)
            except (ChecksumMismatchError, RuntimeError, OSError) as e:
                print(f"  FAIL  {doc.key}: {e}", file=sys.stderr)
                failed += 1
                continue
            if result.status == "new-checksum":
                record_checksum(MANIFEST, doc.key, result.sha256)
            size_kb = result.path.stat().st_size // 1024
            print(f"  {result.status:<12} {doc.key:<24} {size_kb:>6} KB  {result.sha256[:12]}")
    return 1 if failed else 0


def cmd_parse(args: argparse.Namespace) -> int:
    manifest = load_manifest(MANIFEST)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / "chunks.jsonl"
    total = 0
    with out.open("w", encoding="utf-8") as f:
        for doc in _select(manifest, args.keys):
            chunks = chunk_document(doc, RAW_DIR)
            for c in chunks:
                f.write(json.dumps(c.to_dict(), ensure_ascii=False) + "\n")
            tokens = [c.tokens for c in chunks]
            tables = sum(c.kind == "table" for c in chunks)
            sections = len({c.section_path for c in chunks})
            print(
                f"  {doc.key:<24} {len(chunks):>5} chunks  {sections:>4} sections  "
                f"{tables:>3} tables  tokens avg {sum(tokens) // max(1, len(tokens)):>4} "
                f"max {max(tokens, default=0):>4}"
            )
            total += len(chunks)
    print(f"  {total} chunks -> {out.relative_to(ROOT)}")
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    from specpilot.store.db import migrate

    migrate()
    print("  migrations applied")
    return 0


def cmd_load(args: argparse.Namespace) -> int:
    from specpilot.ingest.load import embed_pending, load_documents
    from specpilot.providers.embeddings import make_embedder
    from specpilot.store.db import connect

    manifest = load_manifest(MANIFEST)
    docs = _select(manifest, args.keys)
    with connect() as conn:
        stats = load_documents(conn, docs, RAW_DIR, prune=not args.keys)
        if not args.no_embed:
            embedder = make_embedder()
            embed_pending(conn, embedder, doc_keys=args.keys or None, stats=stats)
            usage = getattr(embedder, "usage", None)
            if usage:
                print(
                    f"  embed usage: {usage.requests} requests, {usage.tokens} tokens, "
                    f"{usage.retries} retries"
                )
    print(f"  done: {stats.documents} documents, {stats.chunks} chunks, {stats.embedded} embedded")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    from specpilot.providers.embeddings import make_embedder
    from specpilot.retrieval.hybrid import search
    from specpilot.store.db import connect

    embedder = None if args.mode == "keyword" else make_embedder()
    with connect() as conn:
        result = search(
            conn, embedder, args.question, k=args.k, mode=args.mode, doc_keys=args.doc or None
        )
    for i, h in enumerate(result.hits, start=1):
        ranks = " ".join(f"{k}#{v}" for k, v in h.ranks.items())
        flag = "" if h.binding else "  [advisory]"
        print(f"{i:>2}. {h.citation}{flag}  ({h.score:.4f}; {ranks})")
        print(f"    {h.heading[:100]}")
        print(f"    {' '.join(h.text.split())[:160]}")
    timings = ", ".join(f"{k} {v:.0f}" for k, v in result.timings_ms.items())
    print(f"  [{timings}]" + (f"  refs: {result.refs}" if result.refs else ""))
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    from specpilot.agent.guard import QuestionError
    from specpilot.agent.loop import ask
    from specpilot.store.db import connect

    try:
        with connect() as conn:
            answer = ask(args.question, conn=conn, log=not args.no_log)
    except QuestionError as e:
        print(f"  {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(answer.to_dict(), indent=1, ensure_ascii=False))
        return 0 if answer.status not in ("busy", "error") else 1
    if args.trace:
        for step in answer.trace:
            mark = "ok " if step.ok else "ERR"
            got = f" -> {', '.join(step.sources)}" if step.sources else ""
            print(f"  [{mark}] {step.tool}({step.arguments}){got}  {step.ms:.0f} ms")
        print()
    if answer.error:
        print(f"  {answer.status}: {answer.error}", file=sys.stderr)
        return 1
    print(answer.text)
    print()
    for c in answer.citations:
        flag = "" if c.binding else "  [advisory]"
        print(f"  [{c.label}] {c.citation}{flag}  {c.link or ''}")
    u = answer.usage
    extra = f"; dropped {answer.dropped_citations}" if answer.dropped_citations else ""
    extra += f"; guard removed text in {len(answer.flagged)} source(s)" if answer.flagged else ""
    print(
        f"  status {answer.status} · {u.rounds} rounds · {u.prompt_tokens}+{u.completion_tokens} "
        f"tokens · {u.latency_ms / 1000:.1f} s (llm {u.llm_ms / 1000:.1f}, retrieval "
        f"{u.retrieval_ms / 1000:.1f}) · {', '.join(u.models)}{extra}"
    )
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from specpilot import mcp_server

    mcp_server.main(http=args.http, host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    # Windows consoles default to cp1252; document text contains §, —, ×.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="specpilot")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("fetch", help="download the corpus and verify checksums")
    p.add_argument("keys", nargs="*", help="document keys (default: all)")
    p.add_argument("--force", action="store_true", help="download even if cached")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("parse", help="parse + chunk to data/local/chunks.jsonl")
    p.add_argument("keys", nargs="*", help="document keys (default: all)")
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("migrate", help="apply database migrations")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("load", help="load chunks into Postgres and embed them")
    p.add_argument("keys", nargs="*", help="document keys (default: all, and prune others)")
    p.add_argument("--no-embed", action="store_true", help="skip the embedding step")
    p.set_defaults(func=cmd_load)

    p = sub.add_parser("search", help="hybrid search")
    p.add_argument("question")
    p.add_argument("-k", type=int, default=5)
    p.add_argument("--mode", choices=["hybrid", "keyword", "vector"], default="hybrid")
    p.add_argument("--doc", action="append", help="restrict to a document key (repeatable)")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("ask", help="answer a question with the agent (citations, trace)")
    p.add_argument("question")
    p.add_argument("--trace", action="store_true", help="show the tool calls")
    p.add_argument("--json", action="store_true", help="print the full answer as JSON")
    p.add_argument("--no-log", action="store_true", help="don't write to the requests table")
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("mcp", help="run the MCP server (stdio, or --http for streamable HTTP)")
    p.add_argument("--http", action="store_true", help="streamable HTTP at /mcp instead of stdio")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8001)
    p.set_defaults(func=cmd_mcp)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
