"""Rate limits for the public demo: per client and for the whole service.

The free AI quotas (Groq tokens per day, Voyage requests per minute) are shared by every
visitor, so besides a per-client limit there is a global daily cap. In memory: one Render
instance, and a restart resetting the windows is acceptable for a demo.
"""

import hmac
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Rule:
    limit: int
    window_s: float
    scope: str  # "client" (one bucket per key) or "global" (one bucket for everyone)


class RateLimited(Exception):
    def __init__(self, retry_after: float, scope: str) -> None:
        super().__init__(f"rate limited ({scope}); retry in {retry_after:.0f} s")
        self.retry_after = retry_after
        self.scope = scope


class RateLimiter:
    """Sliding windows. `hit(key)` records a request or raises `RateLimited` without
    recording it, so rejected requests don't extend the wait."""

    def __init__(self, rules: list[Rule], clock: Callable[[], float] = time.monotonic) -> None:
        self.rules = [r for r in rules if r.limit > 0]
        self.clock = clock
        self._hits: dict[tuple[int, str], deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> None:
        now = self.clock()
        with self._lock:
            buckets = []
            for i, rule in enumerate(self.rules):
                bucket_key = (i, key if rule.scope == "client" else "*")
                q = self._hits.setdefault(bucket_key, deque())
                while q and q[0] <= now - rule.window_s:
                    q.popleft()
                if len(q) >= rule.limit:
                    raise RateLimited(q[0] + rule.window_s - now, rule.scope)
                buckets.append(q)
            for q in buckets:
                q.append(now)
            self._forget_idle(now)

    def _forget_idle(self, now: float) -> None:
        """Drop empty or expired client buckets so memory doesn't grow with visitors."""
        if len(self._hits) < 10_000:
            return
        longest = max((r.window_s for r in self.rules), default=0)
        for k in [k for k, q in self._hits.items() if not q or q[-1] <= now - longest]:
            del self._hits[k]


def client_key(headers: dict[str, str], peer: str | None, *, ui_token: str | None) -> str:
    """Who is asking. The Streamlit UI calls the API from its own server, so it passes the
    visitor's address in `X-SpecPilot-Client`; that header counts only with the shared
    `X-SpecPilot-Token`. Otherwise: the last `X-Forwarded-For` hop (the one Render's proxy
    added; earlier hops are whatever the client sent), else the socket peer."""
    h = {k.lower(): v for k, v in headers.items()}
    sent = h.get("x-specpilot-token", "")
    if (
        ui_token
        and hmac.compare_digest(sent.encode(), ui_token.encode())
        and h.get("x-specpilot-client")
    ):
        return "ui:" + h["x-specpilot-client"].strip()[:64]
    forwarded = [p.strip() for p in h.get("x-forwarded-for", "").split(",") if p.strip()]
    if forwarded:
        return forwarded[-1][:64]
    return peer or "unknown"
