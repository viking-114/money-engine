from dataclasses import replace
from datetime import UTC, datetime, timedelta

from money_engine.config.settings import ScannerSettings
from money_engine.models import MarketObservation
from money_engine.risk_engine import assess_risk


def settings() -> ScannerSettings:
    return ScannerSettings(exchanges=("binance",),quote_assets=("USDT",),universe_mode="top_n",top_n=10,whitelist=(),blacklist=(),concurrency=4,
        request_timeout_seconds=5,retries=2,retry_base_seconds=.1,rate_limit_per_second=10,stale_after_seconds=90,min_24h_quote_volume=1_000_000,
        min_open_interest_usd=100_000,max_spread_pct=.2,max_abs_funding_rate_pct=.5,min_minutes_before_funding=10,min_confidence_score=55,
        order_book_levels=50,target_notionals=(500,),funding_history_min_samples=12,circuit_breaker_failures=3,circuit_breaker_cooldown_seconds=60)


def observations(now: datetime):
    spot = MarketObservation("binance", "BTCUSDT", "BTC", "USDT", "spot", 100, 99.99, 100.01, volume_24h=2_000_000, timestamp=now)
    perp = MarketObservation("binance", "BTCUSDT", "BTC", "USDT", "perp", 100, 99.99, 100.01, funding_rate=0.0001, funding_interval_hours=8, next_funding_time=now + timedelta(hours=2), open_interest=1_000_000, volume_24h=3_000_000, timestamp=now)
    return spot, perp


def test_clean_data_passes() -> None:
    now = datetime.now(UTC); spot, perp = observations(now)
    result = assess_risk(spot, perp, now, settings())
    assert not result.filtered
    assert result.confidence_score == 100


def test_stale_data_filtered() -> None:
    now = datetime.now(UTC); spot, perp = observations(now - timedelta(minutes=5))
    result = assess_risk(spot, perp, now, settings())
    assert "STALE_DATA" in result.flags
    assert result.filtered


def test_missing_data_lowers_confidence() -> None:
    now = datetime.now(UTC); spot, perp = observations(now)
    perp = replace(perp, bid=None, ask=None, open_interest=None, next_funding_time=None)
    result = assess_risk(spot, perp, now, settings())
    assert result.confidence_score < 100
    assert "PERP_SPREAD_ESTIMATED" in result.flags
    assert "OPEN_INTEREST_MISSING" in result.flags


def test_wide_spread_and_low_volume_filtered() -> None:
    now = datetime.now(UTC); spot, perp = observations(now)
    spot = replace(spot, bid=99, ask=101, volume_24h=10)
    result = assess_risk(spot, perp, now, settings())
    assert "SPOT_SPREAD_TOO_WIDE" in result.flags
    assert "VOLUME_TOO_LOW" in result.flags
    assert result.filtered


def test_uncertain_mapping_never_high_confidence() -> None:
    now = datetime.now(UTC); spot, perp = observations(now)
    perp = replace(perp, mapping_confident=False)
    result = assess_risk(spot, perp, now, settings())
    assert result.filtered
    assert result.confidence_score < 80


def test_extreme_funding_is_filtered() -> None:
    now = datetime.now(UTC); spot, perp = observations(now)
    perp = replace(perp, funding_rate=0.006)
    result = assess_risk(spot, perp, now, settings())
    assert "EXTREME_FUNDING" in result.flags
    assert result.filtered
