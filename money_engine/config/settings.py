from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class ScannerSettings:
    exchanges: tuple[str, ...]
    quote_assets: tuple[str, ...]
    universe_mode: str
    top_n: int
    whitelist: tuple[str, ...]
    blacklist: tuple[str, ...]
    concurrency: int
    request_timeout_seconds: float
    retries: int
    retry_base_seconds: float
    rate_limit_per_second: float
    stale_after_seconds: int
    min_24h_quote_volume: float
    min_open_interest_usd: float
    max_spread_pct: float
    max_abs_funding_rate_pct: float
    min_minutes_before_funding: int
    min_confidence_score: int
    order_book_levels: int
    target_notionals: tuple[float, ...]
    funding_history_min_samples: int
    circuit_breaker_failures: int
    circuit_breaker_cooldown_seconds: int


@dataclass(frozen=True)
class FeeSettings:
    spot_maker_fee_pct: float
    spot_taker_fee_pct: float
    perp_maker_fee_pct: float
    perp_taker_fee_pct: float
    fee_source: str = "exchange_default"


@dataclass(frozen=True)
class CostSettings:
    holding_period_hours: tuple[float, ...]
    expected_exit_basis_cost_pct: float
    default_slippage_per_leg_pct: float
    exchanges: dict[str, FeeSettings]


@dataclass(frozen=True)
class StorageSettings:
    sqlite_path: Path
    json_output_dir: Path


@dataclass(frozen=True)
class DisplaySettings:
    timezone: str
    top_n: int


@dataclass(frozen=True)
class ShadowSettings:
    virtual_capital: float
    trade_notional: float
    perp_leverage: float
    entry_min_net_apr: float
    exit_min_net_apr: float
    max_holding_hours: float
    max_basis_deterioration_pct: float
    max_data_age_seconds: int
    max_open_positions: int
    liquidation_buffer_pct: float
    exchange_outage_exit_seconds: int


@dataclass(frozen=True)
class CollectorSettings:
    interval_seconds: int
    retention_days: int


@dataclass(frozen=True)
class FundingForecastSettings:
    ema_alpha: float
    conservative_volatility_multiplier: float
    min_samples: int


@dataclass(frozen=True)
class FeeDiscoverySettings:
    enabled: bool
    fail_on_dangerous_permissions: bool
    max_snapshot_age_hours: float


@dataclass(frozen=True)
class AllocatorSettings:
    max_position_notional: float
    max_position_pct: float
    max_asset_exposure_pct: float
    max_exchange_exposure_pct: float
    max_strategy_exposure_pct: float
    max_total_leverage: float
    max_margin_utilization_pct: float
    min_cash_reserve_pct: float
    min_liquidation_buffer_pct: float


@dataclass(frozen=True)
class RiskBudgetSettings:
    max_expected_loss_per_position: float
    max_stress_loss_per_position: float
    max_daily_shadow_loss: float
    max_drawdown: float
    max_venue_failure_exposure_pct: float


@dataclass(frozen=True)
class SurvivabilitySettings:
    minimum_score: int
    minimum_exit_fill_ratio: float
    secondary_venue_required_for_experimental: bool
    derivatives_spot_ratio_warning: float
    oi_spot_volume_warning: float
    max_index_mark_divergence_pct: float


@dataclass(frozen=True)
class AssetTierSettings:
    core_assets: tuple[str, ...]
    selective_assets: tuple[str, ...]
    minimum_selective_venues: int
    minimum_selective_volume: float
    minimum_selective_open_interest: float
    maximum_selective_spread_pct: float


@dataclass(frozen=True)
class BenchmarkSettings:
    name: str
    aer_pct: float
    retrieved_at: str
    source: str
    source_status: str


@dataclass(frozen=True)
class ExternalYieldBenchmarkSettings:
    name: str
    current_yield: float
    yield_type: str
    available_for_new_capital: bool
    retrieved_at: str
    source: str
    confidence: float
    source_status: str


@dataclass(frozen=True)
class CanaryFirewallSettings:
    enabled: bool
    canary_capital_limit: float | None
    max_position_notional: float | None
    max_daily_loss: float | None
    max_total_loss: float | None
    max_leverage: float
    max_margin_utilization: float
    max_open_positions: int


@dataclass(frozen=True)
class EconomicValidationSettings:
    name: str
    formal_exchanges: tuple[str, ...]
    horizon_days: tuple[int, ...]
    minimum_excess_apr_pct: float
    target_excess_apr_pct: float
    target_survival_apr_pct: float
    minimum_favorable_probability: float
    rotate_risk_premium_pct: float
    phase_1_days: int
    phase_2_days: int
    phase_3_days: int


@dataclass(frozen=True)
class Settings:
    scanner: ScannerSettings
    costs: CostSettings
    storage: StorageSettings
    display: DisplaySettings
    shadow: ShadowSettings
    collector: CollectorSettings
    funding_forecast: FundingForecastSettings
    fee_discovery: FeeDiscoverySettings
    allocator: AllocatorSettings
    risk_budget: RiskBudgetSettings
    survivability: SurvivabilitySettings
    asset_tiers: AssetTierSettings
    benchmark: BenchmarkSettings
    external_yield_benchmarks: tuple[ExternalYieldBenchmarkSettings, ...]
    canary_firewall: CanaryFirewallSettings
    economic_validation: EconomicValidationSettings
    supported_stablecoins: tuple[str, ...]
    stablecoin_conversion_cost_pct: float
    stablecoin_max_depeg_pct: float
    config_path: Path


def load_settings(path: str | Path = "config/default.yaml") -> Settings:
    config_path = Path(path).resolve()
    with config_path.open("r", encoding="utf-8") as handle:
        raw: dict[str, Any] = yaml.safe_load(handle)
    scanner = raw["scanner"]
    costs = raw["costs"]
    storage = raw["storage"]
    display = raw["display"]
    shadow = raw["shadow"]
    collector = raw["collector"]
    forecast = raw["funding_forecast"]
    fee_discovery = raw["fee_discovery"]
    allocator = raw["allocator"]
    risk_budget = raw["risk_budget"]
    survivability = raw["survivability"]
    asset_tiers = raw["asset_tiers"]
    external_yields=tuple(ExternalYieldBenchmarkSettings(name=str(x["name"]),current_yield=float(x["current_yield"]),yield_type=str(x["yield_type"]),available_for_new_capital=bool(x["available_for_new_capital"]),retrieved_at=str(x["retrieved_at"]),source=str(x["source"]),confidence=float(x["confidence"]),source_status=str(x.get("source_status",x["source"]))) for x in raw["external_yield_benchmarks"])
    available=[x for x in external_yields if x.available_for_new_capital]
    if not available:raise ValueError("at least one external yield benchmark must be available for new capital")
    best=max(available,key=lambda x:(x.current_yield,x.confidence,x.retrieved_at))
    return Settings(
        scanner=ScannerSettings(
            exchanges=tuple(scanner["exchanges"]),
            quote_assets=tuple(scanner["quote_assets"]),
            universe_mode=str(scanner["universe_mode"]),
            top_n=int(scanner["top_n"]),
            whitelist=tuple(scanner.get("whitelist", [])),
            blacklist=tuple(scanner.get("blacklist", [])),
            concurrency=int(scanner["concurrency"]),
            request_timeout_seconds=float(scanner["request_timeout_seconds"]),
            retries=int(scanner["retries"]),
            retry_base_seconds=float(scanner["retry_base_seconds"]),
            rate_limit_per_second=float(scanner["rate_limit_per_second"]),
            stale_after_seconds=int(scanner["stale_after_seconds"]),
            min_24h_quote_volume=float(scanner["min_24h_quote_volume"]),
            min_open_interest_usd=float(scanner["min_open_interest_usd"]),
            max_spread_pct=float(scanner["max_spread_pct"]),
            max_abs_funding_rate_pct=float(scanner["max_abs_funding_rate_pct"]),
            min_minutes_before_funding=int(scanner["min_minutes_before_funding"]),
            min_confidence_score=int(scanner["min_confidence_score"]),
            order_book_levels=int(scanner["order_book_levels"]),
            target_notionals=tuple(float(x) for x in scanner["target_notionals"]),
            funding_history_min_samples=int(scanner["funding_history_min_samples"]),
            circuit_breaker_failures=int(scanner["circuit_breaker_failures"]),
            circuit_breaker_cooldown_seconds=int(scanner["circuit_breaker_cooldown_seconds"]),
        ),
        costs=CostSettings(
            holding_period_hours=tuple(float(x) for x in costs["holding_period_hours"]),
            expected_exit_basis_cost_pct=float(costs["expected_exit_basis_cost_pct"]),
            default_slippage_per_leg_pct=float(costs["default_slippage_per_leg_pct"]),
            exchanges={name: FeeSettings(**values) for name, values in costs["exchanges"].items()},
        ),
        storage=StorageSettings(
            sqlite_path=Path(storage["sqlite_path"]),
            json_output_dir=Path(storage["json_output_dir"]),
        ),
        display=DisplaySettings(timezone=str(display["timezone"]), top_n=int(display["top_n"])),
        shadow=ShadowSettings(**shadow),
        collector=CollectorSettings(**collector),
        funding_forecast=FundingForecastSettings(**forecast),
        fee_discovery=FeeDiscoverySettings(**fee_discovery),
        allocator=AllocatorSettings(**allocator),
        risk_budget=RiskBudgetSettings(**risk_budget),
        survivability=SurvivabilitySettings(**survivability),
        asset_tiers=AssetTierSettings(core_assets=tuple(asset_tiers["core_assets"]),selective_assets=tuple(asset_tiers.get("selective_assets",[])),minimum_selective_venues=int(asset_tiers["minimum_selective_venues"]),minimum_selective_volume=float(asset_tiers["minimum_selective_volume"]),minimum_selective_open_interest=float(asset_tiers["minimum_selective_open_interest"]),maximum_selective_spread_pct=float(asset_tiers["maximum_selective_spread_pct"])),
        benchmark=BenchmarkSettings(name=best.name,aer_pct=best.current_yield,retrieved_at=best.retrieved_at,source=best.source,source_status=best.source_status),
        external_yield_benchmarks=external_yields,
        canary_firewall=CanaryFirewallSettings(**raw["canary_firewall"]),
        economic_validation=EconomicValidationSettings(name=str(raw["economic_validation"]["name"]),formal_exchanges=tuple(raw["economic_validation"]["formal_exchanges"]),horizon_days=tuple(int(x) for x in raw["economic_validation"]["horizon_days"]),minimum_excess_apr_pct=float(raw["economic_validation"]["minimum_excess_apr_pct"]),target_excess_apr_pct=float(raw["economic_validation"]["target_excess_apr_pct"]),target_survival_apr_pct=float(raw["economic_validation"]["target_survival_apr_pct"]),minimum_favorable_probability=float(raw["economic_validation"]["minimum_favorable_probability"]),rotate_risk_premium_pct=float(raw["economic_validation"]["rotate_risk_premium_pct"]),phase_1_days=int(raw["economic_validation"]["phase_1_days"]),phase_2_days=int(raw["economic_validation"]["phase_2_days"]),phase_3_days=int(raw["economic_validation"]["phase_3_days"])),
        supported_stablecoins=tuple(raw["stablecoins"]["supported_assets"]),
        stablecoin_conversion_cost_pct=float(raw["stablecoins"]["conversion_cost_pct"]),
        stablecoin_max_depeg_pct=float(raw["stablecoins"]["max_depeg_pct"]),
        config_path=config_path,
    )
