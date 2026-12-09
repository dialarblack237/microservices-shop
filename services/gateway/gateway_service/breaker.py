"""A small circuit breaker (closed -> open -> half-open -> closed)."""
from __future__ import annotations

import time
from typing import Callable

CLOSED = "closed"
OPEN = "open"
HALF_OPEN = "half_open"


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        failure_threshold: int = 5,
        reset_timeout: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
        on_state_change: Callable[[str, str], None] | None = None,
    ) -> None:
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_timeout = reset_timeout
        self._clock = clock
        self._on_change = on_state_change
        self.state = CLOSED
        self.failures = 0
        self._opened_at = 0.0
        self._trial_started_at: float | None = None

    def _set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            if self._on_change:
                self._on_change(self.name, state)

    def allow(self) -> bool:
        """May a request go to the upstream right now? In half-open only one trial request is let through."""
        now = self._clock()
        if self.state == CLOSED:
            return True
        if self.state == OPEN:
            if now - self._opened_at < self.reset_timeout:
                return False
            self._set(HALF_OPEN)
            self._trial_started_at = None
        # half-open: one trial at a time; a trial that never reported back expires after reset_timeout
        if self._trial_started_at is None or now - self._trial_started_at >= self.reset_timeout:
            self._trial_started_at = now
            return True
        return False

    def record_success(self) -> None:
        self.failures = 0
        self._trial_started_at = None
        self._set(CLOSED)

    def record_failure(self) -> None:
        self._trial_started_at = None
        if self.state == HALF_OPEN:
            self._trip()
            return
        self.failures += 1
        if self.state == CLOSED and self.failures >= self.failure_threshold:
            self._trip()

    def _trip(self) -> None:
        self._opened_at = self._clock()
        self._set(OPEN)

    def retry_after(self) -> int:
        if self.state != OPEN:
            return 1
        remaining = self.reset_timeout - (self._clock() - self._opened_at)
        return max(1, int(remaining + 0.999))
