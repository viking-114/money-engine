from __future__ import annotations
from dataclasses import asdict,dataclass

@dataclass(frozen=True)
class StressResult:
    scenario:str;dataset_type:str;portfolio_impact:float;margin_impact:float;pnl_impact:float;positions_affected:int;exit_feasibility:str;required_action:str
    def to_dict(self):return asdict(self)

STRESSES={"funding_instant_flip":(.05,0,"CAN_FLATTEN"),"funding_extremely_negative":(.10,0,"CAN_FLATTEN"),"basis_widen_1pct":(1,0,"CAN_FLATTEN"),"basis_widen_2pct":(2,0,"CAN_FLATTEN"),"basis_widen_5pct":(5,10,"CAN_FLATTEN"),"spot_liquidity_minus_90pct":(2,10,"PARTIAL_FLATTEN"),"perp_liquidity_minus_90pct":(2,15,"PARTIAL_FLATTEN"),"one_venue_offline":(3,25,"CANNOT_FLATTEN"),"one_leg_cannot_close":(5,30,"CANNOT_FLATTEN"),"circuit_breaker":(3,20,"CANNOT_FLATTEN"),"stablecoin_depeg":(5,25,"CAN_FLATTEN"),"mark_oracle_divergence":(2,20,"CAN_FLATTEN"),"borrow_disappears":(1,10,"PARTIAL_FLATTEN"),"exchange_maintenance":(2,15,"CANNOT_FLATTEN"),"order_book_gap":(0,0,"CANNOT_FLATTEN"),"api_latency_spike":(.2,5,"PARTIAL_FLATTEN"),"delisting_notice":(3,20,"PARTIAL_FLATTEN")}
def run_stress_suite(notional:float=500)->list[StressResult]:
    return [StressResult(name,"SYNTHETIC_STRESS",notional*loss/100,notional*margin/100,-notional*loss/100,1,feasibility,"HARD_REJECT_NEW" if feasibility=="CANNOT_FLATTEN" else "REDUCE_OR_FLATTEN") for name,(loss,margin,feasibility) in STRESSES.items()]
