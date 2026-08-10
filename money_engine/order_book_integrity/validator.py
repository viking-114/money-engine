from __future__ import annotations
from dataclasses import dataclass
from money_engine.models import OrderBookSnapshot

@dataclass(frozen=True)
class BookIntegrityResult:
    state:str;valid:bool;reason:str|None

def validate_book(book:OrderBookSnapshot)->BookIntegrityResult:
    if book.integrity_state!="BOOK_VALID":return BookIntegrityResult(book.integrity_state,False,book.integrity_reason or "adapter marked book invalid")
    if not book.bids or not book.asks:return BookIntegrityResult("BOOK_GAPPED",False,"empty book side")
    if book.bids[0].price>=book.asks[0].price:return BookIntegrityResult("BOOK_GAPPED",False,"crossed or locked snapshot")
    if any(a.price<=b.price for a,b in zip(book.bids,book.bids[1:])):return BookIntegrityResult("BOOK_GAPPED",False,"bids not strictly descending")
    if any(a.price>=b.price for a,b in zip(book.asks,book.asks[1:])):return BookIntegrityResult("BOOK_GAPPED",False,"asks not strictly ascending")
    return BookIntegrityResult("BOOK_VALID",True,None)

class OrderBookSequenceTracker:
    def __init__(self):self.last:dict[tuple[str,str,str],int]={}
    def observe(self,book:OrderBookSnapshot)->BookIntegrityResult:
        structural=validate_book(book)
        if not structural.valid:return structural
        if book.sequence_id is None:return structural
        key=(book.exchange,book.symbol,book.market_type);previous=self.last.get(key);self.last[key]=book.sequence_id
        if previous is not None and book.sequence_id<=previous:return BookIntegrityResult("BOOK_GAPPED",False,"non-increasing sequence id")
        return structural
