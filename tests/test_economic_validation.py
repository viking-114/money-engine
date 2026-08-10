from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from money_engine.economic_validation import evaluate_economics, evaluate_hold_vs_rotate
from money_engine.funding_engine import forecast_funding
from money_engine.opportunity_engine import build_opportunities
from money_engine.config import load_settings
from money_engine.models import MarketObservation, OrderBookLevel, OrderBookSnapshot
from money_engine.storage import Repository
from money_engine.reporting import daily_report


def test_dynamic_benchmark_horizons_and_breakeven() -> None:
    forecast=forecast_funding([.0002]*30,.0002,8,min_samples=12)
    result=evaluate_economics(expected_funding_apr=21.9,conservative_funding_apr=20,round_trip_cost_pct=.30,
        survivability_score=90,forecast=forecast,funding_interval_hours=8,horizon_days=(7,14,30,60,90),benchmark_apr=8.05,
        minimum_excess_apr=3,target_excess_apr=4,target_survival_apr=12,minimum_favorable_probability=.25,
        risk_pass=True,tier_pass=True,stable_funding=True)
    assert tuple(result.horizons)==("7d","14d","30d","60d","90d")
    assert result.breakeven_holding_period_days==pytest.approx(5.475)
    for value in result.horizons.values():
        assert value["excess_apr_pct"]==pytest.approx(value["survival_adjusted_net_apr_pct"]-8.05)


def test_short_no_flip_history_does_not_imply_permanent_funding() -> None:
    forecast=forecast_funding([.0001]*3,.0001,8,min_samples=12)
    assert forecast.favorable_probability(90,8)<forecast.favorable_probability(7,8)<1
    assert not forecast.sufficient_history
    assert forecast.expected_favorable_duration_days<7


def test_hold_vs_rotate_requires_incremental_benefit_above_cost_and_risk() -> None:
    class Item:
        expected_funding_apr=12;gross_apr=12;basis_pct=0;spot_exchange="binance";perp_exchange="binance";survivability_score=90
        cost_breakdown={"spot_entry_fee_pct":.06,"spot_exit_fee_pct":.06,"perp_entry_fee_pct":.05,"perp_exit_fee_pct":.05,"estimated_bid_ask_spread_pct":.02,"estimated_slippage_pct":.02,"expected_exit_basis_cost_pct":.05,"adverse_entry_basis_pct":0}
    current=Item();candidate=Item();candidate.expected_funding_apr=12.2
    assert evaluate_hold_vs_rotate(current,candidate,30,.5).action=="HOLD"
    candidate.expected_funding_apr=30
    assert evaluate_hold_vs_rotate(current,candidate,30,.1).action=="ROTATE"


def test_history_deduplicates_same_funding_window(tmp_path) -> None:
    settings=load_settings();repo=Repository(tmp_path/"history.db");now=datetime.now(UTC)
    for index in range(3):
        when=now+timedelta(minutes=index);common=dict(exchange="binance",symbol="BTCUSDT",base_asset="BTC",quote_asset="USDT",price=100,bid=99,ask=101,volume_24h=1e8,timestamp=when)
        spot=MarketObservation(market_type="spot",**common)
        perp=MarketObservation(market_type="perp",funding_rate=.0001,funding_interval_hours=8,next_funding_time=now+timedelta(hours=8),open_interest=1e8,**common)
        from money_engine.models import ScanResult
        repo.save(ScanResult(str(index),when,when,(spot,perp),(),{}))
    assert len(repo.load_history()[("binance","BTC","USDT")]["funding"])==1


def test_sol_is_tier_b_only_after_strict_checks() -> None:
    settings=load_settings();now=datetime.now(UTC);common=dict(exchange="binance",symbol="SOLUSDT",base_asset="SOL",quote_asset="USDT",price=100,bid=99.99,ask=100.01,volume_24h=1e8,timestamp=now,market_age_days=1000)
    spot=MarketObservation(market_type="spot",**common);perp=MarketObservation(market_type="perp",funding_rate=.0002,funding_interval_hours=8,next_funding_time=now+timedelta(hours=8),open_interest=1e8,**common)
    levels=(OrderBookLevel(99.99,1000),);asks=(OrderBookLevel(100.01,1000),)
    books=[OrderBookSnapshot("binance","SOLUSDT","SOL","USDT","spot",levels,asks,now),OrderBookSnapshot("binance","SOLUSDT","SOL","USDT","perp",levels,asks,now)]
    result=build_opportunities([spot,perp],now,settings,order_books=books,history={("binance","SOL","USDT"):{"funding":[.0002]*20,"basis":[0]*20}})[0]
    assert result.asset_tier=="TIER_B_SELECTIVE"
    assert result.breakeven_holding_period_days is not None


def test_formal_daily_report_excludes_pre_burnin_scans(tmp_path) -> None:
    import sqlite3
    from money_engine.models import ScanResult
    repo=Repository(tmp_path/"report.db");repo.initialize();day=datetime(2026,8,10,tzinfo=UTC);started=day+timedelta(hours=12)
    with sqlite3.connect(repo.db_path) as db:
        db.execute("INSERT INTO burnin_runs(burnin_id,status,started_at,git_commit,config_hash,virtual_capital,strategy_json,adapter_versions_json,name) VALUES(?,?,?,?,?,?,?,?,?)",
            ("formal","RUNNING",started.isoformat(),"commit","config",10000,'{"economic_validation":{"formal_exchanges":["binance"]}}','{}',"RC1_ECONOMIC_VALIDATION"))
    repo.save(ScanResult("old",day+timedelta(hours=1),day+timedelta(hours=1),(),(),{}))
    repo.save(ScanResult("new",started+timedelta(minutes=1),started+timedelta(minutes=1),(),(),{}))
    report,_,_=daily_report(repo,tmp_path/"out",day+timedelta(hours=13))
    assert report["scan_count"]==1
    assert report["window_start"]==started.isoformat()
