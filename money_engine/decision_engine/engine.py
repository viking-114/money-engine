from __future__ import annotations

from dataclasses import dataclass

from money_engine.config import Settings


@dataclass(frozen=True)
class EntryDecision:
    approved:bool
    reasons:tuple[str,...]
    decision_type:str
    opportunity_key:tuple[str,str,str,str]


class DecisionEngine:
    """Shared opportunity gate used before either Shadow or future Live execution adapters."""
    def __init__(self,settings:Settings)->None:self.settings=settings

    def evaluate_entry(self,opportunity)->EntryDecision:
        formal=set(self.settings.economic_validation.formal_exchanges);reasons=[]
        if opportunity.filtered:reasons.append("RISK_FILTERED")
        if not opportunity.economic_qualified:reasons.append("ECONOMIC_NOT_QUALIFIED")
        if opportunity.asset_tier not in ("TIER_A_CORE","TIER_B_SELECTIVE"):reasons.append("TIER_NOT_FORMAL")
        if opportunity.spot_exchange not in formal or opportunity.perp_exchange not in formal:reasons.append("VENUE_NOT_FORMAL")
        key=(opportunity.symbol,opportunity.quote_asset,opportunity.spot_exchange,opportunity.perp_exchange)
        return EntryDecision(not reasons,tuple(reasons),"ENTRY",key)
