from dataclasses import replace
from datetime import UTC,datetime,timedelta
from types import SimpleNamespace

import pytest

from money_engine.account_fees import DangerousApiPermissionError, FeeSnapshot, SecretLeakAuditor, SecretLeakError, apply_fee_snapshots, calculate_spot_economic_fee, ledger_breakdown
from money_engine.account_fees.discovery import _env, _verify_binance_permissions, _verify_bybit_permissions, _verify_okx_permissions
from money_engine.asset_tier import classify_asset
from money_engine.borrow_engine import BorrowQuote,assess_borrow
from money_engine.config import load_settings
from money_engine.extreme_risk import assess_extreme_funding
from money_engine.funding_engine import settlement_rule
from money_engine.mapping import assess_identity
from money_engine.models import MarketObservation,OrderBookLevel,OrderBookSnapshot
from money_engine.order_book_integrity import OrderBookSequenceTracker,validate_book
from money_engine.portfolio import PortfolioAllocator
from money_engine.stablecoin import assess_stablecoins
from money_engine.survivability import assess_survivability
from money_engine.opportunity_engine import build_opportunities
from money_engine.storage import Repository


def obs(kind="spot",**overrides):
    values=dict(exchange="binance",symbol="BTCUSDT",base_asset="BTC",quote_asset="USDT",market_type=kind,price=100,bid=99.99,ask=100.01,
        funding_rate=.0001 if kind=="perp" else None,funding_interval_hours=8 if kind=="perp" else None,next_funding_time=datetime.now(UTC)+timedelta(hours=1) if kind=="perp" else None,
        open_interest=100_000_000 if kind=="perp" else None,volume_24h=100_000_000,timestamp=datetime.now(UTC),settlement_asset="USDT",collateral_asset="USDT",market_id="BTCUSDT")
    values.update(overrides);return MarketObservation(**values)


def book(kind="spot",qty=1000,state="BOOK_VALID",sequence=1):
    return OrderBookSnapshot("binance","BTCUSDT","BTC","USDT",kind,(OrderBookLevel(99.99,qty),),(OrderBookLevel(100.01,qty),),datetime.now(UTC),sequence_id=sequence,integrity_state=state)


def test_fee_snapshot_overrides_public_default_with_account_priority() -> None:
    settings=load_settings();now=datetime.now(UTC);rows=[FeeSnapshot("binance","spot","BTCUSDT",.01,.02,"ACCOUNT_API",now).to_dict(),FeeSnapshot("binance","perp","BTCUSDT",.005,.01,"ACCOUNT_API",now).to_dict()]
    effective=apply_fee_snapshots(settings,rows)
    assert effective.costs.exchanges["binance"].fee_source=="ACCOUNT_API"
    assert effective.costs.exchanges["binance"].spot_taker_fee_pct==.02
    assert "secret" not in str(rows).lower()


def test_standard_account_fee_environment_names_take_priority(monkeypatch) -> None:
    monkeypatch.setenv("BINANCE_API_KEY","standard-key")
    monkeypatch.setenv("MONEY_ENGINE_BINANCE_READONLY_KEY","legacy-key")
    assert _env("BINANCE_API_KEY","MONEY_ENGINE_BINANCE_READONLY_KEY")=="standard-key"


def test_dangerous_exchange_permissions_fail_closed() -> None:
    assert _verify_binance_permissions({"enableReading":True})=="VERIFIED_READ_ONLY"
    assert _verify_bybit_permissions({"readOnly":1,"permissions":{}})=="VERIFIED_READ_ONLY"
    assert _verify_okx_permissions("read_only")=="VERIFIED_READ_ONLY"
    with pytest.raises(DangerousApiPermissionError):_verify_binance_permissions({"enableReading":True,"enableWithdrawals":True})
    with pytest.raises(DangerousApiPermissionError):_verify_bybit_permissions({"readOnly":0,"permissions":{}})
    with pytest.raises(DangerousApiPermissionError):_verify_okx_permissions("read_only,trade")


def test_secret_persistence_auditor_detects_output_without_echoing_value(tmp_path,monkeypatch) -> None:
    secret="super-private-test-secret"
    monkeypatch.setenv("BINANCE_API_SECRET",secret);(tmp_path/"output").mkdir();(tmp_path/"output"/"bad.json").write_text(secret,encoding="utf-8")
    with pytest.raises(SecretLeakError) as caught:SecretLeakAuditor(tmp_path).assert_clean()
    assert secret not in str(caught.value)


def test_binance_discount_and_user_verified_rebate_are_separate() -> None:
    fee=calculate_spot_economic_fee(.1,0,0,discount_enabled=True,discount_multiplier=.75,referral_rebate_rate=.20)
    assert fee.bnb_discount_rate==pytest.approx(.25)
    assert fee.charged_fee_rate_pct==pytest.approx(.075)
    assert fee.referral_rebate_fee_pct==pytest.approx(.015)
    assert fee.economic_effective_fee_rate_pct==pytest.approx(.06)
    assert fee.sources["bnb_discount"]=="ACCOUNT_API"
    assert fee.sources["referral_rebate"]=="USER_VERIFIED_CONFIG"


def test_binance_discount_does_not_reduce_special_or_tax_and_ledger_reconciles() -> None:
    fee=calculate_spot_economic_fee(.1,.01,.02,discount_enabled=True,discount_multiplier=.75,referral_rebate_rate=.20)
    assert fee.charged_fee_rate_pct==pytest.approx(.105)
    assert fee.economic_effective_fee_rate_pct==pytest.approx(.09)
    ledger=ledger_breakdown(1000,fee)
    assert ledger.gross_fee_paid==pytest.approx(1.05)
    assert ledger.bnb_discount==pytest.approx(.25)
    assert ledger.referral_rebate==pytest.approx(.15)
    assert ledger.net_economic_fee==pytest.approx(.9)


def test_fee_snapshot_persists_economic_details_without_credentials(tmp_path) -> None:
    repo=Repository(tmp_path/"fees.db");now=datetime.now(UTC);details={"base_fee_rate_pct":.1,"charged_fee_rate_pct":.075,"economic_effective_fee_rate_pct":.06}
    repo.save_fee_snapshots([FeeSnapshot("binance","spot","BTCUSDT",.06,.06,"ACCOUNT_API",now,"VERIFIED_READ_ONLY",details)])
    row=repo.latest_fee_snapshots()[0]
    import json
    assert json.loads(row["fee_details_json"])["economic_effective_fee_rate_pct"]==.06
    assert "secret" not in row["fee_details_json"].lower()


def test_borrow_unavailable_is_theoretical_and_verified_quote_is_costed() -> None:
    assert assess_borrow("ABC",500,10,168).classification=="THEORETICAL"
    quote=BorrowQuote("ABC",True,100,12,1,None,1000,None,150,"ACCOUNT_API")
    result=assess_borrow("ABC",500,10,168,quote)
    assert result.executable and result.estimated_cost_pct==pytest.approx(12*168/8760)


@pytest.mark.parametrize("exchange",["binance","bybit","okx","hyperliquid"])
def test_exchange_specific_funding_settlement(exchange) -> None:
    result=settlement_rule(exchange).settle(datetime.now(UTC),.002,1000,4,"USDT",cap=.001)
    assert result.exchange==exchange and result.amount==1 and result.interval_hours==4


def test_stablecoin_depeg_and_unsupported_asset_hard_reject() -> None:
    assert assess_stablecoins("USDT","USDC",("USDT","USDC"),.02,.5,.94).hard_reject
    assert assess_stablecoins("USDT","DAI",("USDT","USDC"),.02,.5).hard_reject


def test_token_identity_uses_mapping_evidence_and_fails_closed() -> None:
    spot=obs(mapping_confident=False,market_id="@9");perp=obs("perp")
    result=assess_identity(spot,perp)
    assert result.hard_reject and "MAPPING_UNCERTAIN" in result.reasons


def test_order_book_integrity_gap_and_sequence_detection() -> None:
    crossed=replace(book(),bids=(OrderBookLevel(101,1),))
    assert not validate_book(crossed).valid
    tracker=OrderBookSequenceTracker();assert tracker.observe(book(sequence=5)).valid
    assert not tracker.observe(book(sequence=5)).valid


def test_survivability_rejects_uncloseable_leg_and_thin_exit() -> None:
    settings=load_settings();spot=obs();perp=obs("perp",close_enabled=False)
    result=assess_survivability(spot,perp,book(),book("perp",qty=.01),settings,500,True)
    assert not result.can_exit and "PERP_CLOSE_DISABLED" in result.hard_rejects and "INSUFFICIENT_EXIT_LIQUIDITY" in result.hard_rejects


def test_extreme_funding_penalty_is_nonlinear_and_detects_venue_divergence() -> None:
    normal=assess_extreme_funding(.0001,[.0001]*20,[.0001,.0001],0,0,100_000_000,100_000_000,10_000_000,0)
    extreme=assess_extreme_funding(.01,[.0001]*20,[.0001,.0001,.01],.00001,0,1_000_000,100_000_000,100_000,5)
    assert extreme.score>normal.score and extreme.classification=="HARD_REJECT" and "VENUE_FUNDING_DIVERGENCE" in extreme.flags


def test_asset_tier_not_based_only_on_ticker() -> None:
    settings=load_settings().asset_tiers
    weak=classify_asset("BTC",1,1000,1000,1,False,10,settings)
    strong=classify_asset("BTC",3,100_000_000,100_000_000,.01,True,1000,settings)
    assert weak.tier=="TIER_C_EXPERIMENTAL" and strong.tier=="TIER_A_CORE"


def test_allocator_blocks_experimental_and_stress_budget() -> None:
    settings=load_settings();op=SimpleNamespace(holding_periods={"7d":{"expected_net_return_pct":1}},survivability_score=10,symbol="MEME",spot_exchange="binance",perp_exchange="bybit",asset_tier="TIER_C_EXPERIMENTAL",execution_class="SHADOW_ONLY_EXPERIMENTAL")
    decision=PortfolioAllocator(settings).allocate(op,[])
    assert not decision.approved and "EXPERIMENTAL_TIER_SHADOW_ONLY" in decision.reasons


def test_target_return_does_not_force_trade_below_configured_floor() -> None:
    settings=load_settings()
    assert settings.shadow.entry_min_net_apr==8.0


def test_rc1_philosophy_prefers_executable_core_over_extreme_apr() -> None:
    settings=load_settings();now=datetime.now(UTC);observations=[];books=[];history={}
    for symbol,rate,volume,qty in (("BTC",.0003,100_000_000,1000),("MEME",.003,100_000,.1)):
        common=dict(exchange="binance",symbol=symbol+"USDT",base_asset=symbol,quote_asset="USDT",price=100,bid=99.99,ask=100.01,volume_24h=volume,timestamp=now,market_id=symbol+"USDT",settlement_asset="USDT",collateral_asset="USDT")
        observations.extend([MarketObservation(market_type="spot",**common),MarketObservation(market_type="perp",funding_rate=rate,funding_interval_hours=8,next_funding_time=now+timedelta(hours=1),open_interest=100_000_000,**common)])
        bids=(OrderBookLevel(99.99,qty),);asks=(OrderBookLevel(100.01,qty),)
        books.extend([OrderBookSnapshot("binance",symbol+"USDT",symbol,"USDT","spot",bids,asks,now),OrderBookSnapshot("binance",symbol+"USDT",symbol,"USDT","perp",bids,asks,now)])
        history[("binance",symbol,"USDT")]={"funding":[rate]*20,"basis":[0]*20}
    results=build_opportunities(observations,now,settings,order_books=books,history=history)
    btc=next(x for x in results if x.symbol=="BTC");meme=next(x for x in results if x.symbol=="MEME")
    assert btc.execution_class=="EXECUTABLE_CORE" and btc.survival_adjusted_apr is not None
    assert btc.maker_scenario_apr>btc.expected_net_apr
    assert meme.filtered and meme.execution_class=="NON_EXECUTABLE" and meme.survival_adjusted_apr is None
