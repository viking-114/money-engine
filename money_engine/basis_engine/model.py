from __future__ import annotations

import statistics
from dataclasses import dataclass


@dataclass(frozen=True)
class BasisStats:
    current_pct: float
    volatility_pct: float
    percentile: float
    expected_convergence_pct: float
    adverse_movement_pct: float
    samples: int


def analyze_basis(history: list[float], current: float) -> BasisStats:
    values = history + ([current] if not history or history[-1] != current else [])
    volatility = statistics.pstdev(values) if len(values) > 1 else 0.0
    percentile = sum(x <= current for x in values) / len(values) * 100
    median = statistics.median(values)
    expected_convergence = current - median
    adverse = max(0.0, current - min(values)) if current >= 0 else max(0.0, max(values) - current)
    return BasisStats(current, volatility, percentile, expected_convergence, adverse, len(values))

