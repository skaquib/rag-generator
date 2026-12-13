"""Per-tenant sliding-window rate limiter.

This is in-process, which is right for one replica. With several replicas, move the counters to
Redis (or enforce limits at the gateway). Nginx in deploy/ also applies a coarse per-IP limit.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, limit_per_minute: int, clock=time.monotonic) -> None:
        self._limit = limit_per_minute
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self._clock()
        window_start = now - 60.0
        with self._lock:
            q = self._hits[key]
            while q and q[0] < window_start:
                q.popleft()
            if len(q) >= self._limit:
                return False
            q.append(now)
            return True
