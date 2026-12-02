"""Download the corpus to `corpus/raw/` (git-ignored) and verify each file's checksum."""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx

from specpilot.ingest.manifest import SourceDocument

USER_AGENT = "corpus-fetcher/0.1 (python-httpx)"

Status = Literal["downloaded", "cached", "new-checksum", "verified"]


class ChecksumMismatchError(RuntimeError):
    pass


@dataclass(slots=True)
class FetchResult:
    doc: SourceDocument
    path: Path
    sha256: str
    status: Status


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch_document(
    doc: SourceDocument, raw_dir: Path, client: httpx.Client, *, force: bool = False
) -> FetchResult:
    """Download one document unless a file with the recorded checksum is already there.

    A checksum mismatch is an error: the source changed (new edition) and the manifest,
    evals and citations must be reviewed before the new file is used.
    """
    raw_dir.mkdir(parents=True, exist_ok=True)
    target = raw_dir / doc.filename
    if doc.manual:
        return _verify_manual(doc, target)

    if target.exists() and not force and doc.sha256 and sha256_of(target) == doc.sha256:
        return FetchResult(doc, target, doc.sha256, "cached")

    # eCFR's full-text endpoint refuses uncompressed responses; httpx sends Accept-Encoding.
    response = client.get(doc.download_url)
    response.raise_for_status()
    _check_content(doc, response)

    tmp = target.with_suffix(target.suffix + ".part")
    tmp.write_bytes(response.content)
    digest = sha256_of(tmp)
    if doc.sha256 and digest != doc.sha256:
        tmp.unlink()
        raise ChecksumMismatchError(
            f"{doc.key}: sha256 {digest[:12]}… does not match the manifest "
            f"({doc.sha256[:12]}…). The source has changed; review the edition first."
        )
    tmp.replace(target)
    return FetchResult(doc, target, digest, "downloaded" if doc.sha256 else "new-checksum")


def _verify_manual(doc: SourceDocument, target: Path) -> FetchResult:
    if not target.exists():
        raise FileNotFoundError(
            f"{doc.key}: save the file by hand as corpus/raw/{doc.filename} (see sources.yaml)"
        )
    digest = sha256_of(target)
    if doc.sha256 and digest != doc.sha256:
        raise ChecksumMismatchError(
            f"{doc.key}: the saved export's sha256 {digest[:12]}… does not match the manifest "
            f"({doc.sha256[:12]}…). A new version? Review edition and evals first."
        )
    return FetchResult(doc, target, digest, "verified" if doc.sha256 else "new-checksum")


def _check_content(doc: SourceDocument, response: httpx.Response) -> None:
    body = response.content[:512].lstrip()
    if doc.source == "pdf" and not body.startswith(b"%PDF"):
        raise RuntimeError(
            f"{doc.key}: expected a PDF but got {response.headers.get('content-type')!r}. "
            "Check that `url` is the direct file link, not the web page."
        )
    if doc.source == "ecfr" and not body.startswith(b"<"):
        raise RuntimeError(f"{doc.key}: expected XML from eCFR")


def make_client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
        timeout=httpx.Timeout(60.0, connect=15.0),
    )
