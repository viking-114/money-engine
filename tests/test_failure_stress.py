from datetime import UTC,datetime

from money_engine.config import load_settings
from money_engine.emergency import simulate_emergency_flatten
from money_engine.failure_replay import run_failure_replay
from money_engine.models import OrderBookLevel,OrderBookSnapshot
from money_engine.stress import run_stress_suite


def test_failure_replay_has_all_labelled_cases() -> None:
    results=run_failure_replay()
    assert len(results)==12 and {x.case_id for x in results}=={f"CASE_{x}" for x in "ABCDEFGHIJKL"}
    assert all(x.dataset_type=="SYNTHETIC_STRESS" for x in results)


def test_stress_suite_required_coverage_and_actions() -> None:
    results=run_stress_suite()
    assert len(results)>=17 and any(x.scenario=="stablecoin_depeg" for x in results)
    assert any(x.exit_feasibility=="CANNOT_FLATTEN" for x in results)


def test_emergency_flatten_can_and_cannot_flatten() -> None:
    now=datetime.now(UTC);bids=(OrderBookLevel(99,100),);asks=(OrderBookLevel(101,100),)
    books={("binance","BTC","USDT","spot"):OrderBookSnapshot("binance","BTCUSDT","BTC","USDT","spot",bids,asks,now),("binance","BTC","USDT","perp"):OrderBookSnapshot("binance","BTCUSDT","BTC","USDT","perp",bids,asks,now)}
    position={"position_id":"p","spot_exchange":"binance","perp_exchange":"binance","symbol":"BTC","quote_asset":"USDT","spot_quantity":1,"perp_quantity":1,"entry_spot":100,"entry_perp":100,"funding_pnl":0}
    assert simulate_emergency_flatten(position,books,load_settings()).status=="CAN_FLATTEN"
    assert simulate_emergency_flatten(position,{},load_settings()).status=="CANNOT_FLATTEN"
