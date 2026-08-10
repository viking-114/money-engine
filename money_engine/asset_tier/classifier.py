from __future__ import annotations
from dataclasses import dataclass
from money_engine.config.settings import AssetTierSettings

@dataclass(frozen=True)
class TierAssessment:
    tier:str;reasons:tuple[str,...]

def classify_asset(symbol:str,venue_count:int,volume:float|None,open_interest:float|None,spread_pct:float|None,funding_stable:bool,market_age_days:float|None,settings:AssetTierSettings)->TierAssessment:
    liquid=(volume or 0)>=settings.minimum_selective_volume and (open_interest or 0)>=settings.minimum_selective_open_interest and spread_pct is not None and spread_pct<=settings.maximum_selective_spread_pct
    mature=market_age_days is None or market_age_days>=180
    if symbol in settings.core_assets and liquid and funding_stable:return TierAssessment("TIER_A_CORE",("core identity","strict liquidity passed"))
    if symbol in settings.selective_assets and liquid and funding_stable and mature:return TierAssessment("TIER_B_SELECTIVE",("approved selective identity","strict liquidity/stability passed"))
    if venue_count>=settings.minimum_selective_venues and liquid and funding_stable and mature:return TierAssessment("TIER_B_SELECTIVE",("multi-venue","liquidity/stability passed"))
    reasons=[]
    if venue_count<settings.minimum_selective_venues:reasons.append("limited venue coverage")
    if not liquid:reasons.append("selective liquidity threshold failed")
    if not funding_stable:reasons.append("unstable or insufficient funding history")
    if not mature:reasons.append("young market")
    return TierAssessment("TIER_C_EXPERIMENTAL",tuple(reasons))
