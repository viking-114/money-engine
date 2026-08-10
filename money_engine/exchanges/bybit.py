from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from money_engine.models import MarketObservation, OrderBookSnapshot, utc_now

from .base import ExchangeAdapter, make_book, number


class BybitAdapter(ExchangeAdapter):
    name = "bybit"
    BASE = "https://api.bybit.com"

    async def fetch_observations(self) -> list[MarketObservation]:
        spot_i, perp_i, spot_t, perp_t = await asyncio.gather(
            self.http.request_json("GET", f"{self.BASE}/v5/market/instruments-info", params={"category": "spot", "limit": 1000}),
            self.http.request_json("GET", f"{self.BASE}/v5/market/instruments-info", params={"category": "linear", "limit": 1000}),
            self.http.request_json("GET", f"{self.BASE}/v5/market/tickers", params={"category": "spot"}),
            self.http.request_json("GET", f"{self.BASE}/v5/market/tickers", params={"category": "linear"}),
        )
        self._check(spot_i); self._check(perp_i); self._check(spot_t); self._check(perp_t)
        sm = {x["symbol"]: x for x in spot_i["result"]["list"] if x["quoteCoin"] in self.quote_assets and x["status"] == "Trading"}
        st = {x["symbol"]: x for x in spot_t["result"]["list"]}; pt = {x["symbol"]: x for x in perp_t["result"]["list"]}
        perps = [x for x in perp_i["result"]["list"] if x["quoteCoin"] in self.quote_assets and x["status"] == "Trading" and x["symbol"] in sm]
        perps = self.select(perps, lambda x: x["symbol"], lambda x: number(pt.get(x["symbol"], {}).get("turnover24h")) or 0)
        spot_depths = await asyncio.gather(*(self.http.request_json("GET", f"{self.BASE}/v5/market/orderbook", params={"category": "spot", "symbol": x["symbol"], "limit": self.order_book_levels}) for x in perps), return_exceptions=True)
        perp_depths = await asyncio.gather(*(self.http.request_json("GET", f"{self.BASE}/v5/market/orderbook", params={"category": "linear", "symbol": x["symbol"], "limit": self.order_book_levels}) for x in perps), return_exceptions=True)
        now = utc_now(); out: list[MarketObservation] = []
        self.order_books = []
        for meta, sdepth, pdepth in zip(perps, spot_depths, perp_depths):
            sym = meta["symbol"]; base = meta["baseCoin"]; quote = meta["quoteCoin"]; s = st.get(sym, {}); p = pt.get(sym, {})
            sb, sa, pb, pa = map(number, (s.get("bid1Price"), s.get("ask1Price"), p.get("bid1Price"), p.get("ask1Price")))
            mark = number(p.get("markPrice")); oi = number(p.get("openInterest")); oi_usd = oi * mark if oi and mark else None
            out.extend([
                MarketObservation(self.name, sym, base, quote, "spot", _mid(sb, sa) or number(s.get("lastPrice")), sb, sa, volume_24h=number(s.get("turnover24h")), timestamp=now,settlement_asset=quote,collateral_asset=quote,market_id=sym,local_receive_timestamp=now),
                MarketObservation(self.name, sym, base, quote, "perp", _mid(pb, pa) or mark, pb, pa, mark_price=mark, index_price=number(p.get("indexPrice")),
                    funding_rate=number(p.get("fundingRate")), funding_interval_hours=(number(meta.get("fundingInterval")) or 480) / 60,
                    next_funding_time=_ms_time(p.get("nextFundingTime")), open_interest=oi_usd, volume_24h=number(p.get("turnover24h")), timestamp=now,settlement_asset=quote,collateral_asset=quote,market_id=sym,local_receive_timestamp=now),
            ])
            if isinstance(sdepth, dict) and sdepth.get("retCode") == 0:
                b = sdepth["result"]; self.order_books.append(make_book(self.name,sym,base,quote,"spot",b.get("b"),b.get("a"),timestamp=now,exchange_timestamp=_ms_time(b.get("ts")),sequence_id=b.get("u") or b.get("seq")))
            if isinstance(pdepth, dict) and pdepth.get("retCode") == 0:
                b = pdepth["result"]; self.order_books.append(make_book(self.name,sym,base,quote,"perp",b.get("b"),b.get("a"),timestamp=now,exchange_timestamp=_ms_time(b.get("ts")),sequence_id=b.get("u") or b.get("seq")))
        return out

    @staticmethod
    def _check(payload: dict) -> None:
        if payload.get("retCode") != 0:
            raise RuntimeError(f"Bybit API error {payload.get('retCode')}: {payload.get('retMsg')}")


def _mid(bid: float | None, ask: float | None) -> float | None:
    return (bid + ask) / 2 if bid and ask else None


def _ms_time(value: object) -> datetime | None:
    parsed = number(value)
    return datetime.fromtimestamp(parsed / 1000, UTC) if parsed else None
