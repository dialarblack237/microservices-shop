"""Per-client token bucket rate limiter."""
from __future__ import annotations

import math
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable


@dataclass
class Decision:
    allowed: bool
    remaining: int
    retry_after: int  # seconds, 0 when allowed


class TokenBucketLimiter:
    def __init__(self, capacity: int, refill_per_second: float,
                 clock: Callable[[], float] = time.monotonic, max_keys: int = 10_000) -> None:
        if capacity < 1 or refill_per_second <= 0:
            raise ValueError("capacity must be >= 1 and refill_per_second > 0")
        self.capacity = capacity
        self.refill = refill_per_second
        self._clock = clock
        self._max_keys = max_keys
        self._buckets: "OrderedDict[str, tuple[float, float]]" = OrderedDict()  # key -> (tokens, last_ts)

    def __len__(self) -> int:
        return len(self._buckets)

    def check(self, key: str) -> Decision:
        now = self._clock()
        tokens, last = self._buckets.get(key, (float(self.capacity), now))
        tokens = min(float(self.capacity), tokens + (now - last) * self.refill)
        if tokens >= 1.0:
            tokens -= 1.0
            decision = Decision(True, int(tokens), 0)
        else:
            decision = Decision(False, 0, max(1, math.ceil((1.0 - tokens) / self.refill)))
        self._buckets[key] = (tokens, now)
        self._buckets.move_to_end(key)
        if len(self._buckets) > self._max_keys:
            self._prune(now)
        return decision

    def _prune(self, now: float) -> None:
        """Drop buckets that have fully refilled (equivalent to unseen clients), then the oldest."""
        for key in [k for k, (t, ts) in self._buckets.items() if t + (now - ts) * self.refill >= self.capacity]:
            del self._buckets[key]
        while len(self._buckets) > self._max_keys:
            self._buckets.popitem(last=False)
