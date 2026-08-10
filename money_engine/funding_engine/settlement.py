from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime

@dataclass(frozen=True)
class SettlementResult:
    exchange:str;timestamp:datetime;realized_rate:float;settlement_asset:str;settlement_notional:float;amount:float;reference_type:str;interval_hours:float

class FundingSettlementRule:
    exchange="base";reference_type="mark"
    def settle(self,when:datetime,rate:float,notional:float,interval_hours:float,settlement_asset:str,cap:float|None=None,floor:float|None=None)->SettlementResult:
        realized=min(cap,rate) if cap is not None else rate;realized=max(floor,realized) if floor is not None else realized
        return SettlementResult(self.exchange,when,realized,settlement_asset,notional,notional*realized,self.reference_type,interval_hours)
class BinanceFundingSettlement(FundingSettlementRule):exchange="binance";reference_type="mark/index"
class BybitFundingSettlement(FundingSettlementRule):exchange="bybit";reference_type="mark/index"
class OKXFundingSettlement(FundingSettlementRule):exchange="okx";reference_type="mark/index"
class HyperliquidFundingSettlement(FundingSettlementRule):exchange="hyperliquid";reference_type="mark/oracle"

RULES={x.exchange:x() for x in (BinanceFundingSettlement,BybitFundingSettlement,OKXFundingSettlement,HyperliquidFundingSettlement)}
def settlement_rule(exchange:str)->FundingSettlementRule:
    if exchange not in RULES:raise ValueError(f"unsupported funding settlement exchange: {exchange}")
    return RULES[exchange]
