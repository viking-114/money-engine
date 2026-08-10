from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class BorrowQuote:
    asset:str;borrowable:bool;available_quantity:float;borrow_apr:float;borrow_interval_hours:float;utilization_pct:float|None;borrow_cap:float|None;recall_constraints:str|None;collateral_requirement_pct:float;source:str
@dataclass(frozen=True)
class BorrowAssessment:
    executable:bool;classification:str;estimated_cost_pct:float|None;reason:str;quote:BorrowQuote|None

def assess_borrow(asset:str,notional:float,spot_price:float,holding_hours:float,quote:BorrowQuote|None=None)->BorrowAssessment:
    if quote is None:return BorrowAssessment(False,"THEORETICAL",None,"reliable borrow data unavailable",None)
    required=notional/spot_price
    if not quote.borrowable or quote.available_quantity<required:return BorrowAssessment(False,"NON_EXECUTABLE",None,"asset borrow unavailable or below required quantity",quote)
    cost=quote.borrow_apr*holding_hours/8760
    return BorrowAssessment(True,"EXECUTABLE",cost,"borrow capacity verified",quote)
