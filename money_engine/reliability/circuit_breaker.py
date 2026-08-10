from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum


class CircuitState(StrEnum): CLOSED="CLOSED"; OPEN="OPEN"; HALF_OPEN="HALF_OPEN"


@dataclass
class CircuitBreaker:
    failure_threshold: int
    cooldown_seconds: float
    failures: int = 0
    opened_at: float | None = None

    @property
    def state(self) -> CircuitState:
        if self.opened_at is None: return CircuitState.CLOSED
        return CircuitState.HALF_OPEN if time.monotonic()-self.opened_at>=self.cooldown_seconds else CircuitState.OPEN

    def allow_request(self) -> bool: return self.state != CircuitState.OPEN
    def success(self) -> None: self.failures=0; self.opened_at=None
    def failure(self) -> None:
        self.failures+=1
        if self.failures>=self.failure_threshold: self.opened_at=time.monotonic()

