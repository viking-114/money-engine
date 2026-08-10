# Money Engine V0.2 RC1 Economic Validation

Money Engine is a private, read-only funding-arbitrage research system. It collects public market data from Binance, Bybit, OKX, and Hyperliquid, normalizes spot and perpetual markets, evaluates same-exchange and cross-exchange `Long Spot + Short Perpetual` candidates, and records scans, replay results, and simulated shadow positions in local SQLite.

## Safety boundary

**NO LIVE TRADING.** This repository contains no order submission, transfer, withdrawal, wallet, private-key, or automatic execution path. `LiveExecution` always raises `LiveTradingDisabledError`. Fee discovery is read-only and optional; its credentials are accepted only through environment variables and are never persisted. Hyperliquid uses a public address only.

If a configured account exposes dangerous permissions, fee discovery fails closed. If credentials are absent, it records `WAITING_FOR_CREDENTIALS` without creating a numeric profile. API errors and schema changes never fall back to a fee that can enter executable ranking.

The deployment lifecycle defaults to `SHADOW_ONLY`. Its states are `SHADOW_ONLY`, `SHADOW_VALIDATED`, `LIVE_CANARY`, `LIVE_PILOT`, `STANDBY_READY`, `ACTIVE`, and `SUSPENDED`. Every transition requires an explicit expected current state plus a named human approver, reason, and approval reference, all stored in an append-only audit history. The program never promotes itself. This build rejects every transition into a Live state because `LiveExecution` remains disabled.

## Install and verify

```powershell
python -m pip install -e ".[dev]"
python -m compileall -q money_engine
python -m pytest
```

Python 3.11 or newer is required. Copy `.env.example` only when selecting another config or performing optional read-only fee discovery.

## Core commands

```powershell
# Real public-data scan; --shadow runs only the local simulation state machine
money-engine scan --top 10
money-engine scan --shadow --top 10

# Collector and reports
money-engine collect --once
money-engine collect
money-engine report daily
money-engine health

# Recoverable shadow portfolio
money-engine shadow create
money-engine shadow status

# Chronological, no-lookahead replay
money-engine replay

# Account-verified read-only fee discovery
python -m money_engine fees discover
money-engine fee-compare

# Synthetic historical-failure and stress exercises
money-engine failure-replay
money-engine stress
money-engine emergency-flatten
money-engine preflight

# Frozen Burn-In lifecycle
money-engine burnin start
money-engine burnin status
money-engine burnin report
money-engine burnin baseline  # preserve/stop a PUBLIC_DEFAULT baseline run
```

`failure-replay` and `stress` label every generated case `SYNTHETIC_STRESS`; they are not historical exchange observations. `emergency-flatten` estimates whether current visible depth permits `CAN_FLATTEN`, `PARTIAL_FLATTEN`, or `CANNOT_FLATTEN`. It never submits an order.

## Fee model and minimum permissions

Executable fee sources are restricted to:

1. read-only account API fee quote;
2. explicitly manually verified fee profile.

`PUBLIC_DEFAULT` remains observation-only. `UNKNOWN`, stale profiles, failed discovery, and missing fields are non-executable; unknown is never converted to zero. Maker/taker and Spot/Perp/Futures remain separate, with symbol-specific overrides taking precedence over account defaults.

Optional environment variables are documented in `.env.example`: `BINANCE_API_KEY`, `BINANCE_API_SECRET`, `BYBIT_API_KEY`, `BYBIT_API_SECRET`, `OKX_API_KEY`, `OKX_API_SECRET`, `OKX_API_PASSPHRASE`, `BITGET_API_KEY`, `BITGET_API_SECRET`, `BITGET_API_PASSPHRASE`, `GATE_API_KEY`, `GATE_API_SECRET`, and the public-only `HYPERLIQUID_ACCOUNT_ADDRESS`. Use keys with read/query access only. Do not grant trading, transfer, withdrawal, or wallet permissions. Snapshot records contain rates, source, timestamp, permission state, and warnings—but never keys, secrets, passphrases, or signatures.

Fee discovery audits SQLite, JSON/report output, log files, and the local Git diff for configured secret values before and after discovery. Isolated adapters cover Binance, Bybit, OKX, Bitget, Hyperliquid, and Gate. Permission checks fail closed when dangerous or unverifiable authority is detected. Hyperliquid `userFees` uses only a public address and is marked `PUBLIC_ADDRESS_NO_SECRET`; no wallet private key is accepted.

Binance Spot snapshots preserve standard, special, and tax commission separately. The API-returned BNB multiplier applies only to standard commission; referral rebates use `BINANCE_SPOT_REFERRAL_REBATE_RATE` with source `USER_VERIFIED_CONFIG`. Charged fee, BNB discount, referral rebate, and net economic fee remain separate reconciliation fields. Portfolio Margin accounts use the official PAPI UM fee family; futures BNB discounts or rebates remain `UNVERIFIED` unless independently evidenced.

Formal economic validation is currently restricted to Binance. Binance must have both Spot and Perp snapshots with `fee_source=ACCOUNT_API`; fallback or unverified permissions block preflight and start. Other venues may still be observed, but cannot open formal validation positions. The exact fee and Neverless benchmark snapshots and hashes are frozen alongside permission status, strategy/risk parameters, configuration, virtual capital, and local Git commit. Later source/config changes invalidate the run rather than silently changing assumptions.

Maker output is a hypothetical scenario only. Shadow realized PnL always charges taker fees.

## Funding, cost, and return semantics

Each opportunity reports 7/14/30/60/90-day expected, conservative, benchmark-excess, and survival-adjusted APR plus conservative breakeven holding period. Neverless is a versioned variable trailing-return snapshot, not a fixed hurdle. The engine does not call annualized funding a realizable yield.

```text
gross funding return = forecast funding APR * holding_hours / 8760
net return = gross return - one round-trip fee/spread/slippage/basis cost
net APR = net return * 8760 / holding_hours
excess APR = net APR - configured benchmark APR
```

External alternatives are maintained as a registry rather than a single permanent Neverless constant. Every snapshot records name, current yield, yield type, new-capital availability, retrieval time, source, and confidence. `BEST_AVAILABLE_EXTERNAL_YIELD` selects the highest currently available alternative; unavailable or closed products are excluded. Opportunity output classifies the resulting excess yield as `BELOW_ALTERNATIVE`, `STANDBY`, or `ACTIVATION_CANDIDATE`. The last label is research output only and can never activate real capital.

Costs include spot/perpetual entry and exit fees, visible bid/ask spread, depth-derived slippage, basis/entry premium, expected exit cost, stablecoin conversion where relevant, and borrow/rebalance costs when supported. The round trip is deducted once per modeled holding period.

Funding settlement is exchange-specific for Binance, Bybit, OKX, and Hyperliquid and records timestamp, interval, rate, notional reference, settlement asset, and cap/floor handling. Missing reliable borrow availability makes negative-funding or short-spot paths `THEORETICAL` and non-executable; long-spot and short-spot capital are never treated as symmetric.

## Survivability and execution classes

An attractive APR is insufficient. The engine also checks:

- canonical market identity, market/contract ID, chain, contract address, and multiplier evidence;
- spot/perpetual tradability and whether opening/closing is allowed;
- order-book structure, timestamp quality, sequence continuity, exit depth, and crossed/gapped books;
- mark/index quality, basis behavior, secondary-venue availability, stablecoin support/depeg;
- funding extremeness, flips, volatility, venue divergence, derivatives/spot volume and OI/spot imbalance;
- venue, asset, leverage, margin, cash-reserve, expected-loss, stress-loss, and drawdown budgets.

Candidates are classified as `NON_EXECUTABLE`, `SHADOW_ONLY_EXPERIMENTAL`, `EXECUTABLE_SELECTIVE`, or `EXECUTABLE_CORE`. Any hard rejection removes survival-adjusted APR and cannot be shown as a high-confidence opportunity. Asset tiers A/B/C are evidence-based; a familiar ticker alone cannot earn Tier A.

Formal shadow entry requires dynamic excess APR of at least three percentage points over the frozen benchmark, Tier A/B, sufficient persistence evidence, survivability and liquidity passes, and normal funding. A four-point lead with roughly 12% survival-adjusted APR is the target range. Portfolio allocation can still reject a candidate for concentration, loss budget, Tier C status, or insufficient reserve.

## Market coverage and resilience

Universe modes are `full`, `top_n`, `whitelist`, and `blacklist`. Every scan records total compatible markets, scanned/skipped counts, skip reasons, and per-exchange coverage. Requests have timeouts, bounded exponential retry, throttling, structured error logs, and circuit breakers. One adapter failure does not terminate the other exchanges.

Order books are normalized into price/quantity levels. For configured notionals, the engine calculates VWAP, fill ratio, depth consumed, slippage, and insufficient-liquidity state. Exchange and local receive timestamps plus latency are preserved when available.

## Shadow, replay, and failure handling

The persisted shadow state machine is:

```text
DETECTED -> VALIDATED -> ENTERING -> OPEN -> EXIT_PENDING -> EXITING -> CLOSED
                |             |                                      |
             REJECTED       FAILED                                 FAILED
```

Entry/exit fills use only contemporaneous visible books. The ledger records partial fills, failed second legs, immediate unwind/legging loss, outage grace, funding settlement, fee, slippage, basis PnL, inventory drift, rebalance cost, and prediction error. Restart recovery reloads all nonterminal positions.

Shadow and any future approved execution path must share the same Opportunity, Risk, Survivability, Portfolio Allocator, and Decision engines. Execution is the final adapter only: `ShadowExecution` invokes simulated fills, while `LiveExecution` always raises `LiveTradingDisabledError`. A disabled Canary capital firewall reserves independent limits for approved capital, position notional, daily/total loss, leverage, margin utilization, and open positions. Exchange account balance is deliberately not an allocator input. Shadow-to-Live reconciliation schemas can compare predicted versus actual fill, fee, slippage, funding, and PnL, but no Canary execution exists in this build.

## Standby lifecycle roadmap

- Phase 1: 30–60 days of Shadow validation.
- Phase 2: manually approved small-capital Canary, approximately 100 USDT subject to the minimum executable two-leg position. Not enabled today.
- Phase 3: manually approved 300–500 USDT Pilot.
- Phase 4: 1,000 USDT or more in `STANDBY_READY`, while scanner, collector, Shadow, persistence, benchmark, and health monitoring continue.
- Phase 5: human approval to `ACTIVE` only when the best available external yield has materially declined or become unavailable and Money Engine retains a clear risk-adjusted advantage.

`STANDBY_READY` does not imply capital deployment. When an external product still offers the better risk/return trade-off, the correct decision is `STANDBY`.

Replay processes scans strictly by timestamp and gives each decision only prior history. The synthetic failure suite covers stale books, sequence gaps, extreme funding, stablecoin depeg, withdrawal lock, mark/index faults, second-leg failure, partial exits, venue outage, mapping uncertainty, risk-budget breach, and liquidity evaporation. The stress suite covers nonlinear funding and basis/liquidity/venue/portfolio shocks.

## Storage and auditability

SQLite uses WAL, foreign keys, migrations, UTC ISO timestamps, replay indexes, unique observation/book/opportunity identities, idempotent funding settlements, fee and benchmark snapshots, frozen Burn-In metadata, Shadow NAV paths, and Hold/Rotate decisions. JSON scan files retain normalized observations, full captured depth, coverage, forecasts, cost breakdowns, risk provenance, hard-reject reasons, and confidence evidence.

```text
money_engine/
  account_fees/         optional read-only fee discovery and snapshots
  asset_tier/           evidence-based A/B/C classification
  basis_engine/         historical basis behavior
  borrow_engine/        explicit borrow availability/cost guard
  burnin/               frozen-run lifecycle
  capital_engine/       margin and divergence stress
  cli/                  scanner, replay, drills, reports, Burn-In
  config/               typed settings
  cost_engine/          holding-period return math
  economic_validation/ benchmark, horizon, breakeven, hold/rotate economics
  decision_engine/     shared pre-execution decisions
  deployment/          audited lifecycle and disabled Canary firewall
  emergency/            simulated flatten feasibility
  exchanges/            isolated public adapters
  extreme_risk/         nonlinear funding and venue divergence
  external_yield/       alternative-yield registry and activation status
  failure_replay/       labelled synthetic failure cases
  fee_engine/           maker/taker fee provenance
  funding_engine/       forecast and exchange settlement rules
  liquidity/            order-book VWAP and partial fills
  mapping/              symbol and contract identity evidence
  market_data/          resilient public HTTP
  models/               normalized domain records
  opportunity_engine/   same- and cross-exchange detection
  order_book_integrity/ structure and sequence validation
  portfolio/            allocation, budgets, and inventory drift
  reliability/          circuit breakers
  reconciliation/       predicted-versus-actual Canary comparison schema
  replay/               chronological no-lookahead replay
  reporting/            daily and Burn-In reports
  risk_engine/          traceable filters and confidence
  shadow_engine/        simulated execution and recovery
  stablecoin/           settlement-asset and depeg controls
  storage/              migrations and audit history
  stress/               labelled synthetic stress suite
  survivability/        entry/exit survival assessment
tests/
config/default.yaml
```

## Remaining limitations

RC1 is research software, not a profit guarantee. Public-default fees are not account-specific until read-only discovery succeeds. Borrow APIs are not yet integrated, so affected paths remain theoretical. Public endpoints cannot always verify account withdrawal/deposit availability. Funding settlement is modeled from captured exchange data rather than reconciled against a real account ledger. Visible depth is not guaranteed fillable, REST snapshots can miss intra-snapshot sequence events, and exchange solvency, taxes, chain congestion, liquidation mechanics, stablecoin contagion, and market impact beyond displayed depth remain external risks.
