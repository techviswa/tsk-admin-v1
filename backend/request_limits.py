"""A small in-memory request limiter for the sign-in routes.

It stops one source from flooding the expensive, unauthenticated routes (each sign-in attempt costs a password
hash). The per-account lockout in auth_guard.py is separate and lives in MongoDB; this one only has to be
fast, so it is kept in memory and its size is capped.
"""
import time
from collections import deque


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0, max_keys: int = 20000):
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self.hits: dict[str, deque] = {}

    def retry_after(self, key: str, now: float | None = None) -> int:
        """Records one request for `key`. Returns 0 if it is allowed, otherwise the seconds to wait."""
        now = time.monotonic() if now is None else now
        key = str(key or "unknown")[:80]
        hits = self.hits.get(key)
        if hits is None:
            if len(self.hits) >= self.max_keys:
                self._prune(now)
            hits = self.hits[key] = deque()
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return max(1, int(self.window - (now - hits[0])) + 1)
        hits.append(now)
        return 0

    def _prune(self, now: float) -> None:
        for key in [key for key, hits in self.hits.items() if not hits or now - hits[-1] >= self.window]:
            del self.hits[key]
        if len(self.hits) >= self.max_keys:
            # Still full of active keys (a flood from many addresses): drop the oldest half so memory stays bounded.
            for key in sorted(self.hits, key=lambda item: self.hits[item][-1])[: self.max_keys // 2]:
                del self.hits[key]
