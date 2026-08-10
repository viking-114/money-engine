from __future__ import annotations

from abc import ABC, abstractmethod

from money_engine.market_data import PublicHttpClient
from money_engine.models import Coverage, MarketObservation, OrderBookLevel, OrderBookSnapshot, utc_now


def number(value: object) -> float | None:
    try:
        result = float(value)  # type: ignore[arg-type]
        return result if result == result else None
    except (TypeError, ValueError):
        return None


class ExchangeAdapter(ABC):
    name: str

    def __init__(self, http: PublicHttpClient, quote_assets: tuple[str, ...], max_symbols: int) -> None:
        self.http = http
        self.quote_assets = quote_assets
        self.max_symbols = max_symbols
        self.universe_mode = "top_n"
        self.whitelist: tuple[str, ...] = ()
        self.blacklist: tuple[str, ...] = ()
        self.order_book_levels = 50
        self.order_books: list[OrderBookSnapshot] = []
        self.coverage = Coverage(self.name, 0, 0, 0, {}, "top_n")

    def configure_universe(self, mode: str, whitelist: tuple[str, ...], blacklist: tuple[str, ...], order_book_levels: int) -> None:
        if mode not in {"full", "top_n", "whitelist", "blacklist"}:
            raise ValueError(f"unsupported universe mode: {mode}")
        self.universe_mode = mode; self.whitelist = whitelist; self.blacklist = blacklist; self.order_book_levels = order_book_levels

    def select(self, candidates: list, symbol_getter, volume_getter) -> list:
        candidates = [x for x in candidates if symbol_getter(x) not in self.blacklist]
        available = len(candidates)
        if self.universe_mode == "whitelist":
            selected = [x for x in candidates if symbol_getter(x) in self.whitelist]
        elif self.universe_mode == "full" or self.universe_mode == "blacklist":
            selected = candidates
        else:
            candidates.sort(key=volume_getter, reverse=True); selected = candidates[: self.max_symbols]
        self.coverage = Coverage(self.name, available, len(selected), available - len(selected), {"universe_limit": max(0, available - len(selected))}, self.universe_mode)
        return selected


def levels(rows: object) -> tuple[OrderBookLevel, ...]:
    if not isinstance(rows, list):
        return ()
    result = []
    for row in rows:
        if isinstance(row, (list, tuple)) and len(row) >= 2:
            price, qty = number(row[0]), number(row[1])
            if price and qty and price > 0 and qty > 0:
                result.append(OrderBookLevel(price, qty))
    return tuple(result)


def make_book(exchange:str,symbol:str,base:str,quote:str,market_type,raw_bids,raw_asks,*,timestamp=None,exchange_timestamp=None,sequence_id=None)->OrderBookSnapshot:
    received=timestamp or utc_now();bids=levels(raw_bids);asks=levels(raw_asks);valid=bool(bids and asks and bids[0].price<asks[0].price)
    latency=(received-exchange_timestamp).total_seconds()*1000 if exchange_timestamp else None
    return OrderBookSnapshot(exchange,symbol,base,quote,market_type,bids,asks,received,exchange_timestamp,received,latency,int(sequence_id) if sequence_id is not None else None,"BOOK_VALID" if valid else "BOOK_GAPPED",None if valid else "empty or crossed REST snapshot")

    @abstractmethod
    async def fetch_observations(self) -> list[MarketObservation]:
        raise NotImplementedError
