from datetime import UTC, datetime

import pytest

from money_engine.basis_engine import analyze_basis
from money_engine.capital_engine import calculate_capital
from money_engine.config import load_settings
from money_engine.cost_engine.calculator import holding_period_return
from money_engine.fee_engine import FeeModel
from money_engine.funding_engine import forecast_funding
from money_engine.liquidity import estimate_execution
from money_engine.mapping import map_contract
from money_engine.models import OrderBookLevel, OrderBookSnapshot
from money_engine.reliability import CircuitBreaker, CircuitState
from money_engine.execution import LiveExecution, LiveTradingDisabledError


def book(levels=2):
    bids=tuple(OrderBookLevel(100-i,1) for i in range(levels));asks=tuple(OrderBookLevel(101+i,1) for i in range(levels))
    return OrderBookSnapshot("x","ABC","ABC","USDT","spot",bids,asks,datetime.now(UTC))


def test_arbitrary_funding_interval_and_forecast() -> None:
    result=forecast_funding([.0001,.0002,.0001],.0002,2.5,min_samples=3)
    assert result.current_apr==pytest.approx(.0002*8760/2.5*100)
    assert result.sufficient_history and result.trailing_median==pytest.approx(.00015)


def test_funding_flip_frequency_and_persistence() -> None:
    result=forecast_funding([.001,-.001,.001,-.001],-.001,8,min_samples=2)
    assert result.flip_frequency==1
    assert result.sign_persistence==.5


def test_forecast_does_not_consume_unprovided_future() -> None:
    before=forecast_funding([.0001],.0001,8)
    after=forecast_funding([.0001,.01],.0001,8)
    assert before.expected_apr!=after.expected_apr


def test_basis_statistics() -> None:
    stats=analyze_basis([-.2,0,.2],.1)
    assert stats.samples==4 and 0<=stats.percentile<=100 and stats.volatility_pct>0


def test_order_book_vwap_and_slippage() -> None:
    fill=estimate_execution(book(),"buy",150)
    assert fill.weighted_average_price>101 and fill.slippage_pct>0 and not fill.insufficient_liquidity


def test_order_book_insufficient_depth_partial_fill() -> None:
    fill=estimate_execution(book(1),"buy",1000)
    assert fill.insufficient_liquidity and 0<fill.fill_ratio<1


def test_holding_period_cost_is_once() -> None:
    ret8,apr8=holding_period_return(20,.5,8);ret24,apr24=holding_period_return(20,.5,24)
    assert ret24-ret8==pytest.approx(20*16/8760)
    assert apr8<apr24


@pytest.mark.parametrize("leverage",[1,2,3,5])
def test_capital_efficiency(leverage) -> None:
    plan=calculate_capital(1000,leverage,10000,35)
    assert plan.spot_capital==1000 and plan.perp_margin==pytest.approx(1000/leverage)
    assert plan.total_capital_required==plan.spot_capital+plan.perp_margin


def test_fee_source_and_maker_taker() -> None:
    fee=FeeModel(load_settings().costs.exchanges["binance"])
    assert fee.source=="PUBLIC_DEFAULT" and fee.charge(1000,"perp","maker")<fee.charge(1000,"perp","taker")


def test_symbol_mapping_known_and_uncertain() -> None:
    assert map_contract("XBT").canonical_base=="BTC"
    assert map_contract("1000SHIB").multiplier==1000
    assert not map_contract("1000UNKNOWN").confident


def test_circuit_breaker_degrades_and_recovers() -> None:
    breaker=CircuitBreaker(2,0);breaker.failure();breaker.failure()
    assert breaker.state==CircuitState.HALF_OPEN and breaker.allow_request()
    breaker.success();assert breaker.state==CircuitState.CLOSED


def test_live_execution_is_impossible() -> None:
    with pytest.raises(LiveTradingDisabledError): LiveExecution().execute()
