from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from money_engine.models import OrderBookSnapshot


@dataclass(frozen=True)
class ExecutionEstimate:
    side: Literal["buy", "sell"]
    requested_notional: float
    filled_notional: float
    filled_quantity: float
    weighted_average_price: float | None
    reference_price: float | None
    slippage_pct: float | None
    depth_consumed_pct: float
    fill_ratio: float
    insufficient_liquidity: bool


def estimate_execution(book: OrderBookSnapshot, side: Literal["buy", "sell"], notional: float) -> ExecutionEstimate:
    if notional <= 0: raise ValueError("notional must be positive")
    levels = book.asks if side == "buy" else book.bids
    reference = levels[0].price if levels else None
    remaining = notional; spent = 0.0; quantity = 0.0; used = 0
    for level in levels:
        capacity = level.price * level.quantity
        take = min(remaining, capacity)
        quantity += take / level.price; spent += take; remaining -= take; used += 1
        if remaining <= 1e-9: break
    average = spent / quantity if quantity else None
    if average and reference:
        slip = ((average / reference - 1) if side == "buy" else (1 - average / reference)) * 100
    else: slip = None
    ratio = min(1.0, spent / notional)
    return ExecutionEstimate(side, notional, spent, quantity, average, reference, slip, used / len(levels) * 100 if levels else 0.0, ratio, ratio < 0.999999)

