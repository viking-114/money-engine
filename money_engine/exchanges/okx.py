from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from money_engine.models import MarketObservation, OrderBookSnapshot, utc_now

from .base import ExchangeAdapter, make_book, number


class OkxAdapter(ExchangeAdapter):
    name = "okx"
    BASE = "https://www.okx.com"

    async def fetch_observations(self) -> list[MarketObservation]:
        spot_i, swap_i, spot_t, swap_t, marks, oi = await asyncio.gather(
            self._get("/api/v5/public/instruments", {"instType": "SPOT"}), self._get("/api/v5/public/instruments", {"instType": "SWAP"}),
            self._get("/api/v5/market/tickers", {"instType": "SPOT"}), self._get("/api/v5/market/tickers", {"instType": "SWAP"}),
            self._get("/api/v5/public/mark-price", {"instType": "SWAP"}), self._get("/api/v5/public/open-interest", {"instType": "SWAP"}),
        )
        sm = {x["instId"]: x for x in spot_i if x["quoteCcy"] in self.quote_assets and x["state"] == "live"}
        st = {x["instId"]: x for x in spot_t}; pt = {x["instId"]: x for x in swap_t}; marks_d = {x["instId"]: x for x in marks}; oi_d = {x["instId"]: x for x in oi}
        perps = [x for x in swap_i if x["settleCcy"] in self.quote_assets and x["state"] == "live" and x["ctType"] == "linear" and x["instId"].removesuffix("-SWAP") in sm]
        selected = self.select(perps, lambda x: x["instId"], lambda x: number(pt.get(x["instId"], {}).get("volCcy24h")) or 0)
        funding_payloads = await asyncio.gather(*(self._get("/api/v5/public/funding-rate", {"instId": x["instId"]}) for x in selected), return_exceptions=True)
        spot_depths = await asyncio.gather(*(self._get("/api/v5/market/books", {"instId": x["instId"].removesuffix("-SWAP"), "sz": str(self.order_book_levels)}) for x in selected), return_exceptions=True)
        perp_depths = await asyncio.gather(*(self._get("/api/v5/market/books", {"instId": x["instId"], "sz": str(self.order_book_levels)}) for x in selected), return_exceptions=True)
        now = utc_now(); out: list[MarketObservation] = []
        self.order_books = []
        for meta, funding_result, sdepth, pdepth in zip(selected, funding_payloads, spot_depths, perp_depths):
            inst = meta["instId"]; spot_id = inst.removesuffix("-SWAP"); s = st.get(spot_id, {}); p = pt.get(inst, {}); mark_d = marks_d.get(inst, {}); oid = oi_d.get(inst, {})
            funding = funding_result[0] if isinstance(funding_result, list) and funding_result else {}
            sb, sa, pb, pa = map(number, (s.get("bidPx"), s.get("askPx"), p.get("bidPx"), p.get("askPx")))
            mark = number(mark_d.get("markPx")); quote = meta["settleCcy"]; base = spot_id.rsplit("-", 1)[0]
            vol = number(p.get("volCcy24h")); last = number(p.get("last")); oi_base = number(oid.get("oiCcy")); oi_usd = oi_base * (mark or last) if oi_base and (mark or last) else None
            interval = _interval_hours(funding.get("fundingTime"), funding.get("nextFundingTime"))
            out.extend([
                MarketObservation(self.name, spot_id, base, quote, "spot", _mid(sb, sa) or number(s.get("last")), sb, sa, volume_24h=number(s.get("volCcy24h")), timestamp=now,settlement_asset=quote,collateral_asset=quote,market_id=spot_id,local_receive_timestamp=now),
                MarketObservation(self.name, inst, base, quote, "perp", _mid(pb, pa) or mark, pb, pa, mark_price=mark, index_price=None,
                    funding_rate=number(funding.get("fundingRate")), funding_interval_hours=interval, next_funding_time=_ms_time(funding.get("nextFundingTime")),
                    open_interest=oi_usd, volume_24h=(vol * last if vol and last else None), timestamp=now,settlement_asset=quote,collateral_asset=quote,market_id=inst,local_receive_timestamp=now),
            ])
            if isinstance(sdepth, list) and sdepth:
                self.order_books.append(make_book(self.name,spot_id,base,quote,"spot",sdepth[0].get("bids"),sdepth[0].get("asks"),timestamp=now,exchange_timestamp=_ms_time(sdepth[0].get("ts"))))
            if isinstance(pdepth, list) and pdepth:
                self.order_books.append(make_book(self.name,inst,base,quote,"perp",pdepth[0].get("bids"),pdepth[0].get("asks"),timestamp=now,exchange_timestamp=_ms_time(pdepth[0].get("ts"))))
        return out

    async def _get(self, path: str, params: dict[str, str]) -> list[dict]:
        payload = await self.http.request_json("GET", f"{self.BASE}{path}", params=params)
        if payload.get("code") != "0":
            raise RuntimeError(f"OKX API error {payload.get('code')}: {payload.get('msg')}")
        return payload["data"]


def _mid(bid: float | None, ask: float | None) -> float | None:
    return (bid + ask) / 2 if bid and ask else None


def _ms_time(value: object) -> datetime | None:
    parsed = number(value)
    return datetime.fromtimestamp(parsed / 1000, UTC) if parsed else None


def _interval_hours(current: object, nxt: object) -> float | None:
    a, b = number(current), number(nxt)
    return (b - a) / 3_600_000 if a and b and b > a else None
