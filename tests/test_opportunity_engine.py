from datetime import UTC, datetime, timedelta
from money_engine.config import Settings, load_settings
from money_engine.models import MarketObservation, OrderBookLevel, OrderBookSnapshot
from money_engine.opportunity_engine import build_opportunities


def config() -> Settings:
    return load_settings("config/default.yaml")


def pair(rate: float):
    now = datetime.now(UTC)
    common = dict(exchange="binance", symbol="ETHUSDT", base_asset="ETH", quote_asset="USDT", bid=99.99, ask=100.01, volume_24h=10_000_000, timestamp=now)
    spot = MarketObservation(market_type="spot", price=100, **common)
    perp = MarketObservation(market_type="perp", price=100.1, funding_rate=rate, funding_interval_hours=8, next_funding_time=now + timedelta(hours=1), open_interest=1_000_000, **common)
    return now, spot, perp


def books(now):
    level_bid=(OrderBookLevel(99.99,1000),); level_ask=(OrderBookLevel(100.01,1000),)
    return [OrderBookSnapshot("binance","ETHUSDT","ETH","USDT","spot",level_bid,level_ask,now),OrderBookSnapshot("binance","ETHUSDT","ETH","USDT","perp",level_bid,level_ask,now)]


def test_positive_funding_builds_opportunity() -> None:
    now, spot, perp = pair(0.0001)
    result = build_opportunities([spot, perp], now, config(),order_books=books(now))[0]
    assert result.gross_apr > 0
    assert result.estimated_net_apr < result.gross_apr
    assert not result.filtered


def test_negative_funding_is_rejected_for_strategy_direction() -> None:
    now, spot, perp = pair(-0.0001)
    result = build_opportunities([spot, perp], now, config())[0]
    assert result.gross_apr < 0
    assert result.filtered
    assert any("non-positive" in reason for reason in result.filter_reasons)


def test_missing_funding_does_not_create_false_opportunity() -> None:
    now, spot, perp = pair(0.0001)
    perp = MarketObservation(**{**perp.__dict__, "funding_rate": None})
    assert build_opportunities([spot, perp], now, config()) == []
