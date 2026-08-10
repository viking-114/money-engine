from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from money_engine.config import Settings
from money_engine.fee_engine import FeeModel
from money_engine.funding_engine import settlement_rule
from money_engine.liquidity import estimate_execution
from money_engine.models import Opportunity, ScanResult
from money_engine.storage import Repository
from money_engine.portfolio import PortfolioAllocator
from money_engine.economic_validation import evaluate_hold_vs_rotate
from money_engine.decision_engine import DecisionEngine
from money_engine.execution import ShadowExecution

from .state import PositionState, validate_transition


@dataclass(frozen=True)
class ShadowRunSummary:
    opened: int = 0
    closed: int = 0
    rejected: int = 0
    failed: int = 0
    funding_settlements: int = 0
    hold_decisions: int = 0
    rotate_decisions: int = 0


class ShadowEngine:
    """Simulation-only execution. This class has no authenticated clients or live order path."""
    def __init__(self, repository: Repository, settings: Settings, portfolio_id: str = "default") -> None:
        self.repo=repository; self.settings=settings; self.portfolio_id=portfolio_id
        self.decision_engine=DecisionEngine(settings);self.execution=ShadowExecution()
        self.repo.create_portfolio(portfolio_id,"Money Engine Shadow",settings.shadow.virtual_capital,datetime.now(UTC))

    def process(self, scan: ScanResult) -> ShadowRunSummary:
        active=self.repo.active_positions(self.portfolio_id); opened=closed=rejected=failed=settlements=holds=rotates=0
        opp_index={(x.symbol,x.quote_asset,x.spot_exchange,x.perp_exchange):x for x in scan.opportunities}
        obs={(x.exchange,x.base_asset,x.quote_asset,x.market_type):x for x in scan.observations}
        books={x.key():x for x in scan.order_books}
        for position in active:
            key=(position["symbol"],position["quote_asset"],position["spot_exchange"],position["perp_exchange"])
            opp=opp_index.get(key); position=self._expanded(position)
            settlements += self._settle_funding(position, obs, scan.completed_at)
            venues_down=position["spot_exchange"] in scan.exchange_errors or position["perp_exchange"] in scan.exchange_errors
            outage_too_long=False
            if venues_down:
                if not position.get("outage_since"):
                    position["outage_since"]=scan.completed_at.isoformat();position["updated_at"]=scan.completed_at.isoformat();self.repo.save_shadow_position(position)
                outage_too_long=(scan.completed_at-datetime.fromisoformat(position["outage_since"])).total_seconds()>=self.settings.shadow.exchange_outage_exit_seconds
                if not outage_too_long: continue
            elif position.get("outage_since"):
                position["outage_since"]=None;position["updated_at"]=scan.completed_at.isoformat();self.repo.save_shadow_position(position)
            reason=self._exit_reason(position,opp,scan,outage_too_long)
            if reason:
                if self._exit(position,reason,books,scan.completed_at): closed+=1
        active_count=len(self.repo.active_positions(self.portfolio_id))
        existing={(x["symbol"],x["quote_asset"],x["spot_exchange"],x["perp_exchange"]) for x in self.repo.active_positions(self.portfolio_id)}
        for opp in scan.opportunities:
            key=(opp.symbol,opp.quote_asset,opp.spot_exchange,opp.perp_exchange)
            decision=self.decision_engine.evaluate_entry(opp)
            if key in existing or not decision.approved: continue
            if active_count>=self.settings.shadow.max_open_positions:
                current_rows=self.repo.active_positions(self.portfolio_id);rotation_done=False
                for current_row in current_rows:
                    current_key=(current_row["symbol"],current_row["quote_asset"],current_row["spot_exchange"],current_row["perp_exchange"])
                    current_opp=opp_index.get(current_key)
                    if current_opp is None:continue
                    decision=evaluate_hold_vs_rotate(current_opp,opp,opp.best_horizon_days or 30,self.settings.economic_validation.rotate_risk_premium_pct)
                    self.repo.add_shadow_decision(scan.completed_at,decision.action,current_row["position_id"],opp.symbol,decision.__dict__)
                    if decision.action=="HOLD":holds+=1;continue
                    if self._exit(self._expanded(current_row),"ECONOMIC_ROTATE",books,scan.completed_at):
                        closed+=1;rotates+=1;active_count-=1;existing.discard(current_key);rotation_done=True;break
                if not rotation_done:continue
            all_positions=self.repo.all_positions(self.portfolio_id);closed_positions=[x for x in all_positions if x["state"]=="CLOSED"]
            daily_loss=sum(max(0,-float(x["realized_net_pnl"] or 0)) for x in closed_positions if str(x["closed_at"] or "").startswith(scan.completed_at.date().isoformat()))
            cumulative=peak=drawdown=0.0
            for item in closed_positions:cumulative+=float(item["realized_net_pnl"] or 0);peak=max(peak,cumulative);drawdown=max(drawdown,peak-cumulative)
            allocation=PortfolioAllocator(self.settings).allocate(opp,self.repo.active_positions(self.portfolio_id),daily_loss,drawdown)
            if not allocation.approved:continue
            result=self.execution.execute(decision,lambda:self._enter(opp,obs,books,scan.completed_at,allocation.notional))
            opened += result==PositionState.OPEN; rejected += result==PositionState.REJECTED; failed += result==PositionState.FAILED
            if result==PositionState.OPEN: active_count+=1; existing.add(key)
        self._mark_portfolio(scan.completed_at,books)
        return ShadowRunSummary(opened,closed,rejected,failed,settlements,holds,rotates)

    def _enter(self, opp: Opportunity, obs: dict, books: dict, now: datetime, notional:float|None=None) -> PositionState:
        pid=uuid.uuid4().hex; notional=notional or self.settings.shadow.trade_notional
        payload={"position_id":pid,"portfolio_id":self.portfolio_id,"state":PositionState.DETECTED,"symbol":opp.symbol,"quote_asset":opp.quote_asset,
            "spot_exchange":opp.spot_exchange,"perp_exchange":opp.perp_exchange,"notional":notional,"leverage":self.settings.shadow.perp_leverage,
            "detected_at":now.isoformat(),"opened_at":None,"closed_at":None,"entry_spot":None,"entry_perp":None,"exit_spot":None,"exit_perp":None,
            "spot_quantity":0.0,"perp_quantity":0.0,"entry_basis_pct":opp.basis_pct,"fees":0.0,"slippage":0.0,"funding_pnl":0.0,"basis_pnl":0.0,
            "realized_net_pnl":None,"predicted_gross_return":opp.holding_periods.get(f"{opp.best_horizon_days}d",{}).get("gross_funding_return_pct",0)*notional/100,
            "predicted_net_return":opp.holding_periods.get(f"{opp.best_horizon_days}d",{}).get("conservative_net_return_pct",0)*notional/100,"predicted_net_apr":opp.survival_adjusted_apr,
            "exit_reason":None,"updated_at":now.isoformat(),"last_funding_rate":opp.funding_rate,"funding_interval_hours":opp.funding_interval_hours,
            "next_funding_time":self._next_funding(obs,opp),"cross_exchange":opp.cross_exchange}
        payload["settlement_asset"]=opp.settlement_asset;payload["asset_tier"]=opp.asset_tier;payload["survivability_score"]=opp.survivability_score;payload["execution_class"]=opp.execution_class
        payload.update({"capital_allocated":opp.capital.get("total_capital_required"),"spot_capital":opp.capital.get("spot_capital"),"perp_margin":opp.capital.get("perp_margin"),
            "capital_utilization_pct":opp.capital.get("capital_utilization_pct"),"margin_utilization_pct":opp.capital.get("margin_utilization_pct"),
            "maintenance_margin_pct":opp.capital.get("maintenance_margin_pct"),"liquidation_buffer_pct":opp.capital.get("liquidation_buffer_pct"),
            "distance_to_liquidation_pct":opp.capital.get("distance_to_liquidation_pct"),"stress_liquidation_buffer_pct":opp.capital.get("stress_liquidation_buffer_pct"),
            "basis_stress_pct":opp.capital.get("basis_stress_pct"),"mark_price_stress_pct":opp.capital.get("mark_price_stress_pct"),"best_horizon_days":opp.best_horizon_days})
        self.repo.save_shadow_position(payload); self._transition(payload,PositionState.VALIDATED,now,"risk_validated",{})
        sbook=books.get((opp.spot_exchange,opp.symbol,opp.quote_asset,"spot")); pbook=books.get((opp.perp_exchange,opp.symbol,opp.quote_asset,"perp"))
        if not sbook or not pbook:
            self._transition(payload,PositionState.REJECTED,now,"missing_order_book",{}); return PositionState.REJECTED
        self._transition(payload,PositionState.ENTERING,now,"entry_started",{})
        spot_fill=estimate_execution(sbook,"buy",notional)
        if spot_fill.insufficient_liquidity:
            unwind=estimate_execution(sbook,"sell",spot_fill.filled_notional) if spot_fill.filled_notional else None
            fee=FeeModel(self.settings.costs.exchanges[opp.spot_exchange])
            pnl=((unwind.weighted_average_price-spot_fill.weighted_average_price)*spot_fill.filled_quantity if unwind and unwind.weighted_average_price and spot_fill.weighted_average_price else 0.0)
            fees=fee.charge(spot_fill.filled_notional,"spot")+(fee.charge(unwind.filled_notional,"spot") if unwind else 0.0)
            payload.update({"spot_quantity":spot_fill.filled_quantity,"entry_spot":spot_fill.weighted_average_price,"fees":fees,"basis_pnl":pnl,"realized_net_pnl":pnl-fees})
            self._transition(payload,PositionState.FAILED,now,"spot_partial_fill_unwound",{"spot_fill":spot_fill.__dict__,"spot_unwind":unwind.__dict__ if unwind else None}); return PositionState.FAILED
        perp_fill=estimate_execution(pbook,"sell",notional)
        if perp_fill.insufficient_liquidity:
            unwind=estimate_execution(sbook,"sell",spot_fill.filled_notional)
            perp_unwind=estimate_execution(pbook,"buy",perp_fill.filled_notional) if perp_fill.filled_notional else None
            sf=FeeModel(self.settings.costs.exchanges[opp.spot_exchange]);pf=FeeModel(self.settings.costs.exchanges[opp.perp_exchange])
            payload["spot_quantity"]=spot_fill.filled_quantity; payload["entry_spot"]=spot_fill.weighted_average_price
            spot_pnl=(unwind.weighted_average_price-spot_fill.weighted_average_price)*spot_fill.filled_quantity if unwind.weighted_average_price else 0
            perp_pnl=(perp_fill.weighted_average_price-perp_unwind.weighted_average_price)*perp_fill.filled_quantity if perp_unwind and perp_unwind.weighted_average_price and perp_fill.weighted_average_price else 0
            fees=sf.charge(spot_fill.filled_notional,"spot")+sf.charge(unwind.filled_notional,"spot")+pf.charge(perp_fill.filled_notional,"perp")+(pf.charge(perp_unwind.filled_notional,"perp") if perp_unwind else 0)
            payload.update({"perp_quantity":perp_fill.filled_quantity,"entry_perp":perp_fill.weighted_average_price,"basis_pnl":spot_pnl+perp_pnl,"fees":fees,"realized_net_pnl":spot_pnl+perp_pnl-fees})
            self._transition(payload,PositionState.FAILED,now,"second_leg_failed_legging_risk",{"perp_fill":perp_fill.__dict__,"spot_unwind":unwind.__dict__,"perp_unwind":perp_unwind.__dict__ if perp_unwind else None}); return PositionState.FAILED
        sf=FeeModel(self.settings.costs.exchanges[opp.spot_exchange]); pf=FeeModel(self.settings.costs.exchanges[opp.perp_exchange])
        payload.update({"entry_spot":spot_fill.weighted_average_price,"entry_perp":perp_fill.weighted_average_price,"spot_quantity":spot_fill.filled_quantity,
            "perp_quantity":perp_fill.filled_quantity,"fees":sf.charge(notional,"spot")+pf.charge(notional,"perp"),"slippage":notional*((spot_fill.slippage_pct or 0)+(perp_fill.slippage_pct or 0))/100,
            "opened_at":now.isoformat()})
        self._transition(payload,PositionState.OPEN,now,"entry_filled",{"spot":spot_fill.__dict__,"perp":perp_fill.__dict__}); return PositionState.OPEN

    def _exit_reason(self, p: dict, opp: Opportunity | None, scan: ScanResult, outage_too_long: bool = False) -> str | None:
        now=scan.completed_at; opened=datetime.fromisoformat(p["opened_at"]) if p.get("opened_at") else now
        if now-opened>=timedelta(hours=self.settings.shadow.max_holding_hours): return "MAX_HOLDING_PERIOD"
        if outage_too_long: return "EXCHANGE_UNAVAILABLE_TOO_LONG"
        if opp is None: return "MARKET_OR_MAPPING_UNAVAILABLE"
        if opp.data_age_seconds>self.settings.shadow.max_data_age_seconds: return "STALE_MARKET_DATA"
        if opp.funding_rate<=0: return "FUNDING_FLIPPED"
        if opp.estimated_net_apr<self.settings.shadow.exit_min_net_apr: return "EXPECTED_NET_APR_BELOW_THRESHOLD"
        if opp.basis_pct-p.get("entry_basis_pct",opp.basis_pct)<-self.settings.shadow.max_basis_deterioration_pct: return "BASIS_DETERIORATION"
        if "INSUFFICIENT_DEPTH" in opp.risk_flags: return "LIQUIDITY_DETERIORATION"
        if opp.filtered: return "RISK_THRESHOLD_BREACH"
        return None

    def _exit(self,p:dict,reason:str,books:dict,now:datetime)->bool:
        state=PositionState(p["state"])
        if state==PositionState.OPEN: self._transition(p,PositionState.EXIT_PENDING,now,"exit_decision",{"reason":reason})
        self._transition(p,PositionState.EXITING,now,"exit_started",{"reason":reason})
        sbook=books.get((p["spot_exchange"],p["symbol"],p["quote_asset"],"spot")); pbook=books.get((p["perp_exchange"],p["symbol"],p["quote_asset"],"perp"))
        if not sbook or not pbook:
            self._transition(p,PositionState.EXIT_PENDING,now,"exit_books_missing",{"reason":reason}); return False
        sf=estimate_execution(sbook,"sell",p["spot_quantity"]*sbook.bids[0].price); pf=estimate_execution(pbook,"buy",p["perp_quantity"]*pbook.asks[0].price)
        if sf.insufficient_liquidity or pf.insufficient_liquidity:
            self._transition(p,PositionState.EXIT_PENDING,now,"exit_partial_fill",{"spot":sf.__dict__,"perp":pf.__dict__}); return False
        spot_pnl=(sf.weighted_average_price-p["entry_spot"])*p["spot_quantity"]
        perp_pnl=(p["entry_perp"]-pf.weighted_average_price)*p["perp_quantity"]
        fees=FeeModel(self.settings.costs.exchanges[p["spot_exchange"]]).charge(sf.filled_notional,"spot")+FeeModel(self.settings.costs.exchanges[p["perp_exchange"]]).charge(pf.filled_notional,"perp")
        p.update({"exit_spot":sf.weighted_average_price,"exit_perp":pf.weighted_average_price,"basis_pnl":spot_pnl+perp_pnl,"fees":p["fees"]+fees,
            "slippage":p["slippage"]+sf.filled_notional*(sf.slippage_pct or 0)/100+pf.filled_notional*(pf.slippage_pct or 0)/100,
            "realized_net_pnl":spot_pnl+perp_pnl+p["funding_pnl"]-p["fees"]-fees,"closed_at":now.isoformat(),"exit_reason":reason})
        self._transition(p,PositionState.CLOSED,now,"exit_filled",{"reason":reason,"spot":sf.__dict__,"perp":pf.__dict__}); return True

    def _settle_funding(self,p:dict,obs:dict,now:datetime)->int:
        next_raw=p.get("next_funding_time"); count=0
        if not next_raw:return 0
        nxt=datetime.fromisoformat(next_raw)
        interval=float(p.get("funding_interval_hours") or 8)
        while now>=nxt:
            rate=float(p.get("last_funding_rate") or 0);settlement=settlement_rule(p["perp_exchange"]).settle(nxt,rate,p["notional"],interval,p.get("settlement_asset") or p["quote_asset"])
            if self.repo.add_funding_settlement(p["position_id"],nxt,settlement.realized_rate,settlement.settlement_notional): p["funding_pnl"]+=settlement.amount; count+=1
            nxt+=timedelta(hours=interval)
        current=obs.get((p["perp_exchange"],p["symbol"],p["quote_asset"],"perp"))
        if current:
            p["last_funding_rate"]=current.funding_rate; p["funding_interval_hours"]=current.funding_interval_hours; p["next_funding_time"]=(current.next_funding_time or nxt).isoformat()
        else:p["next_funding_time"]=nxt.isoformat()
        p["updated_at"]=now.isoformat(); self.repo.save_shadow_position(p); return count

    def _mark_portfolio(self,now:datetime,books:dict)->None:
        all_positions=[self._expanded(x) for x in self.repo.all_positions(self.portfolio_id)]
        active=[x for x in all_positions if x["state"] not in ("CLOSED","REJECTED","FAILED")]
        realized=sum(float(x.get("realized_net_pnl") or 0) for x in all_positions if x["state"]=="CLOSED")
        unrealized=0.0;missing_marks=[]
        for p in active:
            sbook=books.get((p["spot_exchange"],p["symbol"],p["quote_asset"],"spot"));pbook=books.get((p["perp_exchange"],p["symbol"],p["quote_asset"],"perp"))
            if sbook and pbook and p.get("entry_spot") and p.get("entry_perp"):
                unrealized+=(sbook.bids[0].price-p["entry_spot"])*float(p.get("spot_quantity") or 0)+(p["entry_perp"]-pbook.asks[0].price)*float(p.get("perp_quantity") or 0)
            else:missing_marks.append(p["position_id"])
        if missing_marks:
            self.repo.add_incident(None,"ERROR","NAV_MARK_INCOMPLETE",f"missing contemporaneous books for {len(missing_marks)} active shadow positions",now);return
        funding=sum(float(x.get("funding_pnl") or 0) for x in active);fees=sum(float(x.get("fees") or 0) for x in active)
        slippage=sum(float(x.get("slippage") or 0) for x in active);portfolio=self.repo.portfolio(self.portfolio_id);capital=float(portfolio["virtual_capital"] if portfolio else self.settings.shadow.virtual_capital)
        nav=capital+realized+unrealized+funding-fees
        start=now.replace(hour=0,minute=0,second=0,microsecond=0);today=self.repo.nav_snapshots(self.portfolio_id,start,now)
        opening=float(today[0]["nav"]) if today else capital
        margin=sum(float(x.get("perp_margin") or 0) for x in active)/capital*100
        buffers=[float(x["stress_liquidation_buffer_pct"]) for x in active if x.get("stress_liquidation_buffer_pct") is not None]
        self.repo.save_nav_snapshot({"portfolio_id":self.portfolio_id,"observed_at":now.isoformat(),"nav":nav,"daily_pnl":nav-opening,
            "realized_pnl":realized,"unrealized_basis_pnl":unrealized,"funding_pnl":funding,"fees":fees,"slippage":slippage,
            "margin_utilization_pct":margin,"minimum_liquidation_buffer_pct":min(buffers) if buffers else None})

    def _transition(self,p:dict,new:PositionState,when:datetime,event:str,details:dict)->None:
        old=PositionState(p["state"]); validate_transition(old,new); p["state"]=new; p["updated_at"]=when.isoformat(); self.repo.save_shadow_position(p); self.repo.add_shadow_event(p["position_id"],old,new,when,event,details)

    @staticmethod
    def _expanded(row:dict)->dict:
        raw=json.loads(row.get("raw_json") or "{}"); raw.update({k:v for k,v in row.items() if k!="raw_json"}); return raw

    @staticmethod
    def _next_funding(obs:dict,opp:Opportunity)->str | None:
        item=obs.get((opp.perp_exchange,opp.symbol,opp.quote_asset,"perp")); return item.next_funding_time.isoformat() if item and item.next_funding_time else None
