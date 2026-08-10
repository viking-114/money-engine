from __future__ import annotations
import statistics
from dataclasses import dataclass

@dataclass(frozen=True)
class ExtremeFundingAssessment:
    score:float;median_across_venues:float;venue_deviation:float;historical_z_score:float;classification:str;flags:tuple[str,...]

def assess_extreme_funding(current:float,history:list[float],venue_rates:list[float],funding_volatility:float,flip_frequency:float,spot_volume:float|None,perp_volume:float|None,open_interest:float|None,basis_pct:float)->ExtremeFundingAssessment:
    venue_median=statistics.median(venue_rates) if venue_rates else current;deviation=abs(current-venue_median)
    hist_mean=statistics.fmean(history) if history else current;scale=max(funding_volatility,abs(hist_mean)*.1,1e-7);z=abs(current-hist_mean)/scale
    liquidity_penalty=20 if not spot_volume or spot_volume<5_000_000 else 0;oi_penalty=10 if not open_interest or open_interest<500_000 else 0
    divergence_score=min(35,deviation/max(abs(venue_median),1e-6)*20);score=min(100,z*12+flip_frequency*25+divergence_score+liquidity_penalty+oi_penalty+min(15,abs(basis_pct)*5))
    flags=[]
    if divergence_score>=20:flags.append("VENUE_FUNDING_DIVERGENCE")
    if score>=80:classification="HARD_REJECT";flags.append("EXTREME_FUNDING_NONLINEAR")
    elif score>=55:classification="SHADOW_ONLY";flags.append("EXTREME_FUNDING_ELEVATED")
    else:classification="NORMAL"
    return ExtremeFundingAssessment(score,venue_median,deviation,z,classification,tuple(flags))
