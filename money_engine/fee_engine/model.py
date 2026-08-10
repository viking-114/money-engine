from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from money_engine.config import FeeSettings


@dataclass(frozen=True)
class FeeModel:
    settings: FeeSettings

    def rate_pct(self, market: Literal["spot", "perp"], liquidity: Literal["maker", "taker"] = "taker") -> float:
        return float(getattr(self.settings, f"{market}_{liquidity}_fee_pct"))

    def charge(self, notional: float, market: Literal["spot", "perp"], liquidity: Literal["maker", "taker"] = "taker") -> float:
        return notional * self.rate_pct(market, liquidity) / 100

    @property
    def source(self) -> str: return self.settings.fee_source
