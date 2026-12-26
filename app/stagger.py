"""Spacing out yt-dlp lookups.

YouTube is much friendlier when video lookups do not arrive in a burst. A
:class:`StaggerGate` hands out start times that are a random number of seconds
apart while letting the extractions themselves run concurrently.
"""

from __future__ import annotations

import asyncio
import random
import time
from typing import Awaitable, Callable

Sleeper = Callable[[float], Awaitable[None]]


class StaggerGate:
    """Serialise the *start* of lookups with a random delay between them."""

    def __init__(
        self,
        min_seconds: float,
        max_seconds: float,
        *,
        sleeper: Sleeper = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        random_source: Callable[[float, float], float] = random.uniform,
    ) -> None:
        low, high = sorted((max(0.0, float(min_seconds)), max(0.0, float(max_seconds))))
        self._min = low
        self._max = high
        self._sleep = sleeper
        self._clock = clock
        self._random = random_source
        self._lock = asyncio.Lock()
        self._next_at: float | None = None

    @property
    def enabled(self) -> bool:
        return self._max > 0

    @property
    def bounds(self) -> tuple[float, float]:
        return self._min, self._max

    async def wait(self) -> float:
        """Block until this lookup may start and return the seconds waited."""
        if not self.enabled:
            return 0.0

        async with self._lock:
            now = self._clock()
            # The very first lookup starts immediately, later ones are spaced out.
            start = now if self._next_at is None else max(now, self._next_at)
            delay = start - now
            self._next_at = start + self._random(self._min, self._max)
            if delay > 0:
                await self._sleep(delay)
            return delay
