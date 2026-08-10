from dataclasses import replace
from datetime import UTC,datetime,timedelta
from types import SimpleNamespace

import pytest

from money_engine.config import load_settings
from money_engine.decision_engine import DecisionEngine
from money_engine.deployment import CanaryCapitalFirewall,DeploymentState,DeploymentStateManager,ManualApproval
from money_engine.execution import LiveExecution,LiveTradingDisabledError,ShadowExecution
from money_engine.external_yield import ExternalYieldBenchmark,ExternalYieldRegistry,activation_status
from money_engine.reconciliation import ActualExecution,PredictedExecution,reconcile_execution
from money_engine.storage import Repository


def test_external_yield_registry_selects_best_available_and_falls_back() -> None:
    now=datetime.now(UTC)
    neverless=ExternalYieldBenchmark("NEVERLESS",8.05,"VARIABLE",True,now,"USER_VERIFIED_CONFIG",.8)
    higher_unavailable=ExternalYieldBenchmark("CLOSED_PRODUCT",12,"VARIABLE",False,now,"USER_VERIFIED_CONFIG",.9)
    fallback=ExternalYieldBenchmark("TREASURY",6,"FLOATING",True,now,"USER_VERIFIED_CONFIG",.95)
    assert ExternalYieldRegistry([fallback,neverless,higher_unavailable]).best_available().name=="NEVERLESS"
    unavailable=replace(neverless,available_for_new_capital=False,retrieved_at=now+timedelta(seconds=1))
    assert ExternalYieldRegistry([fallback,neverless,unavailable]).best_available().name=="TREASURY"


def test_activation_status_never_auto_activates() -> None:
    assert activation_status(7,8.05,False)=="BELOW_ALTERNATIVE"
    assert activation_status(9,8.05,False)=="STANDBY"
    assert activation_status(12.5,8.05,True)=="ACTIVATION_CANDIDATE"


def test_deployment_state_defaults_shadow_and_live_transition_fails_closed(tmp_path) -> None:
    repo=Repository(tmp_path/"lifecycle.db");manager=DeploymentStateManager(repo)
    assert manager.current()==DeploymentState.SHADOW_ONLY
    approved=ManualApproval("owner","shadow evidence reviewed","approval-1")
    assert manager.transition(DeploymentState.SHADOW_ONLY,DeploymentState.SHADOW_VALIDATED,approved)==DeploymentState.SHADOW_VALIDATED
    with pytest.raises(RuntimeError,match="live execution is disabled"):
        manager.transition(DeploymentState.SHADOW_VALIDATED,DeploymentState.LIVE_CANARY,approved)
    history=repo.deployment_state_history()
    assert history[0]["approval_type"]=="SYSTEM_BOOTSTRAP" and history[1]["approval_type"]=="MANUAL_APPROVAL"


def test_canary_firewall_disabled_and_never_uses_account_balance() -> None:
    base=load_settings().canary_firewall
    assert not CanaryCapitalFirewall(base).allocate(100,50,1,10,0,0,0).approved
    enabled=replace(base,enabled=True,canary_capital_limit=100,max_position_notional=50,max_daily_loss=5,max_total_loss=10)
    firewall=CanaryCapitalFirewall(enabled)
    assert firewall.allocate(100,50,1,10,0,0,0).approved
    assert not firewall.allocate(101,50,1,10,0,0,0).approved


def test_shared_decision_precedes_execution_and_live_stays_disabled() -> None:
    settings=load_settings();op=SimpleNamespace(filtered=False,economic_qualified=True,asset_tier="TIER_A_CORE",spot_exchange="binance",perp_exchange="binance",symbol="BTC",quote_asset="USDT")
    decision=DecisionEngine(settings).evaluate_entry(op)
    assert decision.approved and ShadowExecution().execute(decision,lambda:"SIMULATED")=="SIMULATED"
    with pytest.raises(LiveTradingDisabledError):LiveExecution().execute(decision)


def test_reconciliation_calculates_and_persists_errors(tmp_path) -> None:
    predicted=PredictedExecution(100,.6,.1,1.2,4);actual=ActualExecution(99.9,.7,.15,1.1,3.5)
    item=reconcile_execution("r1","shadow1","canary1",predicted,actual)
    assert item.fill_error==pytest.approx(-.1) and item.fee_error==pytest.approx(.1) and item.pnl_error==pytest.approx(-.5)
    repo=Repository(tmp_path/"reconcile.db");repo.save_execution_reconciliation(item,datetime.now(UTC))
    row=repo.execution_reconciliations()[0]
    assert row["canary_trade_id"]=="canary1" and row["actual_pnl"]==3.5
