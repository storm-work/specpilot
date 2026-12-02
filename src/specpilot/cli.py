"""Command line: `uv run specpilot <command>`.

fetch [KEY ...]       download the corpus to corpus/raw/ and verify checksums
parse [KEY ...]       parse + chunk to data/local/chunks.jsonl and print statistics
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

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
