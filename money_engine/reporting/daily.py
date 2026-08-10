from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from money_engine.storage import Repository
from money_engine.portfolio import calculate_inventory_drift


def daily_report(repo:Repository,output_dir:Path,day:datetime|None=None)->tuple[dict,Path,Path]:
    now=day or datetime.now(UTC); calendar_start=now.replace(hour=0,minute=0,second=0,microsecond=0);end=calendar_start+timedelta(days=1)
    burnin=repo.latest_burnin_run();burnin_start=datetime.fromisoformat(burnin["started_at"]) if burnin and burnin.get("status")=="RUNNING" and burnin.get("name")=="RC1_ECONOMIC_VALIDATION" else calendar_start
    start=max(calendar_start,burnin_start)
    scans=[x for x in repo.scans_between(start,end) if x.get("engine_version")!="0.1.0"]; positions=[x for x in repo.all_positions("default") if start<=datetime.fromisoformat(x["detected_at"])<end]
    closed=[x for x in positions if x["state"]=="CLOSED"]
    opportunities=[]
    for scan in scans: opportunities.extend(repo.scan_payload(scan["scan_id"])["opportunities"])
    ranked=sorted((x for x in opportunities if not x.get("filtered")),key=lambda x:x.get("estimated_net_apr",-1e9),reverse=True)
    incidents=repo.incidents_between(start,end); pnls=[float(x["realized_net_pnl"] or 0) for x in closed];cum=peak=max_dd=0.0
    for pnl in pnls:cum+=pnl;peak=max(peak,cum);max_dd=max(max_dd,peak-cum)
    portfolio=repo.portfolio("default"); portfolio_capital=float(portfolio["virtual_capital"]) if portfolio else 1.0
    strategy=json.loads(burnin.get("strategy_json") or "{}") if burnin else {};formal=set(strategy.get("economic_validation",{}).get("formal_exchanges",["binance"]))
    executable=[x for x in opportunities if not x.get("filtered") and x.get("execution_class") in ("EXECUTABLE_CORE","EXECUTABLE_SELECTIVE") and x.get("spot_exchange") in formal and x.get("perp_exchange") in formal]
    ranked=sorted(executable,key=lambda x:x.get("survival_adjusted_apr",-1e9),reverse=True)
    qualified=[x for x in executable if x.get("economic_qualified")]
    hard_reasons=Counter(reason for x in opportunities for reason in x.get("hard_reject_reasons",[]));expanded=[]
    for p in positions:
        raw=json.loads(p.get("raw_json") or "{}");raw.update(p);expanded.append(raw)
    tier_pnl={tier:sum(float(x.get("realized_net_pnl") or 0) for x in expanded if x.get("asset_tier")==tier) for tier in ("TIER_A_CORE","TIER_B_SELECTIVE","TIER_C_EXPERIMENTAL")}
    drift=calculate_inventory_drift(expanded)
    benchmark=repo.latest_benchmark_snapshot();benchmark_apr=float(benchmark["benchmark_aer"]) if benchmark else None;benchmark_raw=json.loads(benchmark.get("raw_json") or "{}") if benchmark else {}
    best=ranked[0] if ranked else None;best_survival=float(best["survival_adjusted_apr"]) if best and best.get("survival_adjusted_apr") is not None else None
    best_excess=best_survival-benchmark_apr if best_survival is not None and benchmark_apr is not None else None
    economic_status="BELOW_BENCHMARK" if best_excess is None or best_excess<=0 else "NOT_WORTH_IT" if best_excess<3 else "WORTH_MONITORING" if best_excess<4 or best_survival<12 else "TARGET_RANGE"
    nav_rows=repo.nav_snapshots("default",start,end);nav_values=[float(x["nav"]) for x in nav_rows]
    nav_peak=nav_values[0] if nav_values else portfolio_capital;nav_max_dd=0.0
    for nav in nav_values:nav_peak=max(nav_peak,nav);nav_max_dd=max(nav_max_dd,nav_peak-nav)
    decisions=repo.shadow_decisions_between(start,end);active=repo.active_positions("default")
    margins=[float(json.loads(x.get("raw_json") or "{}").get("margin_utilization_pct") or 0) for x in active]
    buffers=[json.loads(x.get("raw_json") or "{}").get("stress_liquidation_buffer_pct") for x in active];buffers=[float(x) for x in buffers if x is not None]
    duration_days=(now-datetime.fromisoformat(burnin["started_at"])).total_seconds()/86400 if burnin and burnin.get("started_at") else 0
    phase="PHASE_1_14_DAY_MINIMUM" if duration_days<14 else "PHASE_2_30_DAY_ECONOMIC_VALIDATION" if duration_days<30 else "PHASE_3_60_DAY_CONFIRMATION"
    persistence_covers_cost=bool(best and best.get("breakeven_holding_period_days") is not None and best.get("expected_profitable_holding_duration_days") is not None and float(best["expected_profitable_holding_duration_days"])>=float(best["breakeven_holding_period_days"]))
    def average(field):
        values=[float(x[field]) for x in executable if x.get(field) is not None];return sum(values)/len(values) if values else None
    report={"date":calendar_start.date().isoformat(),"window_start":start.isoformat(),"markets_scanned":sum(x["market_count"] for x in scans),"scan_count":len(scans),"opportunities_detected":len(opportunities),
        "opportunities_rejected":sum(bool(x.get("filtered")) for x in opportunities),
        "shadow_trades_opened":len(positions),"shadow_trades_closed":len(closed),"gross_funding_income":sum(float(x["funding_pnl"] or 0) for x in positions),
        "fees":sum(float(x["fees"] or 0) for x in positions),"slippage":sum(float(x["slippage"] or 0) for x in positions),"basis_pnl":sum(float(x["basis_pnl"] or 0) for x in positions),
        "net_pnl":sum(pnls),"current_positions":len(repo.active_positions("default")),"capital_utilization_pct":sum(float(x["notional"])*(1+1/float(x["leverage"])) for x in repo.active_positions("default"))/portfolio_capital*100,
        "portfolio_nav":nav_values[-1] if nav_values else portfolio_capital,"max_drawdown":nav_max_dd,"realized_only_drawdown":max_dd,"daily_drawdown":max(0,-min((float(x["daily_pnl"]) for x in nav_rows),default=0)),"stress_drawdown":sum(float(x.get("notional") or 0)*float(json.loads(x.get("raw_json") or "{}").get("basis_stress_pct") or 0)/100 for x in active),"prediction_error":sum(float(x["realized_net_pnl"] or 0)-float(x["predicted_net_return"] or 0) for x in closed),
        "funding_flip_count":sum(x.get("exit_reason")=="FUNDING_FLIPPED" for x in closed),"exchange_data_incidents":incidents,
        "core_tier_pnl":tier_pnl["TIER_A_CORE"],"selective_tier_pnl":tier_pnl["TIER_B_SELECTIVE"],"experimental_tier_pnl":tier_pnl["TIER_C_EXPERIMENTAL"],
        "average_gross_apr":average("gross_apr"),"average_expected_net_apr":average("expected_net_apr"),"average_conservative_net_apr":average("conservative_net_apr"),"average_survival_adjusted_apr":average("survival_adjusted_apr"),"average_excess_apr":average("excess_apr"),
        "borrow_cost":sum(float(x.get("borrow_cost") or 0) for x in expanded),"rebalance_cost":drift.estimated_rebalance_cost,
        "legging_losses":sum(max(0,-float(x.get("realized_net_pnl") or 0)) for x in expanded if x.get("state")=="FAILED"),
        "liquidity_losses":sum(max(0,-float(x.get("realized_net_pnl") or 0)) for x in expanded if x.get("exit_reason")=="LIQUIDITY_DETERIORATION"),
        "hard_reject_count":sum(bool(x.get("hard_reject_reasons")) for x in opportunities),"hard_reject_reasons":dict(hard_reasons),
        "extreme_funding_detected":sum(float(x.get("funding_extremeness_score") or 0)>=55 for x in opportunities),"extreme_funding_rejected":sum(float(x.get("funding_extremeness_score") or 0)>=55 and x.get("filtered") for x in opportunities),
        "venue_divergence_alerts":sum("VENUE_FUNDING_DIVERGENCE" in x.get("risk_flags",[]) for x in opportunities),
        "tradability_incidents":sum(any(r in ("SPOT_MARKET_SUSPENDED","PERP_OPEN_DISABLED","PERP_CLOSE_DISABLED") for r in x.get("hard_reject_reasons",[])) for x in opportunities),
        "book_gap_incidents":sum("CORRUPTED_OR_GAPPED_ORDER_BOOK" in x.get("hard_reject_reasons",[]) for x in opportunities),"stablecoin_incidents":sum(bool(x.get("stablecoin_risk_flags")) for x in opportunities),
        "top_opportunities":[{k:x.get(k) for k in ("symbol","spot_exchange","perp_exchange","survival_adjusted_apr","excess_yield","activation_status","asset_tier","execution_class","economic_status","economic_qualified")} for x in ranked[:10]],
        "worst_opportunities":[{k:x.get(k) for k in ("symbol","spot_exchange","perp_exchange","estimated_net_apr")} for x in ranked[-10:]],
        "validation_phase":phase,"external_yield_benchmark":{"selection":"BEST_AVAILABLE_EXTERNAL_YIELD","name":benchmark.get("benchmark_name") if benchmark else None,"yield_pct":benchmark_apr,"retrieved_at":benchmark.get("retrieved_at") if benchmark else None,"source":benchmark.get("source") if benchmark else None,"source_status":benchmark.get("source_status") if benchmark else None,"registry":benchmark_raw.get("registry",[])},
        "money_engine":{"gross_apr":best.get("gross_apr") if best else None,"expected_net_apr":best.get("expected_net_apr") if best else None,"conservative_net_apr":best.get("conservative_net_apr") if best else None,"survival_adjusted_apr":best_survival,"excess_yield":best_excess,"status":economic_status,"activation_status":best.get("activation_status") if best else "BELOW_ALTERNATIVE"},
        "tier_ab_candidates":len(executable),"qualified_opportunities":len(qualified),"positions_open":len(active),"margin_utilization_pct":sum(margins),"minimum_liquidation_buffer_pct":min(buffers) if buffers else None,
        "hold_decisions":sum(x["action"]=="HOLD" for x in decisions),"rotate_decisions":sum(x["action"]=="ROTATE" for x in decisions),
        "core_questions":{"beats_neverless":best_excess is not None and best_excess>0,"lead_percentage_points":best_excess,"lead_source":best.get("asset_tier") if best else None,
            "depends_on_high_leverage":any(float(x.get("leverage") or 0)>2 for x in active),"max_drawdown":nav_max_dd,"worst_liquidation_buffer_pct":min(buffers) if buffers else None,
            "funding_persistence_covers_round_trip_cost":persistence_covers_cost,"beats_benchmark_after_immediate_exit":"NO_POSITIONS" if not active else "UNVERIFIED_UNTIL_EXIT_FILL",
            "long_term_12pct_evidence":"INSUFFICIENT_DATA" if duration_days<14 else "NO"}}
    output_dir.mkdir(parents=True,exist_ok=True); jp=output_dir/f"daily-{report['date']}.json";tp=output_dir/f"daily-{report['date']}.txt"
    jp.write_text(json.dumps(report,indent=2),encoding="utf-8");tp.write_text("Money Engine Daily Shadow Report\n"+"\n".join(f"{k}: {v}" for k,v in report.items()),encoding="utf-8")
    return report,jp,tp
