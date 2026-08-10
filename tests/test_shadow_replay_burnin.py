from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from money_engine.burnin import BurnInManager
from money_engine.config import load_settings
from money_engine.models import MarketObservation, OrderBookLevel, OrderBookSnapshot, ScanResult
from money_engine.opportunity_engine import build_opportunities
from money_engine.replay import ReplayEngine
from money_engine.shadow_engine import ShadowEngine
from money_engine.storage import Repository
from money_engine.account_fees import FeeSnapshot


def setup(tmp_path):
    base=load_settings(); config_copy=tmp_path/"config.yaml";config_copy.write_bytes(base.config_path.read_bytes())
    settings=replace(base,storage=replace(base.storage,sqlite_path=tmp_path/"test.db",json_output_dir=tmp_path/"out"),config_path=config_copy,
        asset_tiers=replace(base.asset_tiers,core_assets=("ABC",),minimum_selective_venues=1),
        economic_validation=replace(base.economic_validation,minimum_favorable_probability=0.0,minimum_excess_apr_pct=-100.0))
    repo=Repository(settings.storage.sqlite_path)
    now=datetime.now(UTC);repo.save_fee_snapshots([FeeSnapshot(x,"spot","default",.1,.1,"ACCOUNT_API",now,"PUBLIC_ADDRESS_NO_SECRET" if x=="hyperliquid" else "VERIFIED_READ_ONLY") for x in settings.scanner.exchanges]+[FeeSnapshot(x,"perp","default",.02,.05,"ACCOUNT_API",now,"PUBLIC_ADDRESS_NO_SECRET" if x=="hyperliquid" else "VERIFIED_READ_ONLY") for x in settings.scanner.exchanges])
    return settings,repo


def scan(settings,when,rate=.0005,scan_id="s1"):
    common=dict(symbol="ABCUSDT",base_asset="ABC",quote_asset="USDT",bid=99.99,ask=100.01,volume_24h=100_000_000,timestamp=when)
    spot=MarketObservation("binance",market_type="spot",price=100,**common)
    perp=MarketObservation("binance",market_type="perp",price=100.01,funding_rate=rate,funding_interval_hours=8,next_funding_time=when+timedelta(hours=1),open_interest=10_000_000,**common)
    bids=(OrderBookLevel(99.99,1000),);asks=(OrderBookLevel(100.01,1000),)
    books=[OrderBookSnapshot("binance","ABCUSDT","ABC","USDT","spot",bids,asks,when),OrderBookSnapshot("binance","ABCUSDT","ABC","USDT","perp",bids,asks,when)]
    history={("binance","ABC","USDT"):{"funding":[rate]*20,"basis":[.01]*20}}
    opps=build_opportunities([spot,perp],when,settings,order_books=books,history=history)
    return ScanResult(scan_id,when,when,(spot,perp),tuple(opps),{},tuple(books),())


def test_shadow_open_restart_and_exit(tmp_path) -> None:
    settings,repo=setup(tmp_path);first=scan(settings,datetime.now(UTC));repo.save(first)
    assert ShadowEngine(repo,settings).process(first).opened==1
    assert len(ShadowEngine(repo,settings).repo.active_positions("default"))==1
    second=scan(settings,first.completed_at+timedelta(minutes=1),rate=-.0001,scan_id="s2");repo.save(second)
    assert ShadowEngine(repo,settings).process(second).closed==1
    position=repo.all_positions("default")[0]
    assert position["state"]=="CLOSED" and position["exit_reason"]=="FUNDING_FLIPPED"


def test_shadow_funding_settlement_is_idempotent(tmp_path) -> None:
    settings,repo=setup(tmp_path);now=datetime.now(UTC);first=scan(settings,now);ShadowEngine(repo,settings).process(first)
    later=scan(settings,now+timedelta(hours=2),scan_id="later");engine=ShadowEngine(repo,settings)
    assert engine.process(later).funding_settlements==1
    assert engine.process(later).funding_settlements==0


def test_failed_second_leg_records_legging_risk(tmp_path) -> None:
    settings,repo=setup(tmp_path);item=scan(settings,datetime.now(UTC))
    weak_perp=replace(item.order_books[1],bids=(OrderBookLevel(99.99,.01),))
    item=replace(item,order_books=(item.order_books[0],weak_perp))
    summary=ShadowEngine(repo,settings).process(item)
    assert summary.failed==1
    position=repo.all_positions("default")[0]
    assert position["state"]=="FAILED" and position["realized_net_pnl"] is not None
    import sqlite3
    with sqlite3.connect(repo.db_path) as db:
        assert "legging_risk" in db.execute("select event_type from shadow_events where position_id=? order by sequence desc limit 1",(position["position_id"],)).fetchone()[0]


def test_temporary_exchange_outage_does_not_force_immediate_exit(tmp_path) -> None:
    settings,repo=setup(tmp_path);now=datetime.now(UTC);first=scan(settings,now);engine=ShadowEngine(repo,settings);engine.process(first)
    outage=replace(first,scan_id="outage",started_at=now+timedelta(seconds=5),completed_at=now+timedelta(seconds=5),exchange_errors={"binance":"temporary"},observations=(),order_books=(),opportunities=())
    assert engine.process(outage).closed==0
    assert repo.active_positions("default")[0]["state"]=="OPEN"


def test_storage_scan_deduplication(tmp_path) -> None:
    settings,repo=setup(tmp_path);item=scan(settings,datetime.now(UTC));repo.save(item);repo.save(item)
    import sqlite3
    with sqlite3.connect(repo.db_path) as db:
        assert db.execute("select count(*) from observations where scan_id='s1'").fetchone()[0]==2
        assert db.execute("select count(*) from opportunities where scan_id='s1'").fetchone()[0]==1


def test_replay_deterministic_and_ordered(tmp_path) -> None:
    settings,repo=setup(tmp_path);now=datetime.now(UTC);repo.save(scan(settings,now,scan_id="a"));repo.save(scan(settings,now+timedelta(minutes=1),rate=-.0001,scan_id="b"))
    one=ReplayEngine(repo,settings).run(replay_id="r1");two=ReplayEngine(repo,settings).run(replay_id="r2")
    assert one.scans==2 and one.pnl==two.pnl and one.trades==two.trades


def test_burnin_start_status_report_and_invalidation(tmp_path,monkeypatch) -> None:
    monkeypatch.setattr("money_engine.burnin.manager._git_state",lambda:("test-commit",False))
    settings,repo=setup(tmp_path);manager=BurnInManager(repo,settings);started=manager.start()
    assert started["status"]=="RUNNING" and manager.report()["burnin_id"]==started["burnin_id"]
    settings.config_path.write_text(settings.config_path.read_text()+"\n# changed",encoding="utf-8")
    assert manager.status()["status"]=="BURN_IN_INVALIDATED"


def test_burnin_can_be_preserved_as_public_default_baseline(tmp_path,monkeypatch) -> None:
    monkeypatch.setattr("money_engine.burnin.manager._git_state",lambda:("test-commit",False))
    settings,repo=setup(tmp_path);manager=BurnInManager(repo,settings);started=manager.start()
    baseline=manager.mark_public_default_baseline()
    assert baseline["burnin_id"]==started["burnin_id"]
    assert baseline["status"]=="PUBLIC_DEFAULT_FEE_BASELINE"
    assert baseline["ended_at"] is not None
    report=manager.report()
    assert report["ended_at"]==baseline["ended_at"]
    assert report["duration_hours"]==(datetime.fromisoformat(baseline["ended_at"])-datetime.fromisoformat(baseline["started_at"])).total_seconds()/3600


def test_account_fee_burnin_rejects_public_default_fallback(tmp_path,monkeypatch) -> None:
    monkeypatch.setattr("money_engine.burnin.manager._git_state",lambda:("test-commit",False))
    settings,repo=setup(tmp_path);later=datetime.now(UTC)+timedelta(seconds=1)
    repo.save_fee_snapshots([FeeSnapshot(x,market,"default",.1,.1,"PUBLIC_DEFAULT",later) for x in settings.scanner.exchanges for market in ("spot","perp")])
    import pytest
    with pytest.raises(RuntimeError,match="fee not account verified"):BurnInManager(repo,settings).start()
