from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CapitalPlan:
    spot_capital: float
    perp_margin: float
    total_capital_required: float
    notional_exposure: float
    effective_leverage: float
    capital_utilization_pct: float
    margin_utilization_pct: float
    liquidation_buffer_pct: float
    divergence_stress_loss: float
    maintenance_margin_pct: float | None
    distance_to_liquidation_pct: float
    stress_liquidation_buffer_pct: float
    basis_stress_pct: float
    mark_price_stress_pct: float


def calculate_capital(notional: float, perp_leverage: float, portfolio_capital: float, liquidation_buffer_pct: float, divergence_stress_pct: float = 10.0) -> CapitalPlan:
    if min(notional, perp_leverage, portfolio_capital) <= 0: raise ValueError("capital inputs must be positive")
    spot = notional; margin = notional / perp_leverage; total = spot + margin
    stress_buffer=max(0.0,liquidation_buffer_pct-divergence_stress_pct)
    return CapitalPlan(spot, margin, total, notional * 2, notional * 2 / total, total / portfolio_capital * 100,
        margin / portfolio_capital * 100, liquidation_buffer_pct, notional * divergence_stress_pct / 100,None,
        liquidation_buffer_pct,stress_buffer,divergence_stress_pct,divergence_stress_pct)
