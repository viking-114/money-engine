from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from money_engine.models import ScanResult
from money_engine import __version__


class Repository:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                PRAGMA foreign_keys=ON;
                CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS scans (
                    scan_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, completed_at TEXT NOT NULL,
                    market_count INTEGER NOT NULL, opportunity_count INTEGER NOT NULL, exchange_errors_json TEXT NOT NULL,
                    engine_version TEXT NOT NULL DEFAULT '0.2.0'
                );
                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, scan_id TEXT NOT NULL, exchange TEXT NOT NULL,
                    symbol TEXT NOT NULL, base_asset TEXT NOT NULL, quote_asset TEXT NOT NULL, market_type TEXT NOT NULL,
                    price REAL, bid REAL, ask REAL, mark_price REAL, index_price REAL, funding_rate REAL,
                    funding_interval_hours REAL, next_funding_time TEXT, open_interest REAL, volume_24h REAL,
                    observed_at TEXT NOT NULL, mapping_confident INTEGER NOT NULL, raw_json TEXT NOT NULL,
                    FOREIGN KEY(scan_id) REFERENCES scans(scan_id)
                );
                CREATE INDEX IF NOT EXISTS idx_observations_market ON observations(exchange, base_asset, quote_asset, observed_at);
                CREATE TABLE IF NOT EXISTS opportunities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, scan_id TEXT NOT NULL, symbol TEXT NOT NULL,
                    quote_asset TEXT,
                    spot_exchange TEXT NOT NULL, perp_exchange TEXT NOT NULL, strategy TEXT NOT NULL,
                    gross_apr REAL NOT NULL, estimated_net_apr REAL NOT NULL, funding_rate REAL NOT NULL,
                    basis_pct REAL NOT NULL, round_trip_cost_pct REAL NOT NULL, confidence_score INTEGER NOT NULL,
                    filtered INTEGER NOT NULL, observed_at TEXT NOT NULL, raw_json TEXT NOT NULL,
                    FOREIGN KEY(scan_id) REFERENCES scans(scan_id)
                );
                CREATE INDEX IF NOT EXISTS idx_opportunities_rank ON opportunities(observed_at, estimated_net_apr DESC);
                CREATE TABLE IF NOT EXISTS order_books (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, scan_id TEXT NOT NULL, exchange TEXT NOT NULL, symbol TEXT NOT NULL,
                    base_asset TEXT NOT NULL, quote_asset TEXT NOT NULL, market_type TEXT NOT NULL, observed_at TEXT NOT NULL,
                    book_json TEXT NOT NULL, UNIQUE(scan_id,exchange,symbol,market_type,observed_at)
                );
                CREATE INDEX IF NOT EXISTS idx_books_replay ON order_books(observed_at,exchange,base_asset,quote_asset,market_type);
                CREATE TABLE IF NOT EXISTS portfolios (
                    portfolio_id TEXT PRIMARY KEY, name TEXT NOT NULL, virtual_capital REAL NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS shadow_positions (
                    position_id TEXT PRIMARY KEY, portfolio_id TEXT NOT NULL, state TEXT NOT NULL, symbol TEXT NOT NULL, quote_asset TEXT NOT NULL,
                    spot_exchange TEXT NOT NULL, perp_exchange TEXT NOT NULL, notional REAL NOT NULL, leverage REAL NOT NULL,
                    detected_at TEXT NOT NULL, opened_at TEXT, closed_at TEXT, entry_spot REAL, entry_perp REAL, exit_spot REAL, exit_perp REAL,
                    spot_quantity REAL NOT NULL DEFAULT 0, perp_quantity REAL NOT NULL DEFAULT 0, entry_basis_pct REAL,
                    fees REAL NOT NULL DEFAULT 0, slippage REAL NOT NULL DEFAULT 0, funding_pnl REAL NOT NULL DEFAULT 0,
                    basis_pnl REAL NOT NULL DEFAULT 0, realized_net_pnl REAL, predicted_gross_return REAL, predicted_net_return REAL,
                    predicted_net_apr REAL, exit_reason TEXT, updated_at TEXT NOT NULL, raw_json TEXT NOT NULL,
                    FOREIGN KEY(portfolio_id) REFERENCES portfolios(portfolio_id)
                );
                CREATE INDEX IF NOT EXISTS idx_shadow_active ON shadow_positions(portfolio_id,state,updated_at);
                CREATE TABLE IF NOT EXISTS shadow_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT, position_id TEXT NOT NULL, sequence INTEGER NOT NULL,
                    from_state TEXT, to_state TEXT NOT NULL, event_time TEXT NOT NULL, event_type TEXT NOT NULL, details_json TEXT NOT NULL,
                    UNIQUE(position_id,sequence), FOREIGN KEY(position_id) REFERENCES shadow_positions(position_id)
                );
                CREATE TABLE IF NOT EXISTS funding_settlements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, position_id TEXT NOT NULL, settlement_time TEXT NOT NULL, funding_rate REAL NOT NULL,
                    notional REAL NOT NULL, amount REAL NOT NULL, UNIQUE(position_id,settlement_time)
                );
                CREATE TABLE IF NOT EXISTS burnin_runs (
                    burnin_id TEXT PRIMARY KEY, status TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT, git_commit TEXT NOT NULL,
                    config_hash TEXT NOT NULL, virtual_capital REAL NOT NULL, strategy_json TEXT NOT NULL, adapter_versions_json TEXT NOT NULL,
                    invalid_reason TEXT, report_json TEXT
                );
                CREATE TABLE IF NOT EXISTS incidents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, occurred_at TEXT NOT NULL, exchange TEXT, severity TEXT NOT NULL,
                    kind TEXT NOT NULL, details TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fee_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, exchange TEXT NOT NULL, market_type TEXT NOT NULL,
                    symbol_or_category TEXT NOT NULL, maker_fee_pct REAL NOT NULL, taker_fee_pct REAL NOT NULL,
                    fee_source TEXT NOT NULL, retrieved_at TEXT NOT NULL, permission_status TEXT NOT NULL DEFAULT 'UNVERIFIED_PERMISSION', fee_details_json TEXT,
                    UNIQUE(exchange,market_type,symbol_or_category,retrieved_at)
                );
                CREATE INDEX IF NOT EXISTS idx_fee_snapshot_latest ON fee_snapshots(exchange,market_type,retrieved_at DESC);
                CREATE TABLE IF NOT EXISTS fee_reconciliation_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, exchange TEXT NOT NULL, market_type TEXT NOT NULL,
                    symbol TEXT NOT NULL, side TEXT NOT NULL, liquidity_role TEXT NOT NULL, notional REAL NOT NULL,
                    gross_fee_paid REAL NOT NULL, bnb_discount REAL NOT NULL, referral_rebate REAL NOT NULL,
                    other_rebate REAL NOT NULL, net_economic_fee REAL NOT NULL, source TEXT NOT NULL, observed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS benchmark_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, benchmark_name TEXT NOT NULL, benchmark_aer REAL NOT NULL,
                    retrieved_at TEXT NOT NULL, source TEXT NOT NULL, source_status TEXT NOT NULL,
                    snapshot_hash TEXT NOT NULL UNIQUE, raw_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS portfolio_nav_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, portfolio_id TEXT NOT NULL, observed_at TEXT NOT NULL,
                    nav REAL NOT NULL, daily_pnl REAL NOT NULL, realized_pnl REAL NOT NULL, unrealized_basis_pnl REAL NOT NULL,
                    funding_pnl REAL NOT NULL, fees REAL NOT NULL, slippage REAL NOT NULL, margin_utilization_pct REAL NOT NULL,
                    minimum_liquidation_buffer_pct REAL, raw_json TEXT NOT NULL, UNIQUE(portfolio_id,observed_at)
                );
                CREATE TABLE IF NOT EXISTS shadow_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, observed_at TEXT NOT NULL, action TEXT NOT NULL,
                    current_position_id TEXT, candidate_symbol TEXT NOT NULL, details_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deployment_state_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT, occurred_at TEXT NOT NULL, from_state TEXT,
                    to_state TEXT NOT NULL, approved_by TEXT NOT NULL, reason TEXT NOT NULL,
                    approval_reference TEXT NOT NULL, approval_type TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS external_yield_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, current_yield REAL NOT NULL,
                    yield_type TEXT NOT NULL, available_for_new_capital INTEGER NOT NULL, retrieved_at TEXT NOT NULL,
                    source TEXT NOT NULL, confidence REAL NOT NULL, raw_json TEXT NOT NULL,
                    UNIQUE(name,retrieved_at,source)
                );
                CREATE TABLE IF NOT EXISTS execution_reconciliations (
                    reconciliation_id TEXT PRIMARY KEY, shadow_position_id TEXT NOT NULL, canary_trade_id TEXT NOT NULL UNIQUE,
                    predicted_fill REAL NOT NULL, actual_fill REAL NOT NULL, predicted_fee REAL NOT NULL, actual_fee REAL NOT NULL,
                    predicted_slippage REAL NOT NULL, actual_slippage REAL NOT NULL, predicted_funding REAL NOT NULL, actual_funding REAL NOT NULL,
                    predicted_pnl REAL NOT NULL, actual_pnl REAL NOT NULL, fill_error REAL NOT NULL, fee_error REAL NOT NULL,
                    slippage_error REAL NOT NULL, funding_error REAL NOT NULL, pnl_error REAL NOT NULL,
                    recorded_at TEXT NOT NULL, source TEXT NOT NULL, raw_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS account_fee_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, discovery_run_id TEXT NOT NULL,
                    exchange TEXT NOT NULL, account_reference TEXT NOT NULL, account_tier TEXT NOT NULL,
                    product_type TEXT NOT NULL, symbol TEXT NOT NULL, maker_fee_pct REAL, taker_fee_pct REAL,
                    discount_enabled INTEGER, discount_asset TEXT, discount_rate_if_known REAL,
                    fee_source TEXT NOT NULL, verified_at TEXT NOT NULL, valid_from TEXT NOT NULL,
                    raw_payload_hash TEXT NOT NULL, stale INTEGER NOT NULL, permission_status TEXT NOT NULL,
                    details_json TEXT, account_mode TEXT NOT NULL DEFAULT 'UNVERIFIED',
                    base_maker_rate_pct REAL, base_taker_rate_pct REAL, charged_maker_rate_pct REAL,
                    charged_taker_rate_pct REAL, referral_rebate_rate REAL, other_rebate_rate REAL,
                    economic_effective_maker_rate_pct REAL, economic_effective_taker_rate_pct REAL,
                    discount_source TEXT NOT NULL DEFAULT 'UNVERIFIED', rebate_source TEXT NOT NULL DEFAULT 'UNVERIFIED',
                    verification_status TEXT NOT NULL DEFAULT 'UNVERIFIED',
                    UNIQUE(discovery_run_id,exchange,account_reference,product_type,symbol)
                );
                CREATE INDEX IF NOT EXISTS idx_account_fee_profile_latest
                    ON account_fee_profiles(exchange,product_type,symbol,verified_at DESC);
                CREATE TABLE IF NOT EXISTS fee_discovery_audits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, discovery_run_id TEXT NOT NULL,
                    exchange TEXT NOT NULL, status TEXT NOT NULL, permission_status TEXT NOT NULL,
                    profile_count INTEGER NOT NULL, error_code TEXT, warning TEXT,
                    occurred_at TEXT NOT NULL, UNIQUE(discovery_run_id,exchange)
                );
                CREATE TABLE IF NOT EXISTS account_fee_snapshot_v1 (
                    fee_snapshot_hash TEXT PRIMARY KEY, discovery_run_id TEXT NOT NULL,
                    created_at TEXT NOT NULL, payload_json TEXT NOT NULL
                );
            """)
            opportunity_columns={row[1] for row in db.execute("PRAGMA table_info(opportunities)")}
            if "quote_asset" not in opportunity_columns:
                db.execute("ALTER TABLE opportunities ADD COLUMN quote_asset TEXT")
                db.execute("UPDATE opportunities SET quote_asset=json_extract(raw_json,'$.quote_asset') WHERE quote_asset IS NULL")
            scan_columns={row[1] for row in db.execute("PRAGMA table_info(scans)")}
            if "engine_version" not in scan_columns:
                db.execute("ALTER TABLE scans ADD COLUMN engine_version TEXT")
                db.execute("UPDATE scans SET engine_version='0.1.0' WHERE engine_version IS NULL")
            # V0.2 introduced persisted order books; this safely identifies scans written
            # during the upgrade before the engine_version column migration ran.
            db.execute("UPDATE scans SET engine_version='0.2.0' WHERE scan_id IN (SELECT DISTINCT scan_id FROM order_books)")
            burnin_columns={row[1] for row in db.execute("PRAGMA table_info(burnin_runs)")}
            if "fee_snapshot_hash" not in burnin_columns:db.execute("ALTER TABLE burnin_runs ADD COLUMN fee_snapshot_hash TEXT")
            if "fee_snapshot_json" not in burnin_columns:db.execute("ALTER TABLE burnin_runs ADD COLUMN fee_snapshot_json TEXT")
            if "fee_mode" not in burnin_columns:db.execute("ALTER TABLE burnin_runs ADD COLUMN fee_mode TEXT")
            if "fee_retrieved_at" not in burnin_columns:db.execute("ALTER TABLE burnin_runs ADD COLUMN fee_retrieved_at TEXT")
            if "permission_status_json" not in burnin_columns:db.execute("ALTER TABLE burnin_runs ADD COLUMN permission_status_json TEXT")
            if "name" not in burnin_columns:db.execute("ALTER TABLE burnin_runs ADD COLUMN name TEXT")
            if "benchmark_snapshot_hash" not in burnin_columns:db.execute("ALTER TABLE burnin_runs ADD COLUMN benchmark_snapshot_hash TEXT")
            if "benchmark_snapshot_json" not in burnin_columns:db.execute("ALTER TABLE burnin_runs ADD COLUMN benchmark_snapshot_json TEXT")
            if "risk_limits_json" not in burnin_columns:db.execute("ALTER TABLE burnin_runs ADD COLUMN risk_limits_json TEXT")
            if "strategy_parameters_hash" not in burnin_columns:db.execute("ALTER TABLE burnin_runs ADD COLUMN strategy_parameters_hash TEXT")
            fee_columns={row[1] for row in db.execute("PRAGMA table_info(fee_snapshots)")}
            if "permission_status" not in fee_columns:db.execute("ALTER TABLE fee_snapshots ADD COLUMN permission_status TEXT NOT NULL DEFAULT 'UNVERIFIED_PERMISSION'")
            if "fee_details_json" not in fee_columns:db.execute("ALTER TABLE fee_snapshots ADD COLUMN fee_details_json TEXT")
            profile_columns={row[1] for row in db.execute("PRAGMA table_info(account_fee_profiles)")}
            profile_additions={
                "account_mode":"TEXT NOT NULL DEFAULT 'UNVERIFIED'","base_maker_rate_pct":"REAL","base_taker_rate_pct":"REAL",
                "charged_maker_rate_pct":"REAL","charged_taker_rate_pct":"REAL","referral_rebate_rate":"REAL",
                "other_rebate_rate":"REAL","economic_effective_maker_rate_pct":"REAL","economic_effective_taker_rate_pct":"REAL",
                "discount_source":"TEXT NOT NULL DEFAULT 'UNVERIFIED'","rebate_source":"TEXT NOT NULL DEFAULT 'UNVERIFIED'",
                "verification_status":"TEXT NOT NULL DEFAULT 'UNVERIFIED'"}
            for column,declaration in profile_additions.items():
                if column not in profile_columns:db.execute(f"ALTER TABLE account_fee_profiles ADD COLUMN {column} {declaration}")
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(7,?)", (datetime.now(UTC).isoformat(),))
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(8,?)", (datetime.now(UTC).isoformat(),))
            db.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(9,?)", (datetime.now(UTC).isoformat(),))
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_observation_identity ON observations(scan_id,exchange,symbol,market_type,observed_at)")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_opportunity_identity ON opportunities(scan_id,symbol,quote_asset,spot_exchange,perp_exchange,strategy,observed_at)")

    def save(self, result: ScanResult) -> None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT OR IGNORE INTO scans(scan_id,started_at,completed_at,market_count,opportunity_count,exchange_errors_json,engine_version) VALUES (?, ?, ?, ?, ?, ?, ?)", (result.scan_id, result.started_at.isoformat(), result.completed_at.isoformat(), len(result.observations), len(result.opportunities), json.dumps(result.exchange_errors),__version__))
            db.executemany("""INSERT OR IGNORE INTO observations
                (scan_id,exchange,symbol,base_asset,quote_asset,market_type,price,bid,ask,mark_price,index_price,funding_rate,funding_interval_hours,next_funding_time,open_interest,volume_24h,observed_at,mapping_confident,raw_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", [
                (result.scan_id, x.exchange, x.symbol, x.base_asset, x.quote_asset, x.market_type, x.price, x.bid, x.ask, x.mark_price, x.index_price, x.funding_rate, x.funding_interval_hours, x.next_funding_time.isoformat() if x.next_funding_time else None, x.open_interest, x.volume_24h, x.timestamp.isoformat(), int(x.mapping_confident), json.dumps(x.to_dict())) for x in result.observations
            ])
            db.executemany("""INSERT OR IGNORE INTO opportunities
                (scan_id,symbol,quote_asset,spot_exchange,perp_exchange,strategy,gross_apr,estimated_net_apr,funding_rate,basis_pct,round_trip_cost_pct,confidence_score,filtered,observed_at,raw_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", [
                (result.scan_id, x.symbol, x.quote_asset, x.spot_exchange, x.perp_exchange, x.strategy, x.gross_apr, x.estimated_net_apr, x.funding_rate, x.basis_pct, x.estimated_round_trip_cost_pct, x.confidence_score, int(x.filtered), x.observed_at.isoformat(), json.dumps(x.to_dict())) for x in result.opportunities
            ])
            db.executemany("""INSERT OR IGNORE INTO order_books(scan_id,exchange,symbol,base_asset,quote_asset,market_type,observed_at,book_json)
                VALUES(?,?,?,?,?,?,?,?)""", [(result.scan_id, x.exchange, x.symbol, x.base_asset, x.quote_asset, x.market_type, x.timestamp.isoformat(), json.dumps(x.to_dict())) for x in result.order_books])

    def load_history(self, limit: int = 200) -> dict[tuple[str, str, str], dict[str, list[float]]]:
        self.initialize(); result: dict[tuple[str, str, str], dict[str, list[float]]] = {}
        with sqlite3.connect(self.db_path) as db:
            rows = db.execute("""SELECT exchange,base_asset,quote_asset,funding_rate,price,observed_at,raw_json FROM observations
                WHERE market_type='perp' AND funding_rate IS NOT NULL ORDER BY observed_at DESC LIMIT ?""", (limit * 100,)).fetchall()
            spot_rows = db.execute("""SELECT exchange,base_asset,quote_asset,price,observed_at FROM observations
                WHERE market_type='spot' AND price IS NOT NULL ORDER BY observed_at DESC LIMIT ?""", (limit * 100,)).fetchall()
        spots = {(e,b,q,t): p for e,b,q,p,t in spot_rows}
        seen_windows:set[tuple[str,str,str,str]]=set()
        for exchange, base, quote, funding, perp_price, observed, raw_json in rows:
            raw=json.loads(raw_json or "{}")
            # One sample per actual funding settlement window. Repeated scanner ticks
            # inside the same window are observations, not independent persistence evidence.
            window=str(raw.get("next_funding_time") or observed)
            identity=(exchange,base,quote,window)
            if identity in seen_windows:continue
            seen_windows.add(identity)
            key = (exchange, base, quote); item = result.setdefault(key, {"funding": [], "basis": [], "funding_times": []})
            if len(item["funding"]) < limit:
                item["funding"].append(float(funding));item["funding_times"].append(window)
            spot_price = spots.get((exchange,base,quote,observed))
            if spot_price and perp_price and len(item["basis"]) < limit: item["basis"].append((perp_price / spot_price - 1) * 100)
        for item in result.values():
            for field in ("funding","funding_times","basis"):item[field].reverse()
        return result

    def prune(self, retention_days: int) -> int:
        cutoff = (datetime.now(UTC) - timedelta(days=retention_days)).isoformat(); removed = 0
        with sqlite3.connect(self.db_path) as db:
            for table, column in (("order_books","observed_at"),("opportunities","observed_at"),("observations","observed_at"),("scans","completed_at")):
                cursor = db.execute(f"DELETE FROM {table} WHERE {column} < ?", (cutoff,)); removed += cursor.rowcount
        return removed

    def create_portfolio(self, portfolio_id: str, name: str, capital: float, created_at: datetime) -> None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT OR IGNORE INTO portfolios VALUES(?,?,?,?,?)", (portfolio_id,name,capital,created_at.isoformat(),"ACTIVE"))

    def portfolio(self, portfolio_id: str) -> dict | None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory = sqlite3.Row; row = db.execute("SELECT * FROM portfolios WHERE portfolio_id=?",(portfolio_id,)).fetchone()
            return dict(row) if row else None

    def save_shadow_position(self, payload: dict) -> None:
        columns = ["position_id","portfolio_id","state","symbol","quote_asset","spot_exchange","perp_exchange","notional","leverage","detected_at","opened_at","closed_at","entry_spot","entry_perp","exit_spot","exit_perp","spot_quantity","perp_quantity","entry_basis_pct","fees","slippage","funding_pnl","basis_pnl","realized_net_pnl","predicted_gross_return","predicted_net_return","predicted_net_apr","exit_reason","updated_at"]
        values = [payload.get(x) for x in columns] + [json.dumps(payload)]
        marks = ",".join("?" for _ in values)
        update = ",".join(f"{x}=excluded.{x}" for x in columns[1:]) + ",raw_json=excluded.raw_json"
        with sqlite3.connect(self.db_path) as db:
            db.execute(f"INSERT INTO shadow_positions({','.join(columns)},raw_json) VALUES({marks}) ON CONFLICT(position_id) DO UPDATE SET {update}", values)

    def add_shadow_event(self, position_id: str, from_state: str | None, to_state: str, event_time: datetime, event_type: str, details: dict) -> None:
        with sqlite3.connect(self.db_path) as db:
            seq = db.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM shadow_events WHERE position_id=?",(position_id,)).fetchone()[0]
            db.execute("INSERT INTO shadow_events(position_id,sequence,from_state,to_state,event_time,event_type,details_json) VALUES(?,?,?,?,?,?,?)",(position_id,seq,from_state,to_state,event_time.isoformat(),event_type,json.dumps(details)))

    def active_positions(self, portfolio_id: str) -> list[dict]:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row
            return [dict(x) for x in db.execute("SELECT * FROM shadow_positions WHERE portfolio_id=? AND state NOT IN ('CLOSED','REJECTED','FAILED') ORDER BY detected_at",(portfolio_id,))]

    def all_positions(self, portfolio_id: str) -> list[dict]:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row; return [dict(x) for x in db.execute("SELECT * FROM shadow_positions WHERE portfolio_id=? ORDER BY detected_at",(portfolio_id,))]

    def add_funding_settlement(self, position_id: str, when: datetime, rate: float, notional: float) -> bool:
        amount = notional * rate
        with sqlite3.connect(self.db_path) as db:
            cursor=db.execute("INSERT OR IGNORE INTO funding_settlements(position_id,settlement_time,funding_rate,notional,amount) VALUES(?,?,?,?,?)",(position_id,when.isoformat(),rate,notional,amount))
        return cursor.rowcount > 0

    def scans_between(self, start: datetime | None = None, end: datetime | None = None) -> list[dict]:
        clauses=[]; args=[]
        if start: clauses.append("completed_at>=?"); args.append(start.isoformat())
        if end: clauses.append("completed_at<=?"); args.append(end.isoformat())
        where=" WHERE "+" AND ".join(clauses) if clauses else ""
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row; return [dict(x) for x in db.execute("SELECT * FROM scans"+where+" ORDER BY completed_at",args)]

    def scan_payload(self, scan_id: str) -> dict:
        with sqlite3.connect(self.db_path) as db:
            obs=[json.loads(x[0]) for x in db.execute("SELECT raw_json FROM observations WHERE scan_id=?",(scan_id,))]
            opp=[json.loads(x[0]) for x in db.execute("SELECT raw_json FROM opportunities WHERE scan_id=?",(scan_id,))]
            books=[json.loads(x[0]) for x in db.execute("SELECT book_json FROM order_books WHERE scan_id=?",(scan_id,))]
        return {"observations":obs,"opportunities":opp,"order_books":books}

    def add_incident(self, exchange: str | None, severity: str, kind: str, details: str, when: datetime | None = None) -> None:
        with sqlite3.connect(self.db_path) as db: db.execute("INSERT INTO incidents(occurred_at,exchange,severity,kind,details) VALUES(?,?,?,?,?)",((when or datetime.now(UTC)).isoformat(),exchange,severity,kind,details))

    def incidents_between(self, start: datetime, end: datetime) -> list[dict]:
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row; return [dict(x) for x in db.execute("SELECT * FROM incidents WHERE occurred_at>=? AND occurred_at<? ORDER BY occurred_at",(start.isoformat(),end.isoformat()))]

    def save_fee_snapshots(self,snapshots:list) -> None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.executemany("INSERT OR IGNORE INTO fee_snapshots(exchange,market_type,symbol_or_category,maker_fee_pct,taker_fee_pct,fee_source,retrieved_at,permission_status,fee_details_json) VALUES(?,?,?,?,?,?,?,?,?)",[(x.exchange,x.market_type,x.symbol_or_category,x.maker_fee_pct,x.taker_fee_pct,x.fee_source,x.retrieved_at.isoformat(),x.permission_status,json.dumps(x.fee_details) if x.fee_details is not None else None) for x in snapshots])

    def save_fee_discovery_run(self, discovery_run_id: str, results: list) -> None:
        """Persist normalized profiles and a separate status audit; raw API payloads are never stored."""
        self.initialize(); occurred_at=datetime.now(UTC).isoformat()
        profiles=[profile for result in results for profile in result.profiles]
        with sqlite3.connect(self.db_path) as db:
            db.executemany("""INSERT OR IGNORE INTO account_fee_profiles(
                discovery_run_id,exchange,account_reference,account_tier,product_type,symbol,maker_fee_pct,taker_fee_pct,
                discount_enabled,discount_asset,discount_rate_if_known,fee_source,verified_at,valid_from,raw_payload_hash,
                stale,permission_status,details_json,account_mode,base_maker_rate_pct,base_taker_rate_pct,
                charged_maker_rate_pct,charged_taker_rate_pct,referral_rebate_rate,other_rebate_rate,
                economic_effective_maker_rate_pct,economic_effective_taker_rate_pct,discount_source,rebate_source,
                verification_status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",[
                (discovery_run_id,x.exchange,x.account_reference,x.account_tier,x.product_type,x.symbol,x.maker_fee_pct,x.taker_fee_pct,
                 None if x.discount_enabled is None else int(x.discount_enabled),x.discount_asset,x.discount_rate_if_known,x.fee_source,
                 x.verified_at.isoformat(),x.valid_from.isoformat(),x.raw_payload_hash,int(x.stale),x.permission_status,
                 json.dumps(x.details,sort_keys=True) if x.details is not None else None,x.account_mode,x.base_maker_rate_pct,
                 x.base_taker_rate_pct,x.charged_maker_rate_pct,x.charged_taker_rate_pct,x.referral_rebate_rate,
                 x.other_rebate_rate,x.economic_effective_maker_rate_pct,x.economic_effective_taker_rate_pct,
                 x.discount_source,x.rebate_source,x.verification_status) for x in profiles])
            db.executemany("""INSERT OR IGNORE INTO fee_discovery_audits(
                discovery_run_id,exchange,status,permission_status,profile_count,error_code,warning,occurred_at)
                VALUES(?,?,?,?,?,?,?,?)""",[(discovery_run_id,x.exchange,x.status,x.permission_status,len(x.profiles),x.error_code,x.warning,occurred_at) for x in results])
        snapshots=[snapshot for result in results for snapshot in result.snapshots]
        if snapshots:self.save_fee_snapshots(snapshots)

    def save_account_fee_snapshot_v1(self, discovery_run_id: str, snapshot: dict) -> None:
        self.initialize();payload=json.dumps(snapshot,sort_keys=True,separators=(",",":"),ensure_ascii=False)
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT OR IGNORE INTO account_fee_snapshot_v1(fee_snapshot_hash,discovery_run_id,created_at,payload_json) VALUES(?,?,?,?)",
                       (snapshot["fee_snapshot_hash"],discovery_run_id,datetime.now(UTC).isoformat(),payload))

    def latest_account_fee_profiles(self) -> list[dict]:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row
            return [dict(row) for row in db.execute("""SELECT p.* FROM account_fee_profiles p JOIN (
                SELECT exchange,product_type,symbol,MAX(verified_at) ts FROM account_fee_profiles
                GROUP BY exchange,product_type,symbol) latest ON p.exchange=latest.exchange
                AND p.product_type=latest.product_type AND p.symbol=latest.symbol AND p.verified_at=latest.ts
                ORDER BY p.exchange,p.product_type,p.symbol""")]

    def fee_discovery_audit(self, discovery_run_id: str) -> list[dict]:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row
            return [dict(row) for row in db.execute("SELECT * FROM fee_discovery_audits WHERE discovery_run_id=? ORDER BY exchange",(discovery_run_id,))]

    def latest_fee_snapshots(self)->list[dict]:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row
            return [dict(x) for x in db.execute("""SELECT f.* FROM fee_snapshots f JOIN
                (SELECT exchange,market_type,MAX(retrieved_at) ts FROM fee_snapshots GROUP BY exchange,market_type) x
                ON f.exchange=x.exchange AND f.market_type=x.market_type AND f.retrieved_at=x.ts ORDER BY f.exchange,f.market_type""")]

    def add_fee_reconciliation(self,exchange:str,market_type:str,symbol:str,side:str,liquidity_role:str,breakdown,source:str,observed_at:datetime)->None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT INTO fee_reconciliation_ledger(exchange,market_type,symbol,side,liquidity_role,notional,gross_fee_paid,bnb_discount,referral_rebate,other_rebate,net_economic_fee,source,observed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(exchange,market_type,symbol,side,liquidity_role,breakdown.notional,breakdown.gross_fee_paid,breakdown.bnb_discount,breakdown.referral_rebate,breakdown.other_rebate,breakdown.net_economic_fee,source,observed_at.isoformat()))

    def save_benchmark_snapshot(self,snapshot:dict)->dict:
        self.initialize();raw=json.dumps(snapshot,sort_keys=True);import hashlib;snapshot_hash=hashlib.sha256(raw.encode()).hexdigest()
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT OR IGNORE INTO benchmark_snapshots(benchmark_name,benchmark_aer,retrieved_at,source,source_status,snapshot_hash,raw_json) VALUES(?,?,?,?,?,?,?)",(snapshot["benchmark_name"],snapshot["benchmark_aer"],snapshot["retrieved_at"],snapshot["source"],snapshot["source_status"],snapshot_hash,raw))
        return {**snapshot,"snapshot_hash":snapshot_hash}

    def latest_benchmark_snapshot(self)->dict|None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row;row=db.execute("SELECT * FROM benchmark_snapshots ORDER BY retrieved_at DESC,id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def save_nav_snapshot(self,payload:dict)->None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.execute("INSERT OR REPLACE INTO portfolio_nav_snapshots(portfolio_id,observed_at,nav,daily_pnl,realized_pnl,unrealized_basis_pnl,funding_pnl,fees,slippage,margin_utilization_pct,minimum_liquidation_buffer_pct,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(payload["portfolio_id"],payload["observed_at"],payload["nav"],payload["daily_pnl"],payload["realized_pnl"],payload["unrealized_basis_pnl"],payload["funding_pnl"],payload["fees"],payload["slippage"],payload["margin_utilization_pct"],payload.get("minimum_liquidation_buffer_pct"),json.dumps(payload)))

    def nav_snapshots(self,portfolio_id:str,start:datetime|None=None,end:datetime|None=None)->list[dict]:
        clauses=["portfolio_id=?"];args:list=[portfolio_id]
        if start:clauses.append("observed_at>=?");args.append(start.isoformat())
        if end:clauses.append("observed_at<=?");args.append(end.isoformat())
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row;return [dict(x) for x in db.execute("SELECT * FROM portfolio_nav_snapshots WHERE "+" AND ".join(clauses)+" ORDER BY observed_at",args)]

    def add_shadow_decision(self,observed_at:datetime,action:str,current_position_id:str|None,candidate_symbol:str,details:dict)->None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:db.execute("INSERT INTO shadow_decisions(observed_at,action,current_position_id,candidate_symbol,details_json) VALUES(?,?,?,?,?)",(observed_at.isoformat(),action,current_position_id,candidate_symbol,json.dumps(details)))

    def shadow_decisions_between(self,start:datetime,end:datetime)->list[dict]:
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row;return [dict(x) for x in db.execute("SELECT * FROM shadow_decisions WHERE observed_at>=? AND observed_at<? ORDER BY observed_at",(start.isoformat(),end.isoformat()))]

    def add_deployment_state_event(self,from_state:str|None,to_state:str,occurred_at:datetime,approved_by:str,reason:str,approval_reference:str,approval_type:str)->None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:db.execute("INSERT INTO deployment_state_events(occurred_at,from_state,to_state,approved_by,reason,approval_reference,approval_type) VALUES(?,?,?,?,?,?,?)",(occurred_at.isoformat(),from_state,to_state,approved_by,reason,approval_reference,approval_type))

    def latest_deployment_state(self)->dict|None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row;row=db.execute("SELECT * FROM deployment_state_events ORDER BY event_id DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def deployment_state_history(self)->list[dict]:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row;return [dict(x) for x in db.execute("SELECT * FROM deployment_state_events ORDER BY event_id")]

    def save_external_yield_snapshots(self,snapshots:list[dict])->None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.executemany("INSERT OR IGNORE INTO external_yield_snapshots(name,current_yield,yield_type,available_for_new_capital,retrieved_at,source,confidence,raw_json) VALUES(?,?,?,?,?,?,?,?)",[(x["name"],x["current_yield"],x["yield_type"],int(x["available_for_new_capital"]),x["retrieved_at"],x["source"],x["confidence"],json.dumps(x,sort_keys=True)) for x in snapshots])

    def latest_external_yield_snapshots(self)->list[dict]:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row;return [dict(x) for x in db.execute("""SELECT y.* FROM external_yield_snapshots y JOIN
                (SELECT name,MAX(retrieved_at) retrieved_at FROM external_yield_snapshots GROUP BY name) latest
                ON y.name=latest.name AND y.retrieved_at=latest.retrieved_at ORDER BY y.name""")]

    def save_execution_reconciliation(self,item,recorded_at:datetime,source:str="CANARY_RECONCILIATION")->None:
        self.initialize();p=item.predicted;a=item.actual
        with sqlite3.connect(self.db_path) as db:db.execute("INSERT INTO execution_reconciliations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(item.reconciliation_id,item.shadow_position_id,item.canary_trade_id,p.fill,a.fill,p.fee,a.fee,p.slippage,a.slippage,p.funding,a.funding,p.pnl,a.pnl,item.fill_error,item.fee_error,item.slippage_error,item.funding_error,item.pnl_error,recorded_at.isoformat(),source,json.dumps(item.to_dict(),sort_keys=True)))

    def execution_reconciliations(self)->list[dict]:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row;return [dict(x) for x in db.execute("SELECT * FROM execution_reconciliations ORDER BY recorded_at")]

    def active_burnin_fee_snapshots(self)->list[dict]|None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            row=db.execute("SELECT fee_snapshot_json FROM burnin_runs WHERE status='RUNNING' ORDER BY started_at DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def latest_burnin_run(self)->dict|None:
        self.initialize()
        with sqlite3.connect(self.db_path) as db:
            db.row_factory=sqlite3.Row;row=db.execute("SELECT * FROM burnin_runs ORDER BY started_at DESC LIMIT 1").fetchone()
        return dict(row) if row else None


def save_json(result: ScanResult, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"scan-{result.scan_id}.json"
    path.write_text(json.dumps(result.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    return path
