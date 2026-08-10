from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import replace

from money_engine.config import Settings
from money_engine.exchanges import BinanceAdapter, BybitAdapter, ExchangeAdapter, HyperliquidAdapter, OkxAdapter
from money_engine.market_data import PublicHttpClient
from money_engine.models import ScanResult, utc_now
from money_engine.opportunity_engine import build_opportunities
from money_engine.reliability import CircuitBreaker
from money_engine.storage import Repository
from money_engine.order_book_integrity import OrderBookSequenceTracker
from money_engine.account_fees import apply_fee_snapshots

_BREAKERS: dict[str, CircuitBreaker] = {}
_BOOK_TRACKER=OrderBookSequenceTracker()


async def run_scan(settings: Settings) -> ScanResult:
    started = utc_now(); log = logging.getLogger("money_engine.scanner")
    repository=Repository(settings.storage.sqlite_path)
    frozen=repository.active_burnin_fee_snapshots();settings=apply_fee_snapshots(settings,frozen if frozen is not None else repository.latest_fee_snapshots())
    clients: dict[str, PublicHttpClient] = {}; pre_errors: dict[str,str] = {}
    adapters: list[ExchangeAdapter] = []
    adapter_types = {"binance": BinanceAdapter, "bybit": BybitAdapter, "okx": OkxAdapter, "hyperliquid": HyperliquidAdapter}
    for name in settings.scanner.exchanges:
        if name not in adapter_types:
            log.error("unknown_exchange", extra={"exchange": name}); continue
        breaker=_BREAKERS.setdefault(name,CircuitBreaker(settings.scanner.circuit_breaker_failures,settings.scanner.circuit_breaker_cooldown_seconds))
        if not breaker.allow_request(): pre_errors[name]="circuit breaker open; exchange degraded"; continue
        client = PublicHttpClient(settings.scanner.request_timeout_seconds, settings.scanner.retries, settings.scanner.retry_base_seconds, settings.scanner.rate_limit_per_second)
        clients[name] = client
        adapter = adapter_types[name](client, settings.scanner.quote_assets, settings.scanner.top_n)
        adapter.configure_universe(settings.scanner.universe_mode, settings.scanner.whitelist, settings.scanner.blacklist, settings.scanner.order_book_levels)
        adapters.append(adapter)
    results = await asyncio.gather(*(a.fetch_observations() for a in adapters), return_exceptions=True)
    observations = []; order_books = []; coverage = []; errors: dict[str, str] = dict(pre_errors)
    for adapter, result in zip(adapters, results):
        if isinstance(result, Exception):
            errors[adapter.name] = str(result); _BREAKERS[adapter.name].failure(); log.error("exchange_scan_failed", extra={"exchange": adapter.name, "error": str(result)})
        else:
            _BREAKERS[adapter.name].success(); observations.extend(result)
            for book in adapter.order_books:
                integrity=_BOOK_TRACKER.observe(book);order_books.append(book if integrity.valid else replace(book,integrity_state=integrity.state,integrity_reason=integrity.reason))
            coverage.append(adapter.coverage); log.info("exchange_scan_complete", extra={"exchange": adapter.name, "market_count": len(result)})
    await asyncio.gather(*(client.close() for client in clients.values()))
    completed = utc_now()
    for exchange,error in errors.items(): repository.add_incident(exchange,"ERROR","EXCHANGE_DEGRADED",error,completed)
    history=repository.load_history()
    opportunities = build_opportunities(observations, completed, settings, order_books=order_books, history=history, degraded_exchanges=set(errors))
    return ScanResult(uuid.uuid4().hex[:16], started, completed, tuple(observations), tuple(opportunities), errors, tuple(order_books), tuple(coverage))
