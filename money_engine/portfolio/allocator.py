from __future__ import annotations
from dataclasses import dataclass
from money_engine.config import Settings

@dataclass(frozen=True)
class AllocationDecision:
    approved:bool;notional:float;reasons:tuple[str,...];expected_loss:float;stress_loss:float

class PortfolioAllocator:
    def __init__(self,settings:Settings):self.settings=settings
    def allocate(self,opportunity,positions:list[dict],daily_loss:float=0,drawdown:float=0)->AllocationDecision:
        capital=self.settings.shadow.virtual_capital;a=self.settings.allocator;r=self.settings.risk_budget;reasons=[]
        notional=min(self.settings.shadow.trade_notional,a.max_position_notional,capital*a.max_position_pct/100)
        expected_loss=notional*max(0,-min(opportunity.holding_periods.get("7d",{}).get("expected_net_return_pct",0),0))/100
        stress_loss=notional*(100-opportunity.survivability_score)/100
        asset_exposure=sum(float(x["notional"]) for x in positions if x["symbol"]==opportunity.symbol)+notional
        venue_exposure=sum(float(x["notional"]) for x in positions if opportunity.spot_exchange in (x["spot_exchange"],x["perp_exchange"]) or opportunity.perp_exchange in (x["spot_exchange"],x["perp_exchange"]))+notional
        if asset_exposure>capital*a.max_asset_exposure_pct/100:reasons.append("MAX_ASSET_EXPOSURE")
        if venue_exposure>capital*a.max_exchange_exposure_pct/100:reasons.append("MAX_EXCHANGE_EXPOSURE")
        if len(positions)>=self.settings.shadow.max_open_positions:reasons.append("MAX_CONCURRENT_POSITIONS")
        if expected_loss>r.max_expected_loss_per_position:reasons.append("EXPECTED_LOSS_BUDGET")
        if stress_loss>r.max_stress_loss_per_position:reasons.append("STRESS_LOSS_BUDGET")
        if daily_loss>=r.max_daily_shadow_loss:reasons.append("DAILY_LOSS_BUDGET_EXHAUSTED")
        if drawdown>=r.max_drawdown:reasons.append("DRAWDOWN_BUDGET_EXHAUSTED")
        if opportunity.asset_tier=="TIER_C_EXPERIMENTAL":reasons.append("EXPERIMENTAL_TIER_SHADOW_ONLY")
        if opportunity.execution_class not in ("EXECUTABLE_CORE","EXECUTABLE_SELECTIVE"):reasons.append("NON_EXECUTABLE_CLASS")
        return AllocationDecision(not reasons,notional if not reasons else 0,tuple(reasons),expected_loss,stress_loss)
