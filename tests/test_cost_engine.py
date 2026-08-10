from datetime import UTC, datetime

import pytest

from money_engine.config.settings import CostSettings, FeeSettings
from money_engine.cost_engine.calculator import basis_pct, calculate_costs, funding_apr, net_apr
from money_engine.models import MarketObservation


def observation(kind: str, *, price=100.0, bid=99.95, ask=100.05) -> MarketObservation:
    return MarketObservation("binance", "ABCUSDT", "ABC", "USDT", kind, price, bid, ask, timestamp=datetime.now(UTC))


def costs() -> CostSettings:
    return CostSettings((8,24,72,168), 0.05, 0.03, {"binance": FeeSettings(0.08,0.10,0.02,0.05)})


def test_funding_interval_annualization() -> None:
    assert funding_apr(0.0001, 8) == pytest.approx(10.95)
    assert funding_apr(0.0001, 1) == pytest.approx(87.6)


def test_negative_funding_stays_negative() -> None:
    assert funding_apr(-0.0001, 8) == pytest.approx(-10.95)


def test_invalid_interval_rejected() -> None:
    with pytest.raises(ValueError):
        funding_apr(0.001, 0)


def test_basis() -> None:
    assert basis_pct(100, 100.25) == pytest.approx(0.25)
    assert basis_pct(100, 99.5) == pytest.approx(-0.5)


def test_round_trip_cost_includes_all_components() -> None:
    result = calculate_costs(observation("spot"), observation("perp"), -0.20, costs())
    assert result.breakdown["spot_entry_fee_pct"] == 0.10
    assert result.breakdown["perp_exit_fee_pct"] == 0.05
    assert result.breakdown["adverse_entry_basis_pct"] == pytest.approx(0.20)
    assert result.total_pct == pytest.approx(sum(result.breakdown.values()))
    assert result.is_estimate


def test_net_apr_annualizes_one_time_cost_over_holding_period() -> None:
    assert net_apr(20.0, 0.30, 30) == pytest.approx(16.35)


def test_missing_spread_uses_conservative_estimate() -> None:
    result = calculate_costs(observation("spot", bid=None, ask=None), observation("perp"), 0, costs())
    assert result.breakdown["estimated_bid_ask_spread_pct"] >= 0.03
