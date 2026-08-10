from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from money_engine.models import MarketObservation, OrderBookSnapshot, utc_now

from .base import ExchangeAdapter, make_book, number


class BinanceAdapter(ExchangeAdapter):
    name = "binance"
    SPOT = "https://api.binance.com"
    PERP = "https://fapi.binance.com"

    async def fetch_observations(self) -> list[MarketObservation]:
        spot_info, spot_books, spot_stats, perp_info, perp_books, perp_stats, premiums, funding_info = await asyncio.gather(
            self.http.request_json("GET", f"{self.SPOT}/api/v3/exchangeInfo"),
            self.http.request_json("GET", f"{self.SPOT}/api/v3/ticker/bookTicker"),
            self.http.request_json("GET", f"{self.SPOT}/api/v3/ticker/24hr"),
            self.http.request_json("GET", f"{self.PERP}/fapi/v1/exchangeInfo"),
            self.http.request_json("GET", f"{self.PERP}/fapi/v1/ticker/bookTicker"),
            self.http.request_json("GET", f"{self.PERP}/fapi/v1/ticker/24hr"),
            self.http.request_json("GET", f"{self.PERP}/fapi/v1/premiumIndex"),
            self.http.request_json("GET", f"{self.PERP}/fapi/v1/fundingInfo"),
        )
        sb = {x["symbol"]: x for x in spot_books}; ss = {x["symbol"]: x for x in spot_stats}
        pb = {x["symbol"]: x for x in perp_books}; ps = {x["symbol"]: x for x in perp_stats}; pm = {x["symbol"]: x for x in premiums}
        adjusted_intervals = {x["symbol"]: number(x.get("fundingIntervalHours")) for x in funding_info}
        spot_markets = {x["symbol"]: x for x in spot_info["symbols"] if x["status"] == "TRADING" and x["quoteAsset"] in self.quote_assets and x.get("isSpotTradingAllowed", True)}
        perps = [x for x in perp_info["symbols"] if x["status"] == "TRADING" and x.get("contractType") == "PERPETUAL" and x["quoteAsset"] in self.quote_assets]
        perps = [x for x in perps if x["symbol"] in spot_markets]
        selected = self.select(perps, lambda x: x["symbol"], lambda x: number(ps.get(x["symbol"], {}).get("quoteVolume")) or 0)
        oi_payloads = await asyncio.gather(*(
            self.http.request_json("GET", f"{self.PERP}/fapi/v1/openInterest", params={"symbol": x["symbol"]})
            for x in selected
        ), return_exceptions=True)
        spot_depths = await asyncio.gather(*(self.http.request_json("GET", f"{self.SPOT}/api/v3/depth", params={"symbol": x["symbol"], "limit": self.order_book_levels}) for x in selected), return_exceptions=True)
        perp_depths = await asyncio.gather(*(self.http.request_json("GET", f"{self.PERP}/fapi/v1/depth", params={"symbol": x["symbol"], "limit": self.order_book_levels}) for x in selected), return_exceptions=True)
        now = utc_now(); observations: list[MarketObservation] = []
        self.order_books = []
        for meta, oi_payload, sdepth, pdepth in zip(selected, oi_payloads, spot_depths, perp_depths):
            symbol = meta["symbol"]; base = meta["baseAsset"]; quote = meta["quoteAsset"]
            sbook, sstat = sb.get(symbol, {}), ss.get(symbol, {})
            pbook, pstat, premium = pb.get(symbol, {}), ps.get(symbol, {}), pm.get(symbol, {})
            sbid, sask = number(sbook.get("bidPrice")), number(sbook.get("askPrice"))
            pbid, pask = number(pbook.get("bidPrice")), number(pbook.get("askPrice"))
            mark = number(premium.get("markPrice"))
            oi_base = number(oi_payload.get("openInterest")) if isinstance(oi_payload, dict) else None
            if isinstance(oi_payload, Exception):
                logging.getLogger("money_engine.exchange.binance").warning("open_interest_request_failed", extra={"exchange": self.name, "error": str(oi_payload)})
            observations.extend([
                MarketObservation(self.name, symbol, base, quote, "spot", _mid(sbid, sask) or number(sstat.get("lastPrice")), sbid, sask, volume_24h=number(sstat.get("quoteVolume")), timestamp=now,settlement_asset=quote,collateral_asset=quote,market_id=symbol,local_receive_timestamp=now),
                MarketObservation(self.name, symbol, base, quote, "perp", _mid(pbid, pask) or mark, pbid, pask,
                    mark_price=mark, index_price=number(premium.get("indexPrice")), funding_rate=number(premium.get("lastFundingRate")),
                    funding_interval_hours=adjusted_intervals.get(symbol) or 8.0, next_funding_time=_ms_time(premium.get("nextFundingTime")),
                    open_interest=(oi_base * mark if oi_base and mark else None), volume_24h=number(pstat.get("quoteVolume")), timestamp=now,
                    source_fields={"funding_interval_hours": "Binance fundingInfo adjustment or documented 8h default"},settlement_asset=quote,collateral_asset=quote,market_id=symbol,local_receive_timestamp=now),
            ])
            if isinstance(sdepth, dict): self.order_books.append(make_book(self.name,symbol,base,quote,"spot",sdepth.get("bids"),sdepth.get("asks"),timestamp=now,sequence_id=sdepth.get("lastUpdateId")))
            if isinstance(pdepth, dict): self.order_books.append(make_book(self.name,symbol,base,quote,"perp",pdepth.get("bids"),pdepth.get("asks"),timestamp=now,sequence_id=pdepth.get("lastUpdateId")))
        return observations


def _mid(bid: float | None, ask: float | None) -> float | None:
    return (bid + ask) / 2 if bid and ask else None


def _ms_time(value: object) -> datetime | None:
    parsed = number(value)
    return datetime.fromtimestamp(parsed / 1000, UTC) if parsed and parsed > 0 else None
