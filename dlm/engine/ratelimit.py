"""Token-bucket speed limiter shared by all connections of a download (or globally)."""
from __future__ import annotations

import asyncio
import time


class RateLimiter:
    def __init__(self, rate: int | None = None):
        self.rate = rate or None  # bytes/sec; None = unlimited
        self._tokens = 0.0
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    def set_rate(self, rate: int | None) -> None:
        self.rate = rate or None

    async def acquire(self, n: int) -> None:
        if not self.rate:
            return
        async with self._lock:
            while True:
                rate = self.rate
                if not rate:
                    return
                now = time.monotonic()
                self._tokens = min(self._tokens + (now - self._last) * rate, rate)  # max 1s burst
                self._last = now
                if self._tokens >= n or n > rate and self._tokens >= rate * 0.99:
                    self._tokens -= n
                    return
                await asyncio.sleep(min((n - self._tokens) / rate, 0.25))


class ChainLimiter:
    """Several limits at once (e.g. queue limit + app-wide limit): data waits for all of them."""

    def __init__(self, *limiters: RateLimiter | None):
        self.limiters = [lim for lim in limiters if lim is not None]

    async def acquire(self, n: int) -> None:
        for lim in self.limiters:
            await lim.acquire(n)
