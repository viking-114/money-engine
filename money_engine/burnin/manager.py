from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from money_engine import __version__
from money_engine.account_fees import ACCOUNT_API, EXECUTABLE_FEE_SOURCES, PUBLIC_ADDRESS_NO_SECRET, VERIFIED_READ_ONLY, SecretLeakAuditor
from money_engine.config import Settings
from money_engine.storage import Repository
from money_engine.deployment import DeploymentState,DeploymentStateManager


class BurnInManager:
    def __init__(self, repo:Repository,settings:Settings)->None:self.repo=repo;self.settings=settings;repo.initialize()
    def start(self)->dict:
        SecretLeakAuditor().assert_clean()
        deployment=DeploymentStateManager(self.repo)
        if deployment.current()!=DeploymentState.SHADOW_ONLY:raise RuntimeError("economic validation burn-in requires SHADOW_ONLY deployment state")
        existing=self.status(validate=False)
        if existing and existing["status"]=="RUNNING": raise RuntimeError("a burn-in is already running")
        commit,dirty=_git_state()
        if dirty: raise RuntimeError("cannot start burn-in with uncommitted source changes")
        formal=set(self.settings.economic_validation.formal_exchanges)
        fee_snapshots=[x for x in self.repo.latest_fee_snapshots() if x["exchange"] in formal]
        covered={(x["exchange"],x["market_type"]) for x in fee_snapshots}
        missing={(exchange,market) for exchange in formal for market in ("spot","perp")}-covered
        if missing:raise RuntimeError(f"cannot start burn-in without frozen fee snapshots for: {sorted(missing)}")
        unverified_fee={x["exchange"] for x in fee_snapshots if x["fee_source"] not in EXECUTABLE_FEE_SOURCES}
        unsafe_permission={x["exchange"] for x in fee_snapshots if x.get("permission_status") not in (VERIFIED_READ_ONLY,PUBLIC_ADDRESS_NO_SECRET)}
        if unverified_fee:raise RuntimeError(f"cannot start account-fee burn-in; fee not account verified for: {sorted(unverified_fee)}")
        if unsafe_permission:raise RuntimeError(f"cannot start account-fee burn-in; permission not verified for: {sorted(unsafe_permission)}")
        fee_hash=hashlib.sha256(json.dumps(fee_snapshots,sort_keys=True).encode()).hexdigest()
        retrieved_at=max(x["retrieved_at"] for x in fee_snapshots)
        permission_status={x["exchange"]:x["permission_status"] for x in fee_snapshots}
        registry=[{"name":x.name,"current_yield":x.current_yield,"yield_type":x.yield_type,"available_for_new_capital":x.available_for_new_capital,
            "retrieved_at":x.retrieved_at,"source":x.source,"confidence":x.confidence,"source_status":x.source_status} for x in self.settings.external_yield_benchmarks]
        self.repo.save_external_yield_snapshots(registry)
        benchmark=self.repo.save_benchmark_snapshot({"benchmark_name":self.settings.benchmark.name,"benchmark_aer":self.settings.benchmark.aer_pct,
            "retrieved_at":self.settings.benchmark.retrieved_at,"source":self.settings.benchmark.source,"source_status":self.settings.benchmark.source_status,
            "selection":"BEST_AVAILABLE_EXTERNAL_YIELD","registry":registry})
        benchmark_hash=benchmark["snapshot_hash"]
        burnin_id=uuid.uuid4().hex[:16]; now=datetime.now(UTC); config_hash=self._config_hash()
        strategy={"scanner":self.settings.scanner.__dict__,"costs":{"holding_period_hours":self.settings.costs.holding_period_hours},"shadow":self.settings.shadow.__dict__,
            "economic_validation":self.settings.economic_validation.__dict__,"asset_tiers":self.settings.asset_tiers.__dict__,
            "deployment_state":deployment.current().value,"canary_firewall":self.settings.canary_firewall.__dict__}
        strategy_json=json.dumps(strategy,sort_keys=True);strategy_hash=hashlib.sha256(strategy_json.encode()).hexdigest()
        risk_limits={"risk_budget":self.settings.risk_budget.__dict__,"survivability":self.settings.survivability.__dict__,"allocator":self.settings.allocator.__dict__}
        with sqlite3.connect(self.repo.db_path) as db:
            db.execute("INSERT INTO burnin_runs(burnin_id,status,started_at,git_commit,config_hash,virtual_capital,strategy_json,adapter_versions_json,fee_snapshot_hash,fee_snapshot_json,fee_mode,fee_retrieved_at,permission_status_json,name,benchmark_snapshot_hash,benchmark_snapshot_json,risk_limits_json,strategy_parameters_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (burnin_id,"RUNNING",now.isoformat(),commit,config_hash,self.settings.shadow.virtual_capital,strategy_json,json.dumps({x:__version__ for x in formal}),fee_hash,json.dumps(fee_snapshots),ACCOUNT_API,retrieved_at,json.dumps(permission_status,sort_keys=True),self.settings.economic_validation.name,benchmark_hash,json.dumps(benchmark,sort_keys=True),json.dumps(risk_limits,sort_keys=True),strategy_hash))
        return self.status()
    def mark_public_default_baseline(self)->dict:
        current=self.status(validate=False)
        if not current:raise RuntimeError("no burn-in run exists")
        if current["status"]!="RUNNING":raise RuntimeError("latest burn-in is not running")
        now=datetime.now(UTC).isoformat()
        reason="PUBLIC_DEFAULT fee baseline only; excluded from final profitability scoring"
        with sqlite3.connect(self.repo.db_path) as db:
            db.execute("UPDATE burnin_runs SET status='PUBLIC_DEFAULT_FEE_BASELINE',ended_at=?,invalid_reason=?,fee_mode='PUBLIC_DEFAULT' WHERE burnin_id=?",(now,reason,current["burnin_id"]))
        return self.status(validate=False)
    def status(self,validate:bool=True)->dict|None:
        with sqlite3.connect(self.repo.db_path) as db:
            db.row_factory=sqlite3.Row; row=db.execute("SELECT * FROM burnin_runs ORDER BY started_at DESC LIMIT 1").fetchone()
            if not row:return None
            result=dict(row)
            commit,dirty=_git_state()
            invalid_config=result["config_hash"]!=self._config_hash()
            invalid_code=result["git_commit"]!="unavailable" and (commit!=result["git_commit"] or dirty)
            if validate and result["status"]=="RUNNING" and (invalid_config or invalid_code):
                reason="core config changed after burn-in start" if invalid_config else "source code or git commit changed after burn-in start"
                db.execute("UPDATE burnin_runs SET status='BURN_IN_INVALIDATED',invalid_reason=?,ended_at=? WHERE burnin_id=?",(reason,datetime.now(UTC).isoformat(),result["burnin_id"]))
                result["status"]="BURN_IN_INVALIDATED";result["invalid_reason"]=reason
            return result
    def report(self)->dict:
        status=self.status()
        if not status:raise RuntimeError("no burn-in run exists")
        start=datetime.fromisoformat(status["started_at"]);end=datetime.fromisoformat(status["ended_at"]) if status.get("ended_at") else datetime.now(UTC);scans=self.repo.scans_between(start,end)
        positions=self.repo.all_positions("default"); relevant=[x for x in positions if start<=datetime.fromisoformat(x["detected_at"])<=end]
        opportunities=[]
        for scan in scans:opportunities.extend(self.repo.scan_payload(scan["scan_id"])["opportunities"])
        formal=set(self.settings.economic_validation.formal_exchanges)
        hard=Counter(r for x in opportunities for r in x.get("hard_reject_reasons",[]));executable=[x for x in opportunities if not x.get("filtered") and x.get("asset_tier") in ("TIER_A_CORE","TIER_B_SELECTIVE") and x.get("survival_adjusted_apr") is not None and x.get("spot_exchange") in formal and x.get("perp_exchange") in formal]
        qualified=[x for x in executable if x.get("economic_qualified")];best=max(executable,key=lambda x:float(x.get("survival_adjusted_apr") or -1e12),default=None)
        benchmark=json.loads(status["benchmark_snapshot_json"]) if status.get("benchmark_snapshot_json") else None;benchmark_apr=float(benchmark["benchmark_aer"]) if benchmark else None
        best_survival=float(best["survival_adjusted_apr"]) if best else None;best_excess=best_survival-benchmark_apr if best_survival is not None and benchmark_apr is not None else None
        nav=self.repo.nav_snapshots("default",start,end);peak=float(nav[0]["nav"]) if nav else self.settings.shadow.virtual_capital;max_drawdown=0.0
        for point in nav:peak=max(peak,float(point["nav"]));max_drawdown=max(max_drawdown,peak-float(point["nav"]))
        decisions=self.repo.shadow_decisions_between(start,end)
        duration_days=(end-start).total_seconds()/86400
        phase="PHASE_1_14_DAY_MINIMUM" if duration_days<self.settings.economic_validation.phase_1_days else "PHASE_2_30_DAY_ECONOMIC_VALIDATION" if duration_days<self.settings.economic_validation.phase_2_days else "PHASE_3_60_DAY_CONFIRMATION"
        report={"burnin_id":status["burnin_id"],"name":status.get("name"),"status":status["status"],"phase":phase,"started_at":status["started_at"],"ended_at":status.get("ended_at"),"duration_hours":(end-start).total_seconds()/3600,
            "scans":len(scans),"positions":len(relevant),"closed":sum(x["state"]=="CLOSED" for x in relevant),"failed":sum(x["state"]=="FAILED" for x in relevant),
            "realized_net_pnl":sum(float(x["realized_net_pnl"] or 0) for x in relevant),"invalid_reason":status.get("invalid_reason"),
            "hard_reject_count":sum(bool(x.get("hard_reject_reasons")) for x in opportunities),"hard_reject_reasons":dict(hard),
            "extreme_funding_detected":sum(float(x.get("funding_extremeness_score") or 0)>=55 for x in opportunities),"extreme_funding_rejected":sum(float(x.get("funding_extremeness_score") or 0)>=55 and x.get("filtered") for x in opportunities),
            "venue_divergence_alerts":sum("VENUE_FUNDING_DIVERGENCE" in x.get("risk_flags",[]) for x in opportunities),
            "average_survival_adjusted_apr":sum(float(x["survival_adjusted_apr"]) for x in executable)/len(executable) if executable else None,
            "fee_snapshot_hash":status.get("fee_snapshot_hash"),"fee_mode":status.get("fee_mode") or "PUBLIC_DEFAULT",
            "fee_retrieved_at":status.get("fee_retrieved_at"),"permission_status":json.loads(status["permission_status_json"]) if status.get("permission_status_json") else {},
            "benchmark_snapshot_hash":status.get("benchmark_snapshot_hash"),"benchmark_snapshot":benchmark,
            "qualified_positions":len(qualified),"best_tier_ab_survival_adjusted_apr":best_survival,"best_excess_apr":best_excess,
            "decision":"TRADE" if qualified else "NO_TRADE","portfolio_nav":float(nav[-1]["nav"]) if nav else self.settings.shadow.virtual_capital,"max_drawdown":max_drawdown,
            "minimum_liquidation_buffer_pct":min((float(x["minimum_liquidation_buffer_pct"]) for x in nav if x.get("minimum_liquidation_buffer_pct") is not None),default=None),
            "hold_decisions":sum(x["action"]=="HOLD" for x in decisions),"rotate_decisions":sum(x["action"]=="ROTATE" for x in decisions),
            "evidence_conclusion":"INSUFFICIENT_DATA" if duration_days<self.settings.economic_validation.phase_1_days else "NO"}
        with sqlite3.connect(self.repo.db_path) as db:db.execute("UPDATE burnin_runs SET report_json=? WHERE burnin_id=?",(json.dumps(report),status["burnin_id"]))
        return report
    def _config_hash(self)->str:return hashlib.sha256(self.settings.config_path.read_bytes()).hexdigest()


def _git_commit()->str:
    return _git_state()[0]


def _git_state()->tuple[str,bool]:
    try:
        root=str(Path.cwd().resolve()).replace("\\","/")
        base=["git","-c",f"safe.directory={root}"]
        commit=subprocess.run(base+["rev-parse","HEAD"],capture_output=True,text=True,timeout=2,check=True).stdout.strip()
        dirty=bool(subprocess.run(base+["status","--porcelain","--untracked-files=no"],capture_output=True,text=True,timeout=2,check=True).stdout.strip())
        return commit,dirty
    except Exception:return "unavailable",False
