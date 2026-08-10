from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class StablecoinAssessment:
    supported:bool;basis_pct:float|None;conversion_cost_pct:float;risk_flags:tuple[str,...];hard_reject:bool

def assess_stablecoins(spot_asset:str,settlement_asset:str,supported:tuple[str,...],conversion_cost_pct:float,max_depeg_pct:float,conversion_rate:float|None=None)->StablecoinAssessment:
    if spot_asset not in supported or settlement_asset not in supported:return StablecoinAssessment(False,None,0,("UNSUPPORTED_COLLATERAL_OR_SETTLEMENT_ASSET",),True)
    if spot_asset==settlement_asset:return StablecoinAssessment(True,0.0,0,(),False)
    if conversion_rate is None:return StablecoinAssessment(True,None,conversion_cost_pct,("STABLECOIN_CONVERSION_ESTIMATED",),False)
    basis=(conversion_rate-1)*100;flags=("STABLECOIN_DEPEG",) if abs(basis)>max_depeg_pct else ()
    return StablecoinAssessment(True,basis,conversion_cost_pct,flags,bool(flags))
