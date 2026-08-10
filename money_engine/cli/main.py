from __future__ import annotations

import argparse
import asyncio
import json
import os
import uuid
from dataclasses import replace
from pathlib import Path
from zoneinfo import ZoneInfo

from rich import box
from rich.console import Console
from rich.table import Table

from money_engine.burnin import BurnInManager
from money_engine.account_fees import ACCOUNT_API, EXECUTABLE_FEE_SOURCES, PUBLIC_ADDRESS_NO_SECRET, VERIFIED_READ_ONLY, AccountFeeDiscovery, SecretLeakAuditor, apply_fee_snapshots, build_account_fee_snapshot_v1, load_fee_environment
from money_engine.collector import collect
from money_engine.config import load_settings
from money_engine.logging import configure_logging
from money_engine.replay import ReplayEngine
from money_engine.reporting import daily_report
from money_engine.failure_replay import run_failure_replay
from money_engine.stress import run_stress_suite
from money_engine.emergency import simulate_emergency_flatten
from money_engine.replay.engine import _book, _observation
from money_engine.opportunity_engine import build_opportunities
from money_engine.funding_engine import settlement_rule
from money_engine.borrow_engine import assess_borrow
from money_engine.execution import LiveExecution,LiveTradingDisabledError
from money_engine.scanner import run_scan
from money_engine.shadow_engine import ShadowEngine
from money_engine.storage import Repository
from money_engine.storage.repository import save_json
from money_engine.deployment import DeploymentState,DeploymentStateManager,ManualApproval


def main() -> None:
    parser=argparse.ArgumentParser(prog="money-engine",description="Read-only arbitrage research and shadow execution")
    parser.add_argument("--config",default=os.getenv("MONEY_ENGINE_CONFIG","config/default.yaml"));parser.add_argument("--verbose",action="store_true")
    sub=parser.add_subparsers(dest="command",required=True)
    scan=sub.add_parser("scan");scan.add_argument("--top",type=int);scan.add_argument("--shadow",action="store_true");scan.add_argument("--universe",choices=["full","top_n","whitelist","blacklist"])
    collector=sub.add_parser("collect");collector.add_argument("--once",action="store_true")
    shadow=sub.add_parser("shadow");shadow.add_argument("action",choices=["create","status"])
    replay=sub.add_parser("replay");replay.add_argument("--start");replay.add_argument("--end");replay.add_argument("--id")
    burnin=sub.add_parser("burnin");burnin.add_argument("action",choices=["start","status","report","baseline"])
    report=sub.add_parser("report");report.add_argument("action",choices=["daily"])
    sub.add_parser("fee-discovery")
    fees=sub.add_parser("fees");fees_sub=fees.add_subparsers(dest="fees_action",required=True);fees_sub.add_parser("discover")
    sub.add_parser("fee-compare")
    sub.add_parser("failure-replay")
    sub.add_parser("stress")
    sub.add_parser("emergency-flatten")
    sub.add_parser("preflight")
    sub.add_parser("health")
    deployment=sub.add_parser("deployment");deployment.add_argument("action",choices=["status","transition"]);deployment.add_argument("--to",choices=[x.value for x in DeploymentState]);deployment.add_argument("--expected-state",choices=[x.value for x in DeploymentState]);deployment.add_argument("--approved-by");deployment.add_argument("--reason");deployment.add_argument("--approval-reference")
    args=parser.parse_args();configure_logging(args.verbose);settings=load_settings(args.config)
    if args.command=="scan" and args.universe:settings=replace(settings,scanner=replace(settings.scanner,universe_mode=args.universe))
    repo=Repository(settings.storage.sqlite_path);repo.initialize()
    if args.command=="scan":
        result=asyncio.run(run_scan(settings));repo.save(result);path=save_json(result,settings.storage.json_output_dir)
        summary=ShadowEngine(repo,settings).process(result) if args.shadow else None;render(result,args.top or settings.display.top_n,settings.display.timezone,path,settings.storage.sqlite_path,summary)
    elif args.command=="collect": print(f"collector cycles: {asyncio.run(collect(settings,args.once))}")
    elif args.command=="shadow":
        engine=ShadowEngine(repo,settings)
        if args.action=="create": print(json.dumps(repo.portfolio("default"),indent=2))
        else: print(json.dumps({"portfolio":repo.portfolio("default"),"active":repo.active_positions("default"),"all":repo.all_positions("default")},indent=2))
    elif args.command=="replay":
        start=_time(args.start);end=_time(args.end);print(json.dumps(ReplayEngine(repo,settings).run(start,end,args.id).__dict__,indent=2))
    elif args.command=="burnin":
        manager=BurnInManager(repo,settings)
        result=manager.start() if args.action=="start" else manager.status() if args.action=="status" else manager.mark_public_default_baseline() if args.action=="baseline" else manager.report()
        print(json.dumps(result,indent=2))
    elif args.command=="report":
        result,jp,tp=daily_report(repo,settings.storage.json_output_dir);print(json.dumps(result,indent=2));print(jp.resolve(),tp.resolve())
    elif args.command in ("fee-discovery","fees"):
        load_fee_environment();discovery=AccountFeeDiscovery(settings);results=asyncio.run(discovery.discover_all());run_id=uuid.uuid4().hex
        snapshot=build_account_fee_snapshot_v1(results);repo.save_fee_discovery_run(run_id,results);repo.save_account_fee_snapshot_v1(run_id,snapshot);audit=discovery.auditor.assert_clean()
        venues=[];profiles=[]
        for result in results:
            venues.append({"exchange":result.exchange.upper(),"status":result.status,"permission_status":result.permission_status,
                           "error_code":result.error_code,"profile_count":len(result.profiles)})
            for profile in result.profiles:
                profiles.append({"exchange":profile.exchange.upper(),"account_id_masked":profile.account_id_masked,
                                 "account_tier":profile.account_tier,"account_mode":profile.account_mode,
                                 "product_type":profile.product_type,"symbol":profile.symbol,
                                 "base_maker_rate":profile.base_maker_rate_pct,"base_taker_rate":profile.base_taker_rate_pct,
                                 "discount_rate":profile.discount_rate_if_known,"charged_maker_rate":profile.charged_maker_rate_pct,
                                 "charged_taker_rate":profile.charged_taker_rate_pct,"referral_rebate_rate":profile.referral_rebate_rate,
                                 "other_rebate_rate":profile.other_rebate_rate,"economic_effective_maker_rate":profile.economic_effective_maker_rate_pct,
                                 "economic_effective_taker_rate":profile.economic_effective_taker_rate_pct,
                                 "discount_enabled":profile.discount_enabled,"discount_asset":profile.discount_asset,
                                 "fee_source":profile.fee_source,"discount_source":profile.discount_source,
                                 "rebate_source":profile.rebate_source,"verification_status":profile.verification_status,
                                 "verified_at":profile.verified_at.isoformat(),"valid_from":profile.valid_from.isoformat(),
                                 "raw_payload_hash":profile.raw_payload_hash,"stale":profile.stale,"executable":profile.executable})
        print(json.dumps({"discovery_run_id":run_id,"venues":venues,"fee_snapshots":profiles,
                          "fee_snapshot_hash":snapshot["fee_snapshot_hash"],"audit_records":repo.fee_discovery_audit(run_id),
                          "secret_audit":audit,"live_trading":False},indent=2))
    elif args.command=="fee-compare":print(json.dumps(_fee_compare(settings,repo),indent=2))
    elif args.command=="failure-replay":
        results=[x.to_dict() for x in run_failure_replay(settings.shadow.trade_notional)];path=settings.storage.json_output_dir/"failure-replay.json";path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps({"dataset_type":"SYNTHETIC_STRESS","results":results},indent=2),encoding="utf-8");print(json.dumps(results,indent=2));print(path.resolve())
    elif args.command=="stress":
        results=[x.to_dict() for x in run_stress_suite(settings.shadow.trade_notional)];path=settings.storage.json_output_dir/"stress-report.json";path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(results,indent=2),encoding="utf-8");print(json.dumps(results,indent=2));print(path.resolve())
    elif args.command=="emergency-flatten":
        scans=[x for x in repo.scans_between() if x.get("engine_version")!="0.1.0"];positions=repo.active_positions("default")
        books={}
        if scans:books={x.key():x for x in (_book(v) for v in repo.scan_payload(scans[-1]["scan_id"])["order_books"])}
        results=[simulate_emergency_flatten(p,books,settings).to_dict() for p in positions];print(json.dumps({"positions":len(positions),"results":results,"status":"NO_POSITIONS" if not positions else "SIMULATED"},indent=2))
    elif args.command=="preflight":print(json.dumps(_preflight(settings,repo),indent=2))
    elif args.command=="deployment":
        manager=DeploymentStateManager(repo)
        if args.action=="status":print(json.dumps({"current_state":manager.current().value,"live_execution":False,"history":repo.deployment_state_history()},indent=2))
        else:
            if not all((args.to,args.expected_state,args.approved_by,args.reason,args.approval_reference)):raise RuntimeError("transition requires --to, --expected-state, --approved-by, --reason, and --approval-reference")
            target=manager.transition(DeploymentState(args.expected_state),DeploymentState(args.to),ManualApproval(args.approved_by,args.reason,args.approval_reference));print(json.dumps({"current_state":target.value,"live_execution":False},indent=2))
    else:
        print(json.dumps({"status":"HEALTHY","database":str(repo.db_path.resolve()),"active_shadow_positions":len(repo.active_positions("default")),"deployment_state":DeploymentStateManager(repo).current().value,"live_trading":False},indent=2))


def _time(value:str|None):
    if not value:return None
    from datetime import datetime
    return datetime.fromisoformat(value.replace("Z","+00:00"))


def _preflight(settings,repo):
    blockers=[];formal=set(settings.economic_validation.formal_exchanges);fees=[x for x in repo.latest_fee_snapshots() if x["exchange"] in formal];covered={(x["exchange"],x["market_type"]) for x in fees}
    if {(x,m) for x in formal for m in ("spot","perp")}-covered:blockers.append("FEE_SNAPSHOT_COVERAGE")
    not_account=sorted({x["exchange"] for x in fees if x.get("fee_source") not in EXECUTABLE_FEE_SOURCES})
    if not_account:blockers.append("FEE_NOT_ACCOUNT_VERIFIED:"+",".join(not_account))
    permission_unverified=sorted({x["exchange"] for x in fees if x.get("permission_status") not in (VERIFIED_READ_ONLY,PUBLIC_ADDRESS_NO_SECRET)})
    if permission_unverified:blockers.append("UNVERIFIED_PERMISSION:"+",".join(permission_unverified))
    try:SecretLeakAuditor().assert_clean()
    except Exception:blockers.append("SECRET_PERSISTENCE_AUDIT")
    try:
        for exchange in settings.scanner.exchanges:settlement_rule(exchange)
    except ValueError:blockers.append("EXCHANGE_SPECIFIC_SETTLEMENT")
    if assess_borrow("TEST",500,1,168).classification!="THEORETICAL":blockers.append("NEGATIVE_FUNDING_BORROW_GUARD")
    try:LiveExecution().execute();blockers.append("LIVE_EXECUTION_NOT_DISABLED")
    except LiveTradingDisabledError:pass
    deployment=DeploymentStateManager(repo).current()
    if deployment!=DeploymentState.SHADOW_ONLY:blockers.append("DEPLOYMENT_STATE_NOT_SHADOW_ONLY")
    if settings.canary_firewall.enabled:blockers.append("CANARY_CAPITAL_MUST_REMAIN_DISABLED")
    if settings.benchmark.aer_pct<=0 or settings.benchmark.source_status not in ("VARIABLE_TRAILING_RETURN_MANUAL_SNAPSHOT","ACCOUNT_VERIFIED","AUTOMATED_VERIFIED"):blockers.append("BENCHMARK_SNAPSHOT_INVALID")
    if len(run_failure_replay())<12:blockers.append("FAILURE_REPLAY_COVERAGE")
    if len(run_stress_suite())<17:blockers.append("STRESS_COVERAGE")
    return {"ready":not blockers,"ready_for_economic_validation":"YES" if not blockers else "NO","blockers":blockers,"formal_exchanges":sorted(formal),"fee_snapshot_count":len(fees),"fee_mode":ACCOUNT_API if not not_account else "MIXED_OR_PUBLIC_DEFAULT","deployment_state":deployment.value,"canary_enabled":settings.canary_firewall.enabled,"benchmark_selection":"BEST_AVAILABLE_EXTERNAL_YIELD","benchmark":{"name":settings.benchmark.name,"aer_pct":settings.benchmark.aer_pct,"retrieved_at":settings.benchmark.retrieved_at,"source":settings.benchmark.source,"source_status":settings.benchmark.source_status},"failure_scenarios":len(run_failure_replay()),"stress_scenarios":len(run_stress_suite()),"live_trading":False}


def _fee_compare(settings,repo):
    scans=[x for x in repo.scans_between() if x.get("engine_version")!="0.1.0"]
    if not scans:raise RuntimeError("no stored market scan available for fee comparison")
    account_rows=repo.latest_fee_snapshots()
    missing=sorted({x for x in settings.economic_validation.formal_exchanges if not all(any(r["exchange"]==x and r["market_type"]==market and r["fee_source"] in EXECUTABLE_FEE_SOURCES for r in account_rows) for market in ("spot","perp"))})
    if missing:raise RuntimeError(f"account fee comparison blocked; missing ACCOUNT_API spot/perp fees for: {missing}")
    row=scans[-1];payload=repo.scan_payload(row["scan_id"]);observations=[_observation(x) for x in payload["observations"]];books=[_book(x) for x in payload["order_books"]]
    timestamp=_time(row["completed_at"]);history=repo.load_history()
    public_opps=build_opportunities(observations,timestamp,settings,order_books=books,history=history)
    account_settings=apply_fee_snapshots(settings,account_rows);account_opps=build_opportunities(observations,timestamp,account_settings,order_books=books,history=history)
    def key(x):return (x.symbol,x.quote_asset,x.spot_exchange,x.perp_exchange,x.strategy)
    old={key(x):x for x in public_opps};comparisons=[];newly_feasible=[]
    for current in account_opps:
        previous=old[key(current)];eligible=not current.filtered and current.execution_class in ("EXECUTABLE_CORE","EXECUTABLE_SELECTIVE") and current.economic_qualified
        item={"symbol":current.symbol,"quote_asset":current.quote_asset,"spot_exchange":current.spot_exchange,"perp_exchange":current.perp_exchange,"gross_apr":current.gross_apr,"public_default_net_apr":previous.conservative_net_apr,"account_fee_net_apr":current.conservative_net_apr,"net_apr_delta":current.conservative_net_apr-previous.conservative_net_apr,"survival_adjusted_apr":current.survival_adjusted_apr,"eligible":eligible}
        comparisons.append(item)
        if eligible:newly_feasible.append(item)
    comparisons.sort(key=lambda x:x["net_apr_delta"],reverse=True)
    return {"source_scan_id":row["scan_id"],"strategy_parameters_changed":False,"minimum_excess_threshold":settings.economic_validation.minimum_excess_apr_pct,"benchmark_apr":settings.benchmark.aer_pct,"newly_feasible":newly_feasible,"top_fee_impacts":comparisons[:20],"eligible_count":len(newly_feasible)}


def render(result,top_n:int,timezone:str,json_path:Path,db_path:Path,shadow_summary=None)->None:
    console=Console(width=150);passed=[x for x in result.opportunities if not x.filtered and x.execution_class in ("EXECUTABLE_CORE","EXECUTABLE_SELECTIVE") and x.economic_qualified]
    same=sum(not x.cross_exchange for x in result.opportunities);cross=sum(x.cross_exchange for x in result.opportunities)
    console.print("\n[bold cyan]Money Engine RC1 Economic Validation[/bold cyan] - NO LIVE TRADING")
    console.print(f"Observations: {len(result.observations)} | Opportunities: {len(result.opportunities)} ({same} same / {cross} cross) | Passed: {len(passed)} | Books: {len(result.order_books)}")
    for c in result.coverage:console.print(f"{c.exchange}: {c.markets_scanned}/{c.total_markets_available} pairs ({(100*c.markets_scanned/c.total_markets_available if c.total_markets_available else 0):.1f}%) mode={c.universe_mode}")
    console.print(f"Completed: {result.completed_at.astimezone(ZoneInfo(timezone)).isoformat()}")
    if result.exchange_errors:
        for exchange,error in result.exchange_errors.items():console.print(f"[red]{exchange} degraded: {error}[/red]")
    table=Table(title=f"Top {min(top_n,len(passed))} executable opportunities by Survival-Adjusted APR",box=box.ASCII)
    for label in ("#","Symbol","Spot","Perp","Expected","Conservative","Maker*","Survival","Excess","Activation","Tier","Conf"):table.add_column(label)
    for i,x in enumerate(passed[:top_n],1):table.add_row(str(i),f"{x.symbol}/{x.quote_asset}",x.spot_exchange,x.perp_exchange,f"{x.expected_net_apr:+.2f}%",f"{x.conservative_net_apr:+.2f}%",f"{x.maker_scenario_apr:+.2f}%",f"{x.survival_adjusted_apr:+.2f}%",f"{x.excess_yield:+.2f}%",x.activation_status,x.asset_tier,str(x.confidence_score))
    console.print(table)
    filtered=sorted((x for x in result.opportunities if x.filtered),key=lambda x:x.gross_apr,reverse=True)[:10]
    if filtered:
        console.print("[yellow]High gross opportunities rejected:[/yellow]")
        for x in filtered:console.print(f"  {x.symbol}/{x.quote_asset} {x.spot_exchange}->{x.perp_exchange}: {x.gross_apr:+.2f}% - {'; '.join(x.filter_reasons)}")
    if shadow_summary:console.print(f"Shadow: {shadow_summary}")
    if not passed:console.print("[bold yellow]NO TRADE / WAIT: no executable opportunity passed survival, tier, and return thresholds.[/bold yellow]")
    console.print("* Maker scenario is hypothetical only. Shadow realized PnL always uses taker execution.")
    console.print(f"JSON: {json_path.resolve()}\nSQLite: {db_path.resolve()}")


if __name__=="__main__":main()
