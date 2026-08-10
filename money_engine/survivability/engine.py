from __future__ import annotations
from dataclasses import dataclass
from money_engine.config import Settings
from money_engine.liquidity import estimate_execution
from money_engine.mapping import assess_identity
from money_engine.models import MarketObservation,OrderBookSnapshot
from money_engine.order_book_integrity import validate_book

@dataclass(frozen=True)
class SurvivabilityAssessment:
    score:int;hard_rejects:tuple[str,...];warnings:tuple[str,...];exit_fill_ratio:float;can_exit:bool

def assess_survivability(spot:MarketObservation,perp:MarketObservation,spot_book:OrderBookSnapshot|None,perp_book:OrderBookSnapshot|None,settings:Settings,notional:float,secondary_venue_exists:bool,exchange_degraded:bool=False)->SurvivabilityAssessment:
    hard=[];warnings=[]
    identity=assess_identity(spot,perp)
    hard.extend(identity.reasons)
    if not spot.trading_enabled:hard.append("SPOT_MARKET_SUSPENDED")
    if not perp.open_enabled:hard.append("PERP_OPEN_DISABLED")
    if not perp.close_enabled:hard.append("PERP_CLOSE_DISABLED")
    if exchange_degraded:hard.append("CIRCUIT_BREAKER_ACTIVE")
    if spot.withdrawal_enabled is False:hard.append("SPOT_ASSET_NON_TRANSFERABLE")
    if spot_book is None or perp_book is None:hard.append("NO_EXECUTABLE_BOOK")
    ratios=[]
    for book,side in ((spot_book,"sell"),(perp_book,"buy")):
        if book:
            integrity=validate_book(book)
            if not integrity.valid:hard.append("CORRUPTED_OR_GAPPED_ORDER_BOOK")
            fill=estimate_execution(book,side,notional);ratios.append(fill.fill_ratio)
            if fill.fill_ratio<settings.survivability.minimum_exit_fill_ratio:hard.append("INSUFFICIENT_EXIT_LIQUIDITY")
    if perp.mark_price and perp.index_price:
        divergence=abs(perp.mark_price/perp.index_price-1)*100
        if divergence>settings.survivability.max_index_mark_divergence_pct:hard.append("INDEX_OR_ORACLE_QUALITY_CRITICAL")
    else:warnings.append("INDEX_QUALITY_UNVERIFIED")
    if not secondary_venue_exists:warnings.append("NO_SECONDARY_VENUE")
    if spot.deposit_enabled is None or spot.withdrawal_enabled is None:warnings.append("TRANSFER_STATUS_UNVERIFIED")
    score=max(0,100-25*len(set(hard))-5*len(set(warnings)));ratio=min(ratios,default=0)
    return SurvivabilityAssessment(score,tuple(dict.fromkeys(hard)),tuple(dict.fromkeys(warnings)),ratio,not hard)
