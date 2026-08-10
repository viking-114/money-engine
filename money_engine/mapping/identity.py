from __future__ import annotations
from dataclasses import dataclass

from money_engine.models import MarketObservation
from .symbols import map_contract

@dataclass(frozen=True)
class IdentityAssessment:
    canonical_asset:str;confident:bool;hard_reject:bool;reasons:tuple[str,...];evidence:dict[str,str|float|None]

def assess_identity(spot:MarketObservation,perp:MarketObservation)->IdentityAssessment:
    sm=map_contract(spot.base_asset,spot.contract_multiplier);pm=map_contract(perp.base_asset,perp.contract_multiplier);reasons=[]
    if not spot.mapping_confident or not perp.mapping_confident or not sm.confident or not pm.confident:reasons.append("MAPPING_UNCERTAIN")
    if sm.canonical_base!=pm.canonical_base:reasons.append("TOKEN_IDENTITY_MISMATCH")
    if spot.chain and perp.chain and spot.chain!=perp.chain and not spot.contract_address:reasons.append("CROSS_CHAIN_IDENTITY_UNVERIFIED")
    if spot.contract_address and perp.contract_address and spot.contract_address.lower()!=perp.contract_address.lower():reasons.append("CONTRACT_ADDRESS_MISMATCH")
    evidence={"spot_market_id":spot.market_id,"perp_market_id":perp.market_id,"spot_chain":spot.chain,"perp_chain":perp.chain,"spot_contract":spot.contract_address,"perp_contract":perp.contract_address,"spot_multiplier":spot.contract_multiplier,"perp_multiplier":perp.contract_multiplier}
    return IdentityAssessment(sm.canonical_base,not reasons,bool(reasons),tuple(reasons),evidence)
