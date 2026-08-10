from __future__ import annotations

import asyncio

from money_engine.models import MarketObservation, OrderBookLevel, OrderBookSnapshot, utc_now

from .base import ExchangeAdapter, make_book, number


class HyperliquidAdapter(ExchangeAdapter):
    name = "hyperliquid"
    URL = "https://api.hyperliquid.xyz/info"

    async def fetch_observations(self) -> list[MarketObservation]:
        perp_data, spot_data = await asyncio.gather(self._post("metaAndAssetCtxs"), self._post("spotMetaAndAssetCtxs"))
        meta, contexts = perp_data; spot_meta, spot_contexts = spot_data
        tokens = {x["index"]: x for x in spot_meta["tokens"]}
        spots: dict[str, tuple[dict, dict, str]] = {}
        for universe, ctx in zip(spot_meta["universe"], spot_contexts):
            base_token, quote_token = (tokens[i] for i in universe["tokens"])
            quote = quote_token["name"]
            if quote in self.quote_assets:
                spots[base_token["name"]] = (universe, ctx, quote)
        candidates = []
        for asset, ctx in zip(meta["universe"], contexts):
            if asset["name"] in spots:
                candidates.append((asset, ctx))
        selected = self.select(candidates, lambda x: x[0]["name"], lambda x: number(x[1].get("dayNtlVlm")) or 0)
        book_results = await asyncio.gather(*(self._post("l2Book", coin=x[0]["name"]) for x in selected), return_exceptions=True)
        spot_book_results = await asyncio.gather(*(self._post("l2Book", coin=spots[x[0]["name"]][0]["name"]) for x in selected), return_exceptions=True)
        now = utc_now(); out: list[MarketObservation] = []
        self.order_books = []
        for (asset, ctx), pbook_raw, sbook_raw in zip(selected, book_results, spot_book_results):
            base = asset["name"]; universe, sctx, quote = spots[base]
            pbid, pask = _book(pbook_raw); sbid, sask = _book(sbook_raw)
            mark = number(ctx.get("markPx")); mid = number(ctx.get("midPx")); smid = number(sctx.get("midPx"))
            oi = number(ctx.get("openInterest")); oi_usd = oi * mark if oi and mark else None
            mapping_confident = not universe["name"].startswith("@") or base == "HYPE"
            mapping_note = "native/explicit pair" if mapping_confident else "HIP-1 @id token name collision cannot be excluded"
            out.extend([
                MarketObservation(self.name, universe["name"], base, quote, "spot", _mid(sbid, sask) or smid, sbid, sask, volume_24h=number(sctx.get("dayNtlVlm")), timestamp=now, mapping_confident=mapping_confident, source_fields={"mapping":mapping_note},settlement_asset=quote,collateral_asset=quote,market_id=universe["name"],local_receive_timestamp=now),
                MarketObservation(self.name, base, base, quote, "perp", _mid(pbid, pask) or mid or mark, pbid, pask, mark_price=mark, index_price=number(ctx.get("oraclePx")),
                    funding_rate=number(ctx.get("funding")), funding_interval_hours=1.0, next_funding_time=None, open_interest=oi_usd,
                    volume_24h=number(ctx.get("dayNtlVlm")), timestamp=now, mapping_confident=mapping_confident, source_fields={"next_funding_time": "not provided by bulk public response","mapping":mapping_note},settlement_asset=quote,collateral_asset=quote,market_id=base,local_receive_timestamp=now),
            ])
            slevels = _book_levels(sbook_raw); plevels = _book_levels(pbook_raw)
            if slevels: self.order_books.append(OrderBookSnapshot(self.name, universe["name"], base, quote, "spot", slevels[0], slevels[1], now,local_receive_timestamp=now,integrity_state="BOOK_VALID" if slevels[0] and slevels[1] and slevels[0][0].price<slevels[1][0].price else "BOOK_GAPPED"))
            if plevels: self.order_books.append(OrderBookSnapshot(self.name, base, base, quote, "perp", plevels[0], plevels[1], now,local_receive_timestamp=now,integrity_state="BOOK_VALID" if plevels[0] and plevels[1] and plevels[0][0].price<plevels[1][0].price else "BOOK_GAPPED"))
        return out

    async def _post(self, kind: str, **fields: str):
        return await self.http.request_json("POST", self.URL, json={"type": kind, **fields})


def _book(payload: object) -> tuple[float | None, float | None]:
    if isinstance(payload, Exception) or not isinstance(payload, dict):
        return None, None
    levels = payload.get("levels", [[], []])
    return (number(levels[0][0].get("px")) if levels[0] else None, number(levels[1][0].get("px")) if levels[1] else None)


def _book_levels(payload: object) -> tuple[tuple[OrderBookLevel, ...], tuple[OrderBookLevel, ...]] | None:
    if isinstance(payload, Exception) or not isinstance(payload, dict): return None
    raw = payload.get("levels", [[], []]); sides = []
    for side in raw[:2]:
        parsed = []
        for row in side:
            px, size = number(row.get("px")), number(row.get("sz"))
            if px and size: parsed.append(OrderBookLevel(px, size))
        sides.append(tuple(parsed))
    return (sides[0], sides[1]) if len(sides) == 2 else None


def _mid(bid: float | None, ask: float | None) -> float | None:
    return (bid + ask) / 2 if bid and ask else None
