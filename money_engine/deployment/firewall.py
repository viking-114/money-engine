from __future__ import annotations

from dataclasses import dataclass

from money_engine.config.settings import CanaryFirewallSettings


@dataclass(frozen=True)
class CanaryBudgetDecision:
    approved:bool
    usable_capital:float
    position_notional:float
    reasons:tuple[str,...]


class CanaryCapitalFirewall:
    """Independent approved-capital envelope; exchange balance is never an input."""
    def __init__(self,settings:CanaryFirewallSettings)->None:self.settings=settings

    def allocate(self,requested_capital:float,requested_notional:float,leverage:float,margin_utilization:float,open_positions:int,daily_loss:float,total_loss:float)->CanaryBudgetDecision:
        s=self.settings;reasons=[]
        if not s.enabled:reasons.append("CANARY_NOT_ENABLED")
        required=(s.canary_capital_limit,s.max_position_notional,s.max_daily_loss,s.max_total_loss)
        if any(x is None for x in required):reasons.append("CANARY_LIMITS_NOT_APPROVED")
        if reasons:return CanaryBudgetDecision(False,0,0,tuple(reasons))
        if requested_capital>s.canary_capital_limit:reasons.append("CANARY_CAPITAL_LIMIT")
        if requested_notional>s.max_position_notional:reasons.append("CANARY_POSITION_LIMIT")
        if daily_loss>=s.max_daily_loss:reasons.append("CANARY_DAILY_LOSS_LIMIT")
        if total_loss>=s.max_total_loss:reasons.append("CANARY_TOTAL_LOSS_LIMIT")
        if leverage>s.max_leverage:reasons.append("CANARY_LEVERAGE_LIMIT")
        if margin_utilization>s.max_margin_utilization:reasons.append("CANARY_MARGIN_LIMIT")
        if open_positions>=s.max_open_positions:reasons.append("CANARY_OPEN_POSITION_LIMIT")
        return CanaryBudgetDecision(not reasons,min(requested_capital,s.canary_capital_limit) if not reasons else 0,min(requested_notional,s.max_position_notional) if not reasons else 0,tuple(reasons))
