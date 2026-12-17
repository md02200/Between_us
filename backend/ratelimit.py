import time
from collections import deque


class RateLimiter:
    """Sliding-window limiter: at most `max_events` per `window` seconds per key."""

    def __init__(self, max_events: int = 40, window: float = 10.0):
        self.max_events = max_events
        self.window = window
        self._hits: dict[str, deque] = {}

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if len(hits) >= self.max_events:
            return False
        hits.append(now)
        return True

    def forget(self, key: str) -> None:
        self._hits.pop(key, None)
