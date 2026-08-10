from __future__ import annotations

from dataclasses import dataclass

from money_engine.config import CostSettings
from money_engine.models import MarketObservation

HOURS_PER_YEAR = 365.0 * 24.0


@dataclass(frozen=True)
class CostEstimate:
    total_pct: float
    breakdown: dict[str, float]
    is_estimate: bool = True


def funding_apr(funding_rate: float, interval_hours: float) -> float:
    """Simple annualized funding return in percent (no compounding)."""
    if interval_hours <= 0:
        raise ValueError("funding interval must be positive")
    return funding_rate * (HOURS_PER_YEAR / interval_hours) * 100.0


def basis_pct(spot_price: float, perp_price: float) -> float:
    if spot_price <= 0:
        raise ValueError("spot price must be positive")
    return (perp_price / spot_price - 1.0) * 100.0


def spread_pct(observation: MarketObservation) -> float | None:
    if not observation.bid or not observation.ask or observation.bid <= 0 or observation.ask < observation.bid:
        return None
    return (observation.ask - observation.bid) / ((observation.ask + observation.bid) / 2) * 100.0


def calculate_costs(spot: MarketObservation, perp: MarketObservation, basis: float, settings: CostSettings, *, slippage_pct: float | None = None) -> CostEstimate:
    spot_fees = settings.exchanges[spot.exchange]
    perp_fees = settings.exchanges[perp.exchange]
    spot_spread = spread_pct(spot)
    perp_spread = spread_pct(perp)
    # Crossing half the spread on entry and half on exit equals one full spread per market.
    estimated_spreads = (spot_spread if spot_spread is not None else settings.default_slippage_per_leg_pct) + (perp_spread if perp_spread is not None else settings.default_slippage_per_leg_pct)
    breakdown = {
        "spot_entry_fee_pct": spot_fees.spot_taker_fee_pct,
        "spot_exit_fee_pct": spot_fees.spot_taker_fee_pct,
        "perp_entry_fee_pct": perp_fees.perp_taker_fee_pct,
        "perp_exit_fee_pct": perp_fees.perp_taker_fee_pct,
        "estimated_bid_ask_spread_pct": estimated_spreads,
        "estimated_slippage_pct": slippage_pct if slippage_pct is not None else settings.default_slippage_per_leg_pct * 4,
        # Positive perp premium is not credited as guaranteed profit; negative basis is an entry penalty.
        "adverse_entry_basis_pct": max(0.0, -basis),
        "expected_exit_basis_cost_pct": settings.expected_exit_basis_cost_pct,
    }
    return CostEstimate(total_pct=sum(breakdown.values()), breakdown=breakdown)


def net_apr(gross_apr_pct: float, round_trip_cost_pct: float, holding_days: float) -> float:
    if holding_days <= 0:
        raise ValueError("holding days must be positive")
    return gross_apr_pct - round_trip_cost_pct * 365.0 / holding_days


def holding_period_return(gross_apr_pct: float, round_trip_cost_pct: float, holding_hours: float) -> tuple[float, float]:
    if holding_hours <= 0: raise ValueError("holding hours must be positive")
    gross_return = gross_apr_pct * holding_hours / HOURS_PER_YEAR
    net_return = gross_return - round_trip_cost_pct
    return net_return, net_return * HOURS_PER_YEAR / holding_hours
