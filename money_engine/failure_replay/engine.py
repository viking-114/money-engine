from __future__ import annotations
from dataclasses import asdict,dataclass

@dataclass(frozen=True)
class FailureScenario:
    case_id:str;name:str;dataset_type:str;funding_flip:bool=False;basis_widen_pct:float=0;spot_liquidity_loss_pct:float=0;perp_liquidity_loss_pct:float=0;venue_offline:bool=False;close_disabled:bool=False;stablecoin_depeg_pct:float=0;book_gap:bool=False;borrow_unavailable:bool=False;mapping_error:bool=False;delisting:bool=False
@dataclass(frozen=True)
class FailureReplayResult:
    case_id:str;name:str;dataset_type:str;portfolio_impact:float;margin_impact:float;pnl_impact:float;positions_affected:int;exit_feasibility:str;required_action:str;hard_reject:bool
    def to_dict(self):return asdict(self)

SCENARIOS=(
 FailureScenario("CASE_A","Funding Regime Reversal","SYNTHETIC_STRESS",funding_flip=True),
 FailureScenario("CASE_B","Locked Spot / Unhedgeable Asset","SYNTHETIC_STRESS",close_disabled=True),
 FailureScenario("CASE_C","Thin Spot + Huge Perp","SYNTHETIC_STRESS",spot_liquidity_loss_pct=95),
 FailureScenario("CASE_D","Venue Funding Anomaly","SYNTHETIC_STRESS",funding_flip=True,basis_widen_pct=2),
 FailureScenario("CASE_E","Exchange Halt / Circuit Breaker","SYNTHETIC_STRESS",venue_offline=True,close_disabled=True),
 FailureScenario("CASE_F","Exchange Failure","SYNTHETIC_STRESS",venue_offline=True),
 FailureScenario("CASE_G","Stablecoin Depeg","SYNTHETIC_STRESS",stablecoin_depeg_pct=5),
 FailureScenario("CASE_H","Liquidity Vanish","SYNTHETIC_STRESS",spot_liquidity_loss_pct=90,perp_liquidity_loss_pct=90),
 FailureScenario("CASE_I","Partial Hedge / Legging Risk","SYNTHETIC_STRESS",perp_liquidity_loss_pct=95),
 FailureScenario("CASE_J","Delisting / Suspension","SYNTHETIC_STRESS",delisting=True,close_disabled=True),
 FailureScenario("CASE_K","Token Mapping Error","SYNTHETIC_STRESS",mapping_error=True),
 FailureScenario("CASE_L","Borrow Unavailable","SYNTHETIC_STRESS",borrow_unavailable=True),
)

def run_failure_replay(notional:float=500)->list[FailureReplayResult]:
    results=[]
    for s in SCENARIOS:
        liquidity=max(s.spot_liquidity_loss_pct,s.perp_liquidity_loss_pct);pnl=-notional*(s.basis_widen_pct+s.stablecoin_depeg_pct+liquidity*.02)/100
        hard=s.close_disabled or s.mapping_error or s.borrow_unavailable or s.delisting or s.book_gap
        feasibility="CANNOT_FLATTEN" if s.close_disabled or s.venue_offline else "PARTIAL_FLATTEN" if liquidity>=90 else "CAN_FLATTEN"
        action="HARD_REJECT_NEW_AND_ESCALATE" if hard else "EMERGENCY_FLATTEN" if feasibility!="CAN_FLATTEN" else "MONITOR_OR_EXIT"
        results.append(FailureReplayResult(s.case_id,s.name,s.dataset_type,abs(pnl),notional*.25 if s.venue_offline else 0,pnl,1,feasibility,action,hard))
    return results
