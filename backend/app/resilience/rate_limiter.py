import asyncio
from dataclasses import dataclass
import time


@dataclass
class _Bucket:
    tokens: float
    last_refill: float


class DomainRateLimiter:
    """Per-domain Token Bucket rate limiter to avoid triggering upstream 429s."""

    def __init__(self, capacity: float = 4.0, refill_per_sec: float = 1.5) -> None:
        self.capacity = capacity
        self.refill_per_sec = refill_per_sec
        self._buckets: dict[str, _Bucket] = {}
        self._lock = asyncio.Lock()

    async def try_acquire(self, domain: str) -> tuple[bool, float]:
        """
        Attempt to consume 1 token for `domain`.
        Returns (allowed, retry_after_seconds).
        """
        async with self._lock:
            now = time.monotonic()
            bucket = self._buckets.get(domain)
            if bucket is None:
                bucket = _Bucket(tokens=self.capacity, last_refill=now)
                self._buckets[domain] = bucket

            elapsed = max(0.0, now - bucket.last_refill)
            bucket.tokens = min(self.capacity, bucket.tokens + elapsed * self.refill_per_sec)
            bucket.last_refill = now

            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return True, 0.0

            deficit = 1.0 - bucket.tokens
            wait_sec = deficit / max(self.refill_per_sec, 0.01)
            return False, wait_sec
