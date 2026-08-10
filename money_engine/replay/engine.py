from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from money_engine.config import Settings
from money_engine.models import MarketObservation, OrderBookLevel, OrderBookSnapshot, ScanResult
from money_engine.opportunity_engine import build_opportunities
from money_engine.shadow_engine import ShadowEngine
from money_engine.storage import Repository


@dataclass(frozen=True)
class ReplayResult:
    scans: int; trades: int; closed_trades: int; pnl: float; fees: float; slippage: float; funding: float
    max_drawdown: float; win_rate: float; profit_factor: float | None; prediction_error: float


class ReplayEngine:
    def __init__(self, repository: Repository, settings: Settings) -> None: self.repo=repository; self.settings=settings

    def run(self, start: datetime | None=None, end: datetime | None=None, replay_id: str | None=None) -> ReplayResult:
        portfolio_id=replay_id or f"replay-{uuid.uuid4().hex[:10]}"; shadow=ShadowEngine(self.repo,self.settings,portfolio_id)
        histories={}; scans=[x for x in self.repo.scans_between(start,end) if x.get("engine_version")!="0.1.0"]
        for row in scans:
            payload=self.repo.scan_payload(row["scan_id"]); observations=[_observation(x) for x in payload["observations"]]; books=[_book(x) for x in payload["order_books"]]
            timestamp=datetime.fromisoformat(row["completed_at"])
            opportunities=build_opportunities(observations,timestamp,self.settings,order_books=books,history=histories)
            scan=ScanResult(row["scan_id"],datetime.fromisoformat(row["started_at"]),timestamp,tuple(observations),tuple(opportunities),{},tuple(books),())
            shadow.process(scan)
            for observation in observations:
                if observation.market_type=="perp" and observation.funding_rate is not None:
                    key=(observation.exchange,observation.base_asset,observation.quote_asset); histories.setdefault(key,{"funding":[],"basis":[]})["funding"].append(observation.funding_rate)
            spots={(x.exchange,x.base_asset,x.quote_asset):x for x in observations if x.market_type=="spot"}
            for observation in observations:
                spot=spots.get((observation.exchange,observation.base_asset,observation.quote_asset))
                if observation.market_type=="perp" and spot and spot.price and observation.price:
                    histories[(observation.exchange,observation.base_asset,observation.quote_asset)]["basis"].append((observation.price/spot.price-1)*100)
        positions=self.repo.all_positions(portfolio_id); closed=[x for x in positions if x["state"]=="CLOSED"]
        pnls=[float(x["realized_net_pnl"] or 0) for x in closed]; cumulative=peak=drawdown=0.0
        for pnl in pnls: cumulative+=pnl; peak=max(peak,cumulative); drawdown=max(drawdown,peak-cumulative)
        wins=[x for x in pnls if x>0]; losses=[-x for x in pnls if x<0]; predicted=sum(float(x["predicted_net_return"] or 0) for x in closed)
        return ReplayResult(len(scans),len(positions),len(closed),sum(pnls),sum(float(x["fees"] or 0) for x in positions),sum(float(x["slippage"] or 0) for x in positions),sum(float(x["funding_pnl"] or 0) for x in positions),drawdown,len(wins)/len(closed)*100 if closed else 0.0,sum(wins)/sum(losses) if losses else None,sum(pnls)-predicted)


def _observation(x:dict)->MarketObservation:
    x=dict(x); x["timestamp"]=datetime.fromisoformat(x["timestamp"])
    if x.get("next_funding_time"): x["next_funding_time"]=datetime.fromisoformat(x["next_funding_time"])
    for key in ("exchange_timestamp","local_receive_timestamp"):
        if x.get(key):x[key]=datetime.fromisoformat(x[key])
    return MarketObservation(**x)


def _book(x:dict)->OrderBookSnapshot:
    x=dict(x); x["timestamp"]=datetime.fromisoformat(x["timestamp"])
    for key in ("exchange_timestamp","local_receive_timestamp"):
        if x.get(key):x[key]=datetime.fromisoformat(x[key])
    x["bids"]=tuple(OrderBookLevel(**v) for v in x["bids"]); x["asks"]=tuple(OrderBookLevel(**v) for v in x["asks"]); return OrderBookSnapshot(**x)
