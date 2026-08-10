from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from money_engine.cost_engine.calculator import funding_apr


@dataclass(frozen=True)
class FundingForecast:
    current_rate: float
    trailing_median: float
    trailing_mean: float
    ema_rate: float
    volatility: float
    sign_persistence: float
    positive_persistence: float
    negative_persistence: float
    flip_frequency: float
    posterior_flip_probability: float
    expected_favorable_duration_days: float
    current_apr: float
    historical_apr: float
    expected_apr: float
    conservative_apr: float
    samples: int
    sufficient_history: bool

    def favorable_probability(self, horizon_days: int, interval_hours: float) -> float:
        if horizon_days <= 0 or interval_hours <= 0:
            raise ValueError("horizon and interval must be positive")
        periods=max(1.0,horizon_days*24.0/interval_hours)
        starting=max(0.0,min(1.0,self.positive_persistence))
        return max(0.0,min(1.0,starting*((1.0-self.posterior_flip_probability)**periods)))


def forecast_funding(rates: list[float], current_rate: float, interval_hours: float, *, alpha: float = 0.3, volatility_multiplier: float = 1.0, min_samples: int = 12) -> FundingForecast:
    if not 0 < alpha <= 1: raise ValueError("EMA alpha must be in (0, 1]")
    values = [float(x) for x in rates] + ([current_rate] if not rates or rates[-1] != current_rate else [])
    mean = statistics.fmean(values); median = statistics.median(values)
    ema = values[0]
    for value in values[1:]: ema = alpha * value + (1 - alpha) * ema
    vol = statistics.pstdev(values) if len(values) > 1 else 0.0
    current_sign = 1 if current_rate > 0 else -1 if current_rate < 0 else 0
    persistence = sum((1 if x > 0 else -1 if x < 0 else 0) == current_sign for x in values) / len(values)
    positive_persistence = sum(x > 0 for x in values) / len(values)
    negative_persistence = sum(x < 0 for x in values) / len(values)
    flips = sum(1 for a, b in zip(values, values[1:]) if a * b < 0)
    flip_frequency = flips / max(1, len(values) - 1)
    # Beta(1,1) smoothing prevents a short no-flip sample from implying permanent carry.
    posterior_flip_probability=(flips+1)/(max(0,len(values)-1)+2)
    expected_favorable_duration_days=interval_hours/posterior_flip_probability/24.0
    expected_rate = 0.5 * ema + 0.3 * median + 0.2 * current_rate
    conservative_rate = expected_rate - volatility_multiplier * vol if current_rate >= 0 else expected_rate + volatility_multiplier * vol
    if current_rate >= 0: conservative_rate = max(0.0, min(current_rate, conservative_rate))
    current_apr = funding_apr(current_rate, interval_hours)
    return FundingForecast(current_rate, median, mean, ema, vol, persistence, positive_persistence,negative_persistence,flip_frequency,posterior_flip_probability,expected_favorable_duration_days,current_apr,
        funding_apr(mean, interval_hours), funding_apr(expected_rate, interval_hours), funding_apr(conservative_rate, interval_hours), len(values), len(values) >= min_samples)
