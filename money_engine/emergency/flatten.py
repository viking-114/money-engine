from __future__ import annotations
from dataclasses import asdict,dataclass
from money_engine.config import Settings
from money_engine.fee_engine import FeeModel
from money_engine.liquidity import estimate_execution
from money_engine.models import OrderBookSnapshot
from money_engine.order_book_integrity import validate_book

@dataclass(frozen=True)
class EmergencyFlattenResult:
    position_id:str;status:str;estimated_spot_exit_price:float|None;estimated_perp_exit_price:float|None;estimated_slippage:float;fees:float;basis_loss:float;funding_impact:float;total_emergency_loss:float
    def to_dict(self):return asdict(self)

def simulate_emergency_flatten(position:dict,books:dict[tuple[str,str,str,str],OrderBookSnapshot],settings:Settings)->EmergencyFlattenResult:
    s=books.get((position["spot_exchange"],position["symbol"],position["quote_asset"],"spot"));p=books.get((position["perp_exchange"],position["symbol"],position["quote_asset"],"perp"))
    if not s or not p or not validate_book(s).valid or not validate_book(p).valid:return EmergencyFlattenResult(position["position_id"],"CANNOT_FLATTEN",None,None,0,0,0,float(position.get("funding_pnl") or 0),0)
    sf=estimate_execution(s,"sell",float(position["spot_quantity"])*s.bids[0].price);pf=estimate_execution(p,"buy",float(position["perp_quantity"])*p.asks[0].price)
    status="CAN_FLATTEN" if not sf.insufficient_liquidity and not pf.insufficient_liquidity else "PARTIAL_FLATTEN" if sf.filled_notional or pf.filled_notional else "CANNOT_FLATTEN"
    fees=FeeModel(settings.costs.exchanges[position["spot_exchange"]]).charge(sf.filled_notional,"spot")+FeeModel(settings.costs.exchanges[position["perp_exchange"]]).charge(pf.filled_notional,"perp")
    basis=(float(position.get("entry_spot") or 0)-float(sf.weighted_average_price or 0))*float(position.get("spot_quantity") or 0)+(float(pf.weighted_average_price or 0)-float(position.get("entry_perp") or 0))*float(position.get("perp_quantity") or 0)
    slip=sf.filled_notional*(sf.slippage_pct or 0)/100+pf.filled_notional*(pf.slippage_pct or 0)/100;funding=float(position.get("funding_pnl") or 0)
    return EmergencyFlattenResult(position["position_id"],status,sf.weighted_average_price,pf.weighted_average_price,slip,fees,basis,funding,max(0,basis+fees+slip-funding))
