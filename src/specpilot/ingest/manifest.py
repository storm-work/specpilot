"""The corpus manifest (`corpus/sources.yaml`): what to download and how to cite it."""

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

ECFR_API = "https://www.ecfr.gov/api/versioner/v1/full"


class EcfrRef(BaseModel):
    """A slice of the eCFR, pinned to a date so the download (and its checksum) is reproducible."""

    title: int
    part: str
    subpart: str
    date: date

    def url(self) -> str:
        return (
            f"{ECFR_API}/{self.date.isoformat()}/title-{self.title}.xml"
            f"?part={self.part}&subpart={self.subpart}"
        )


class SourceDocument(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9][a-z0-9\-]*$")
    title: str
    doc_number: str
    # ecfr: downloaded from the eCFR API · pdf: downloaded from `url`
    # wbdg-json: WBDG "Export → JSON" zip, saved by hand as corpus/raw/<key>.json.zip
    source: Literal["ecfr", "pdf", "wbdg-json"]
    edition: str
    licence: str
    url: str | None = None  # pdf: direct download URL · wbdg-json: the page link, for citations
    ecfr: EcfrRef | None = None  # ecfr: which slice
    sha256: str | None = None  # filled in on first download, verified after that
    notes: str | None = None
    # pdf only: true when the file was saved by hand to corpus/raw/<key>.pdf (fetch only verifies)
    saved_by_hand: bool = False
    # false for advisory documents (e.g. UFS: "non-mandatory, For Information Only")
    binding: bool = True

    @model_validator(mode="after")
    def _source_fields(self) -> "SourceDocument":
        if self.source == "pdf" and not (self.url or self.saved_by_hand):
            raise ValueError(f"{self.key}: a pdf source needs `url` (or `saved_by_hand: true`)")
        if self.source == "ecfr" and not self.ecfr:
            raise ValueError(f"{self.key}: an ecfr source needs `ecfr`")
        return self

    @property
    def manual(self) -> bool:
        """Saved by hand into corpus/raw/; fetch only verifies it."""
        return self.source == "wbdg-json" or self.saved_by_hand

    @property
    def download_url(self) -> str:
        if self.source == "ecfr":
            assert self.ecfr is not None
            return self.ecfr.url()
        assert self.url is not None
        return self.url

    @property
    def filename(self) -> str:
        ext = {"ecfr": "xml", "pdf": "pdf", "wbdg-json": "json.zip"}[self.source]
        return f"{self.key}.{ext}"


class Manifest(BaseModel):
    documents: list[SourceDocument]

    @model_validator(mode="after")
    def _unique_keys(self) -> "Manifest":
        keys = [d.key for d in self.documents]
        dupes = {k for k in keys if keys.count(k) > 1}
        if dupes:
            raise ValueError(f"duplicate document keys: {sorted(dupes)}")
        return self

    def get(self, key: str) -> SourceDocument:
        for doc in self.documents:
            if doc.key == key:
                return doc
        raise KeyError(key)


def load_manifest(path: Path) -> Manifest:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return Manifest.model_validate({"documents": data.get("documents") or []})


def record_checksum(path: Path, key: str, sha256: str) -> None:
    """Write `sha256` for one document into the manifest, keeping comments and layout.

    Only fills an empty `sha256:` line of that document; never overwrites a recorded value.
    """
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    in_doc = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("- key:"):
            in_doc = stripped.split(":", 1)[1].strip().strip("\"'") == key
        elif in_doc and stripped.startswith("sha256:"):
            value = stripped.split(":", 1)[1].strip().strip("\"'")
            if value and value not in ("null", "~"):
                raise ValueError(f"{key}: sha256 already recorded")
            indent = line[: len(line) - len(line.lstrip())]
            lines[i] = f"{indent}sha256: {sha256}\n"
            path.write_text("".join(lines), encoding="utf-8")
            return
    raise ValueError(f"{key}: no `sha256:` line found in {path.name}")
