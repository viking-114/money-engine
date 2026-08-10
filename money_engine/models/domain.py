from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class MarketObservation:
    exchange: str
    symbol: str
    base_asset: str
    quote_asset: str
    market_type: Literal["spot", "perp"]
    price: float | None
    bid: float | None
    ask: float | None
    mark_price: float | None = None
    index_price: float | None = None
    funding_rate: float | None = None  # decimal per funding interval
    funding_interval_hours: float | None = None
    next_funding_time: datetime | None = None
    open_interest: float | None = None  # USD notional where derivable
    volume_24h: float | None = None  # quote currency notional
    timestamp: datetime = field(default_factory=utc_now)
    mapping_confident: bool = True
    source_fields: dict[str, str] = field(default_factory=dict)
    settlement_asset: str | None = None
    collateral_asset: str | None = None
    market_id: str | None = None
    chain: str | None = None
    contract_address: str | None = None
    contract_multiplier: float = 1.0
    trading_enabled: bool = True
    open_enabled: bool = True
    close_enabled: bool = True
    deposit_enabled: bool | None = None
    withdrawal_enabled: bool | None = None
    market_age_days: float | None = None
    exchange_timestamp: datetime | None = None
    local_receive_timestamp: datetime | None = None
    latency_ms: float | None = None

    def key(self) -> tuple[str, str, str]:
        return self.exchange, self.base_asset, self.quote_asset

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("timestamp", "next_funding_time", "exchange_timestamp", "local_receive_timestamp"):
            if data[key] is not None:
                data[key] = data[key].isoformat()
        return data


@dataclass(frozen=True)
class OrderBookLevel:
    price: float
    quantity: float


@dataclass(frozen=True)
class OrderBookSnapshot:
    exchange: str
    symbol: str
    base_asset: str
    quote_asset: str
    market_type: Literal["spot", "perp"]
    bids: tuple[OrderBookLevel, ...]
    asks: tuple[OrderBookLevel, ...]
    timestamp: datetime = field(default_factory=utc_now)
    exchange_timestamp: datetime | None = None
    local_receive_timestamp: datetime | None = None
    latency_ms: float | None = None
    sequence_id: int | None = None
    integrity_state: str = "BOOK_VALID"
    integrity_reason: str | None = None

    def key(self) -> tuple[str, str, str, str]:
        return self.exchange, self.base_asset, self.quote_asset, self.market_type

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("timestamp","exchange_timestamp","local_receive_timestamp"):
            if data[key] is not None:data[key]=data[key].isoformat()
        return data


@dataclass(frozen=True)
class Coverage:
    exchange: str
    total_markets_available: int
    markets_scanned: int
    markets_skipped: int
    skip_reasons: dict[str, int]
    universe_mode: str


@dataclass(frozen=True)
class Opportunity:
    symbol: str
    quote_asset: str
    spot_exchange: str
    perp_exchange: str
    strategy: str
    gross_apr: float
    estimated_net_apr: float
    funding_rate: float
    funding_interval_hours: float
    basis_pct: float
    estimated_round_trip_cost_pct: float
    volume: float | None
    open_interest: float | None
    risk_flags: tuple[str, ...]
    filtered: bool
    filter_reasons: tuple[str, ...]
    data_age_seconds: float
    confidence_score: int
    cost_is_estimate: bool
    cost_breakdown: dict[str, float]
    observed_at: datetime
    current_funding_apr: float | None = None
    historical_funding_apr: float | None = None
    expected_funding_apr: float | None = None
    conservative_funding_apr: float | None = None
    funding_samples: int = 0
    funding_persistence: float | None = None
    positive_funding_persistence: float | None = None
    negative_funding_persistence: float | None = None
    funding_flip_frequency: float | None = None
    funding_volatility: float | None = None
    basis_volatility: float | None = None
    basis_percentile: float | None = None
    fee_source: str = "estimated"
    holding_periods: dict[str, dict[str, float]] = field(default_factory=dict)
    slippage_by_notional: dict[str, dict[str, Any]] = field(default_factory=dict)
    capital: dict[str, float] = field(default_factory=dict)
    cross_exchange: bool = False
    expected_net_apr: float | None = None
    conservative_net_apr: float | None = None
    maker_scenario_apr: float | None = None
    benchmark_apr: float = 0.0
    excess_apr: float | None = None
    survival_adjusted_apr: float | None = None
    survivability_score: int = 0
    hard_reject_reasons: tuple[str, ...] = ()
    execution_class: str = "NON_EXECUTABLE"
    asset_tier: str = "TIER_C_EXPERIMENTAL"
    funding_extremeness_score: float = 0.0
    median_funding_across_venues: float | None = None
    venue_funding_deviation: float | None = None
    derivatives_to_spot_volume_ratio: float | None = None
    oi_to_spot_volume_ratio: float | None = None
    settlement_asset: str | None = None
    collateral_asset: str | None = None
    stablecoin_basis_pct: float | None = None
    conversion_cost_pct: float = 0.0
    stablecoin_risk_flags: tuple[str, ...] = ()
    borrow: dict[str, Any] = field(default_factory=dict)
    allocation: dict[str, Any] = field(default_factory=dict)
    breakeven_holding_period_days: float | None = None
    best_horizon_days: int | None = None
    probability_funding_remains_favorable: float | None = None
    expected_profitable_holding_duration_days: float | None = None
    economic_status: str = "FAIL"
    economic_qualified: bool = False
    external_yield_name: str | None = None
    best_available_external_yield: float | None = None
    excess_yield: float | None = None
    activation_status: str = "BELOW_ALTERNATIVE"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["observed_at"] = self.observed_at.isoformat()
        return data


@dataclass(frozen=True)
class ScanResult:
    scan_id: str
    started_at: datetime
    completed_at: datetime
    observations: tuple[MarketObservation, ...]
    opportunities: tuple[Opportunity, ...]
    exchange_errors: dict[str, str]
    order_books: tuple[OrderBookSnapshot, ...] = ()
    coverage: tuple[Coverage, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": "0.2.0rc1",
            "scan_id": self.scan_id,
            "started_at": self.started_at.isoformat(),
            "completed_at": self.completed_at.isoformat(),
            "summary": {
                "markets_scanned": len(self.observations),
                "valid_opportunities": len(self.opportunities),
                "passed_risk_filters": sum(not x.filtered for x in self.opportunities),
                "exchange_errors": self.exchange_errors,
                "coverage": [asdict(x) for x in self.coverage],
            },
            "observations": [x.to_dict() for x in self.observations],
            "opportunities": [x.to_dict() for x in self.opportunities],
            "order_books": [x.to_dict() for x in self.order_books],
        }
