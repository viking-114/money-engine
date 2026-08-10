from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from money_engine.cost_engine.calculator import holding_period_return


@dataclass(frozen=True)
class EconomicEvaluation:
    horizons: dict[str, dict[str, float | str | bool]]
    breakeven_holding_period_days: float | None
    best_horizon_days: int
    survival_adjusted_apr: float
    excess_apr: float
    status: str
    qualified: bool
    probability_favorable: float


def evaluate_economics(*,expected_funding_apr:float,conservative_funding_apr:float,round_trip_cost_pct:float,
    survivability_score:int,forecast:Any,funding_interval_hours:float,horizon_days:tuple[int,...],benchmark_apr:float,
    minimum_excess_apr:float,target_excess_apr:float,target_survival_apr:float,minimum_favorable_probability:float,
    risk_pass:bool,tier_pass:bool,stable_funding:bool)->EconomicEvaluation:
    if not horizon_days:raise ValueError("at least one economic horizon is required")
    horizons={}
    for days in horizon_days:
        expected_return,expected_apr=holding_period_return(expected_funding_apr,round_trip_cost_pct,days*24)
        conservative_return,conservative_apr=holding_period_return(conservative_funding_apr,round_trip_cost_pct,days*24)
        probability=forecast.favorable_probability(days,funding_interval_hours)
        adjusted=conservative_apr if conservative_apr<=0 else conservative_apr*survivability_score/100*probability
        excess=adjusted-benchmark_apr
        status=_status(adjusted,excess,benchmark_apr,minimum_excess_apr,target_excess_apr,target_survival_apr)
        qualified=status in ("WORTH_MONITORING","TARGET") and probability>=minimum_favorable_probability and risk_pass and tier_pass and stable_funding
        horizons[f"{days}d"]={"days":days,"gross_funding_return_pct":conservative_funding_apr*days/365,
            "expected_net_return_pct":expected_return,"conservative_net_return_pct":conservative_return,
            "expected_net_apr_pct":expected_apr,"conservative_net_apr_pct":conservative_apr,
            "probability_funding_remains_favorable":probability,"survival_adjusted_net_apr_pct":adjusted,
            "benchmark_apr_pct":benchmark_apr,"excess_apr_pct":excess,"economic_status":status,"qualified":qualified}
    best=max(horizons.values(),key=lambda x:float(x["survival_adjusted_net_apr_pct"]))
    breakeven=round_trip_cost_pct*365/conservative_funding_apr if conservative_funding_apr>0 else None
    return EconomicEvaluation(horizons,breakeven,int(best["days"]),float(best["survival_adjusted_net_apr_pct"]),float(best["excess_apr_pct"]),str(best["economic_status"]),bool(best["qualified"]),float(best["probability_funding_remains_favorable"]))


def _status(survival:float,excess:float,benchmark:float,minimum_excess:float,target_excess:float,target_survival:float)->str:
    if survival<=benchmark:return "FAIL"
    if excess<minimum_excess:return "NOT_WORTH_IT"
    if excess>=target_excess and survival>=target_survival:return "TARGET"
    return "WORTH_MONITORING"


@dataclass(frozen=True)
class HoldRotateDecision:
    action:str
    incremental_return_pct:float
    switching_cost_pct:float
    risk_premium_pct:float
    net_benefit_pct:float
    reason:str


def evaluate_hold_vs_rotate(current:Any,candidate:Any,holding_days:int,risk_premium_pct:float)->HoldRotateDecision:
    current_apr=float(current.expected_funding_apr or current.gross_apr)
    candidate_apr=float(candidate.expected_funding_apr or candidate.gross_apr)
    incremental=(candidate_apr-current_apr)*holding_days/365
    old_exit=_leg_cost(current.cost_breakdown,"exit")
    new_entry=_leg_cost(candidate.cost_breakdown,"entry")
    basis_risk=max(0.0,abs(candidate.basis_pct)-abs(current.basis_pct))
    venue_risk=risk_premium_pct if (candidate.spot_exchange,candidate.perp_exchange)!=(current.spot_exchange,current.perp_exchange) else 0.0
    liquidation_risk=max(0.0,(current.survivability_score-candidate.survivability_score)/100*risk_premium_pct)
    premium=risk_premium_pct+basis_risk+venue_risk+liquidation_risk
    switching=old_exit+new_entry
    net=incremental-switching-premium
    action="ROTATE" if net>0 else "HOLD"
    return HoldRotateDecision(action,incremental,switching,premium,net,"incremental benefit exceeds switching cost and risk premium" if action=="ROTATE" else "switching cost and risk premium exceed incremental benefit")


def _leg_cost(breakdown:dict[str,float],leg:str)->float:
    fee_keys=("spot_entry_fee_pct","perp_entry_fee_pct") if leg=="entry" else ("spot_exit_fee_pct","perp_exit_fee_pct")
    spread=float(breakdown.get("estimated_bid_ask_spread_pct",0))/2
    slip=float(breakdown.get("estimated_slippage_pct",0))/2
    basis=float(breakdown.get("adverse_entry_basis_pct",0)) if leg=="entry" else float(breakdown.get("expected_exit_basis_cost_pct",0))
    return sum(float(breakdown.get(x,0)) for x in fee_keys)+spread+slip+basis
