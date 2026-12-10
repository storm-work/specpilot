"""Embedding providers behind one small protocol (Voyage now; Jina or others later).

Changing provider or model means re-embedding: chunks record the model name per vector.
"""

import hashlib
import math
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

import httpx

InputType = Literal["document", "query"]


class Embedder(Protocol):
    model: str
    dimensions: int

    def embed(self, texts: Sequence[str], input_type: InputType) -> list[list[float]]: ...


class EmbeddingError(RuntimeError):
    pass


@dataclass
class EmbedUsage:
    requests: int = 0
    tokens: int = 0
    retries: int = 0


@dataclass
class VoyageEmbedder:
    """Voyage AI REST API (`POST /v1/embeddings`), no SDK needed.

    429/5xx are retried with back-off (Retry-After when given). Accounts without a payment
    method get 3 requests and 10K tokens per minute: set `rpm`/`tpm` and requests are paced
    to stay under them instead of bouncing off 429s.
    """

    api_key: str
    model: str = "voyage-4-lite"
    dimensions: int = 1024
    base_url: str = "https://api.voyageai.com/v1"
    max_retries: int = 8
    timeout: float = 60.0
    client: httpx.Client | None = None
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    rpm: int | None = None  # requests per minute allowed (None = don't pace)
    tpm: int | None = None  # tokens per minute allowed
    usage: EmbedUsage = field(default_factory=EmbedUsage)
    _window: deque[tuple[float, int]] = field(default_factory=deque, repr=False)

    def embed(self, texts: Sequence[str], input_type: InputType) -> list[list[float]]:
        if not texts:
            return []
        body = {
            "input": list(texts),
            "model": self.model,
            "input_type": input_type,
            "output_dimension": self.dimensions,
            "truncation": True,
        }
        client = self.client or httpx.Client(timeout=self.timeout)
        estimate = estimate_voyage_tokens(texts)
        try:
            for attempt in range(self.max_retries + 1):
                self._pace(int(estimate * SAFETY))
                try:
                    r = client.post(
                        f"{self.base_url}/embeddings",
                        json=body,
                        headers={"Authorization": f"Bearer {self.api_key}"},
                    )
                except httpx.TransportError as e:
                    if attempt == self.max_retries:
                        raise EmbeddingError(f"Voyage unreachable: {e}") from e
                    self._backoff(attempt, None)
                    continue
                if r.status_code == 429 or r.status_code >= 500:
                    if attempt == self.max_retries:
                        raise EmbeddingError(
                            f"Voyage {r.status_code} after retries: {r.text[:200]}"
                        )
                    self._backoff(attempt, r.headers.get("retry-after"))
                    continue
                if r.status_code >= 400:
                    # 4xx other than 429: bad key, bad model, too many tokens. Not retryable.
                    raise EmbeddingError(f"Voyage {r.status_code}: {r.text[:300]}")
                data = r.json()
                used = int(data.get("usage", {}).get("total_tokens", 0)) or estimate
                self._window.append((self.clock(), used))
                self.usage.requests += 1
                self.usage.tokens += used
                rows = sorted(data["data"], key=lambda d: d["index"])
                vectors = [row["embedding"] for row in rows]
                if len(vectors) != len(texts) or any(len(v) != self.dimensions for v in vectors):
                    raise EmbeddingError("Voyage returned an unexpected number or size of vectors")
                return vectors
        finally:
            if self.client is None:
                client.close()
        raise EmbeddingError("unreachable")  # pragma: no cover

    def _pace(self, tokens: int) -> None:
        """Wait until one more request of `tokens` fits in the last-60-seconds budget."""
        if not (self.rpm or self.tpm):
            return
        while True:
            now = self.clock()
            while self._window and now - self._window[0][0] >= 60.0:
                self._window.popleft()
            used = sum(t for _, t in self._window)
            over_rpm = self.rpm is not None and len(self._window) >= self.rpm
            over_tpm = self.tpm is not None and self._window and used + tokens > self.tpm
            if not (over_rpm or over_tpm):
                return
            self.sleep(max(0.5, 60.0 - (now - self._window[0][0]) + 0.5))

    def _backoff(self, attempt: int, retry_after: str | None) -> None:
        self.usage.retries += 1
        try:
            wait = float(retry_after) if retry_after else 0.0
        except ValueError:
            wait = 0.0
        self.sleep(max(wait, min(60.0, 2.0 * 2**attempt)))


_PIECE = re.compile(r"[A-Za-z]+|\d{1,3}|[^\sA-Za-z\d]")
# Measured against Voyage's own counts: prose ≈ 1.0-1.1x, dense ALL-CAPS/number tables ≈ 0.7x.
# Under a tokens-per-minute limit, plan with this margin so the worst case still fits.
SAFETY = 1.5


def estimate_voyage_tokens(texts: Sequence[str]) -> int:
    """Tokenizer-like count: words (long ones as several pieces), digit groups of up to 3,
    and each punctuation mark. No network, no tokenizer download."""
    n = 0
    for t in texts:
        for piece in _PIECE.findall(t):
            n += 1 + (len(piece) - 1) // 6 if piece[0].isalpha() else 1
    return n + 1


_TOKEN = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")


@dataclass
class HashingEmbedder:
    """Deterministic bag-of-words vectors for tests and offline runs. No network.

    Texts that share words get similar vectors, which is enough to test ranking code."""

    model: str = "hashing-test"
    dimensions: int = 1024

    def embed(self, texts: Sequence[str], input_type: InputType) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dimensions
            for tok in _TOKEN.findall(text.lower()):
                h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
                vec[h % self.dimensions] += 1.0 if (h >> 63) == 0 else -1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


def batches(
    items: Sequence[object], tokens: Sequence[int], *, max_items: int, max_tokens: int
) -> list[list[int]]:
    """Index groups for batching: at most `max_items` per batch and `max_tokens` per batch
    (estimated). An item larger than `max_tokens` gets a batch of its own."""
    groups: list[list[int]] = []
    current: list[int] = []
    size = 0
    for i, t in enumerate(tokens):
        if current and (len(current) >= max_items or size + t > max_tokens):
            groups.append(current)
            current, size = [], 0
        current.append(i)
        size += t
    if current:
        groups.append(current)
    return groups


class QueryCache:
    """Wraps an embedder and remembers query vectors (LRU), so repeated questions, e.g. the
    UI's example questions, cost no embedding request. Document embeddings pass through.
    Thread-safe: the API shares one instance across requests."""

    def __init__(self, inner: Embedder, size: int = 512) -> None:
        self.inner = inner
        self.size = size
        self.hits = 0
        self._cache: OrderedDict[str, list[float]] = OrderedDict()
        self._lock = threading.Lock()

    @property
    def usage(self) -> EmbedUsage | None:
        return getattr(self.inner, "usage", None)

    def embed(self, texts: Sequence[str], input_type: InputType) -> list[list[float]]:
        if input_type != "query":
            return self.inner.embed(texts, input_type)
        keys = [" ".join(t.lower().split()) for t in texts]
        with self._lock:
            found = {k: self._cache[k] for k in keys if k in self._cache}
            for k in found:
                self._cache.move_to_end(k)
            self.hits += len(found)
        missing = list(dict.fromkeys(k for k in keys if k not in found))
        if missing:
            first = {k: t for k, t in zip(keys, texts, strict=True)}
            vectors = self.inner.embed([first[k] for k in missing], "query")
            with self._lock:
                for k, v in zip(missing, vectors, strict=True):
                    found[k] = self._cache[k] = v
                while len(self._cache) > self.size:
                    self._cache.popitem(last=False)
        return [found[k] for k in keys]


_shared: QueryCache | None = None
_shared_lock = threading.Lock()


def shared_embedder() -> QueryCache:
    """One embedder per process for serving: the query cache and Voyage's per-minute pacing
    then cover all requests together, not each request on its own."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = QueryCache(make_embedder())
        return _shared


def make_embedder() -> Embedder:
    from specpilot.config import get_settings

    s = get_settings()
    if s.voyage_api_key is None:
        raise RuntimeError("VOYAGE_API_KEY is not set (see .env.example)")
    return VoyageEmbedder(
        api_key=s.voyage_api_key.get_secret_value(),
        model=s.embedding_model,
        dimensions=s.embedding_dimensions,
        rpm=s.voyage_rpm,
        tpm=s.voyage_tpm,
    )
