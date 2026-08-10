from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from money_engine.config import ScannerSettings
from money_engine.cost_engine.calculator import spread_pct
from money_engine.models import MarketObservation


@dataclass(frozen=True)
class RiskAssessment:
    flags: tuple[str, ...]
    filter_reasons: tuple[str, ...]
    confidence_score: int

    @property
    def filtered(self) -> bool:
        return bool(self.filter_reasons)


def assess_risk(spot: MarketObservation, perp: MarketObservation, now: datetime, settings: ScannerSettings, *, insufficient_depth: bool = False, funding_history_sufficient: bool = True, funding_flip_frequency: float | None = None, basis_volatility: float | None = None, exchange_degraded: bool = False) -> RiskAssessment:
    flags: list[str] = []
    filters: list[str] = []
    age = max((now - spot.timestamp).total_seconds(), (now - perp.timestamp).total_seconds())
    if age > settings.stale_after_seconds:
        flags.append("STALE_DATA"); filters.append("data is stale")
    if spot.price is None or spot.price <= 0:
        flags.append("NO_SPOT_MARKET"); filters.append("missing usable spot price")
    if perp.price is None or perp.price <= 0 or perp.funding_rate is None or not perp.funding_interval_hours:
        flags.append("MISSING_PERP_DATA"); filters.append("missing perp price/funding/interval")
    if not spot.mapping_confident or not perp.mapping_confident:
        flags.append("UNCERTAIN_MAPPING"); filters.append("symbol/contract mapping uncertain")
    for label, observation in (("SPOT", spot), ("PERP", perp)):
        spread = spread_pct(observation)
        if spread is None:
            flags.append(f"{label}_SPREAD_ESTIMATED")
        elif spread > settings.max_spread_pct:
            flags.append(f"{label}_SPREAD_TOO_WIDE"); filters.append(f"{label.lower()} spread {spread:.4f}% exceeds limit")
    volume = min(x for x in (spot.volume_24h, perp.volume_24h) if x is not None) if spot.volume_24h is not None or perp.volume_24h is not None else None
    if volume is None:
        flags.append("VOLUME_MISSING")
    elif volume < settings.min_24h_quote_volume:
        flags.append("VOLUME_TOO_LOW"); filters.append(f"24h volume {volume:.0f} below minimum")
    if perp.open_interest is None:
        flags.append("OPEN_INTEREST_MISSING")
    elif perp.open_interest < settings.min_open_interest_usd:
        flags.append("LIQUIDITY_TOO_LOW"); filters.append(f"open interest {perp.open_interest:.0f} below minimum")
    if perp.funding_rate is not None and abs(perp.funding_rate * 100) > settings.max_abs_funding_rate_pct:
        flags.append("EXTREME_FUNDING"); filters.append("funding rate is beyond configured sanity limit")
    if perp.next_funding_time is None:
        flags.append("NEXT_FUNDING_TIME_MISSING")
    else:
        minutes = (perp.next_funding_time - now).total_seconds() / 60
        if 0 <= minutes < settings.min_minutes_before_funding and any(x in flags for x in ("OPEN_INTEREST_MISSING", "VOLUME_MISSING", "SPOT_SPREAD_ESTIMATED", "PERP_SPREAD_ESTIMATED")):
            flags.append("FUNDING_SOON_INSUFFICIENT_DATA"); filters.append("funding settles soon with insufficient data")
    if insufficient_depth:
        flags.append("INSUFFICIENT_DEPTH"); filters.append("configured trade notional cannot be filled from visible depth")
    if not funding_history_sufficient:
        flags.append("FUNDING_HISTORY_INSUFFICIENT")
    if funding_flip_frequency is not None and funding_flip_frequency > 0.30:
        flags.append("UNSTABLE_FUNDING")
    if basis_volatility is not None and basis_volatility > 1.0:
        flags.append("HIGH_BASIS_VOLATILITY")
    if exchange_degraded:
        flags.append("EXCHANGE_DEGRADED"); filters.append("exchange circuit breaker is degraded")
    # Any hard filter must prevent a HIGH (>=80) confidence presentation.
    penalty = 7 * len(flags) + 15 * len(filters)
    confidence = max(0, min(100, 100 - penalty))
    if confidence < settings.min_confidence_score and "LOW_CONFIDENCE" not in flags:
        flags.append("LOW_CONFIDENCE")
    return RiskAssessment(tuple(dict.fromkeys(flags)), tuple(dict.fromkeys(filters)), confidence)
