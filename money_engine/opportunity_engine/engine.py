from __future__ import annotations

from datetime import datetime
from typing import Any

from money_engine.basis_engine import analyze_basis
from money_engine.asset_tier import classify_asset
from money_engine.borrow_engine import assess_borrow
from money_engine.capital_engine import calculate_capital
from money_engine.config import Settings
from money_engine.cost_engine.calculator import basis_pct, calculate_costs, funding_apr, holding_period_return
from money_engine.funding_engine import forecast_funding
from money_engine.extreme_risk import assess_extreme_funding
from money_engine.economic_validation import evaluate_economics
from money_engine.external_yield import activation_status
from money_engine.liquidity import estimate_execution
from money_engine.models import MarketObservation, Opportunity, OrderBookSnapshot
from money_engine.risk_engine import assess_risk
from money_engine.stablecoin import assess_stablecoins
from money_engine.survivability import assess_survivability

HistoryMap = dict[tuple[str, str, str], dict[str, list[float]]]


def build_opportunities(observations: list[MarketObservation], now: datetime, settings: Settings, *, order_books: list[OrderBookSnapshot] | None = None, history: HistoryMap | None = None, degraded_exchanges: set[str] | None = None) -> list[Opportunity]:
    spots = [x for x in observations if x.market_type == "spot"]
    perps = [x for x in observations if x.market_type == "perp"]
    books = {x.key(): x for x in (order_books or [])}; history = history or {}; degraded_exchanges = degraded_exchanges or set()
    venue_rates:dict[tuple[str,str],list[float]]={};venue_counts:dict[str,set[str]]={}
    for item in perps:
        if item.funding_rate is not None:venue_rates.setdefault((item.base_asset,item.quote_asset),[]).append(item.funding_rate)
        venue_counts.setdefault(item.base_asset,set()).add(item.exchange)
    opportunities: list[Opportunity] = []
    for perp in perps:
        matching_spots = [spot for spot in spots if spot.base_asset == perp.base_asset and spot.quote_asset == perp.quote_asset]
        for spot in matching_spots:
            if spot.price is None or perp.price is None or perp.funding_rate is None or not perp.funding_interval_hours: continue
            basis = basis_pct(spot.price, perp.price)
            hkey = (perp.exchange, perp.base_asset, perp.quote_asset); hist = history.get(hkey, {})
            forecast = forecast_funding(hist.get("funding", []), perp.funding_rate, perp.funding_interval_hours,
                alpha=settings.funding_forecast.ema_alpha, volatility_multiplier=settings.funding_forecast.conservative_volatility_multiplier,
                min_samples=settings.funding_forecast.min_samples)
            bstats = analyze_basis(hist.get("basis", []), basis)
            slippage_details: dict[str, dict[str, Any]] = {}; base_slippage = None; insufficient = False
            sbook = books.get((spot.exchange, spot.base_asset, spot.quote_asset, "spot")); pbook = books.get((perp.exchange, perp.base_asset, perp.quote_asset, "perp"))
            for target in settings.scanner.target_notionals:
                estimates = [estimate_execution(sbook, "buy", target), estimate_execution(sbook, "sell", target)] if sbook else []
                estimates += [estimate_execution(pbook, "sell", target), estimate_execution(pbook, "buy", target)] if pbook else []
                complete = len(estimates) == 4 and not any(x.insufficient_liquidity for x in estimates)
                slip = max(0.0,sum(x.slippage_pct or 0 for x in estimates)) if complete else None
                slippage_details[str(int(target))] = {"complete": complete, "round_trip_slippage_pct": slip,
                    "min_fill_ratio": min((x.fill_ratio for x in estimates), default=0.0)}
                if target == settings.scanner.target_notionals[0]: base_slippage = slip; insufficient = not complete
            costs = calculate_costs(spot, perp, basis, settings.costs, slippage_pct=base_slippage)
            taker_fees=sum(v for k,v in costs.breakdown.items() if "fee" in k)
            sf=settings.costs.exchanges[spot.exchange];pf=settings.costs.exchanges[perp.exchange]
            maker_total=costs.total_pct-taker_fees+sf.spot_maker_fee_pct*2+pf.perp_maker_fee_pct*2
            extreme=assess_extreme_funding(perp.funding_rate,hist.get("funding",[]),venue_rates.get((perp.base_asset,perp.quote_asset),[]),forecast.volatility,forecast.flip_frequency,spot.volume_24h,perp.volume_24h,perp.open_interest,basis)
            risk = assess_risk(spot, perp, now, settings.scanner, insufficient_depth=insufficient,
                funding_history_sufficient=forecast.sufficient_history, funding_flip_frequency=forecast.flip_frequency,
                basis_volatility=bstats.volatility_pct, exchange_degraded=spot.exchange in degraded_exchanges or perp.exchange in degraded_exchanges)
            survival=assess_survivability(spot,perp,sbook,pbook,settings,settings.shadow.trade_notional,len(venue_counts.get(perp.base_asset,set()))>1,spot.exchange in degraded_exchanges or perp.exchange in degraded_exchanges)
            stable=assess_stablecoins(spot.quote_asset,perp.settlement_asset or perp.quote_asset,settings.supported_stablecoins,settings.stablecoin_conversion_cost_pct,settings.stablecoin_max_depeg_pct)
            spot_spread=(spot.ask-spot.bid)/((spot.ask+spot.bid)/2)*100 if spot.bid and spot.ask else None
            tier=classify_asset(perp.base_asset,len(venue_counts.get(perp.base_asset,set())),min(x for x in (spot.volume_24h,perp.volume_24h) if x is not None) if spot.volume_24h is not None or perp.volume_24h is not None else None,perp.open_interest,spot_spread,forecast.sufficient_history and forecast.flip_frequency<=.3,spot.market_age_days,settings.asset_tiers)
            deriv_ratio=perp.volume_24h/spot.volume_24h if perp.volume_24h and spot.volume_24h else None;oi_ratio=perp.open_interest/spot.volume_24h if perp.open_interest and spot.volume_24h else None
            capital = calculate_capital(settings.shadow.trade_notional, settings.shadow.perp_leverage, settings.shadow.virtual_capital, settings.shadow.liquidation_buffer_pct)
            flags = list(risk.flags)+list(extreme.flags)+list(survival.warnings)+list(stable.risk_flags); confidence = risk.confidence_score
            hard_rejects=list(survival.hard_rejects)
            hard_flag_map={"STALE_DATA":"STALE_CRITICAL_DATA","UNCERTAIN_MAPPING":"MAPPING_UNCERTAIN","EXTREME_FUNDING":"EXTREME_FUNDING_FIXED_SANITY","SPOT_SPREAD_TOO_WIDE":"EXCESSIVE_SPOT_SPREAD","PERP_SPREAD_TOO_WIDE":"EXCESSIVE_PERP_SPREAD","NO_SPOT_MARKET":"NO_EXECUTABLE_SPOT_LEG","MISSING_PERP_DATA":"NO_EXECUTABLE_PERP_LEG"}
            hard_rejects.extend(mapped for flag,mapped in hard_flag_map.items() if flag in risk.flags)
            if stable.hard_reject:hard_rejects.extend(stable.risk_flags)
            if extreme.classification=="HARD_REJECT":hard_rejects.append("EXTREME_FUNDING_NONLINEAR")
            if deriv_ratio is not None and deriv_ratio>settings.survivability.derivatives_spot_ratio_warning:flags.extend(["THIN_SPOT","DERIVATIVES_DOMINATED_MARKET"])
            if oi_ratio is not None and oi_ratio>settings.survivability.oi_spot_volume_warning:flags.append("OI_DOMINATES_SPOT_VOLUME")
            confidence=max(0,int(confidence-extreme.score*.35))
            if not forecast.sufficient_history: confidence = min(confidence, 65)
            if bstats.samples < settings.funding_forecast.min_samples: confidence = min(confidence, 70)
            if confidence < settings.scanner.min_confidence_score and "LOW_CONFIDENCE" not in flags: flags.append("LOW_CONFIDENCE")
            volume_values = [x for x in (spot.volume_24h, perp.volume_24h) if x is not None]
            positive_reject = (("funding is non-positive for long spot / short perp",) if perp.funding_rate <= 0 else ())
            borrow=assess_borrow(perp.base_asset,settings.shadow.trade_notional,spot.price,168,None) if perp.funding_rate<=0 else None
            if borrow and not borrow.executable:hard_rejects.append("REQUIRED_BORROW_UNAVAILABLE")
            if hard_rejects or risk.filtered:execution_class="NON_EXECUTABLE"
            elif tier.tier=="TIER_C_EXPERIMENTAL" or extreme.classification=="SHADOW_ONLY":execution_class="SHADOW_ONLY_EXPERIMENTAL"
            elif tier.tier=="TIER_A_CORE":execution_class="EXECUTABLE_CORE"
            else:execution_class="EXECUTABLE_SELECTIVE"
            formal=set(settings.economic_validation.formal_exchanges)
            risk_pass=not hard_rejects and not risk.filtered and perp.funding_rate>0 and spot.exchange in formal and perp.exchange in formal
            econ=evaluate_economics(expected_funding_apr=forecast.expected_apr,conservative_funding_apr=forecast.conservative_apr,
                round_trip_cost_pct=costs.total_pct,survivability_score=survival.score,forecast=forecast,funding_interval_hours=perp.funding_interval_hours,
                horizon_days=settings.economic_validation.horizon_days,benchmark_apr=settings.benchmark.aer_pct,
                minimum_excess_apr=settings.economic_validation.minimum_excess_apr_pct,target_excess_apr=settings.economic_validation.target_excess_apr_pct,
                target_survival_apr=settings.economic_validation.target_survival_apr_pct,minimum_favorable_probability=settings.economic_validation.minimum_favorable_probability,
                risk_pass=risk_pass,tier_pass=tier.tier in ("TIER_A_CORE","TIER_B_SELECTIVE"),stable_funding=forecast.sufficient_history and forecast.flip_frequency<=.3)
            holding=econ.horizons
            for values in holding.values():
                values.update({"trading_cost_pct":taker_fees+costs.breakdown["estimated_bid_ask_spread_pct"],
                    "estimated_slippage_pct":costs.breakdown["estimated_slippage_pct"],
                    "basis_cost_pct":costs.breakdown["adverse_entry_basis_pct"]+costs.breakdown["expected_exit_basis_cost_pct"]})
            selected=holding[f"{econ.best_horizon_days}d"]
            expected_apr=float(selected["expected_net_apr_pct"]);conservative_net=float(selected["conservative_net_apr_pct"])
            _,maker_apr=holding_period_return(forecast.expected_apr,maker_total,econ.best_horizon_days*24)
            survival_adjusted=None if hard_rejects or risk.filtered else econ.survival_adjusted_apr
            excess=survival_adjusted-settings.benchmark.aer_pct if survival_adjusted is not None else None
            fee_sources = {settings.costs.exchanges[spot.exchange].fee_source, settings.costs.exchanges[perp.exchange].fee_source}
            opportunities.append(Opportunity(perp.base_asset, perp.quote_asset, spot.exchange, perp.exchange, "LONG_SPOT_SHORT_PERP",
                forecast.current_apr, conservative_net, perp.funding_rate, perp.funding_interval_hours, basis,
                costs.total_pct, min(volume_values) if volume_values else None, perp.open_interest, tuple(dict.fromkeys(flags+hard_rejects)), risk.filtered or perp.funding_rate <= 0 or bool(hard_rejects),
                risk.filter_reasons + positive_reject + tuple(hard_rejects), max(0.0, max((now-spot.timestamp).total_seconds(), (now-perp.timestamp).total_seconds())),
                confidence, True, costs.breakdown, now, forecast.current_apr, forecast.historical_apr, forecast.expected_apr,
                forecast.conservative_apr, forecast.samples, forecast.sign_persistence,forecast.positive_persistence,forecast.negative_persistence,forecast.flip_frequency, forecast.volatility,
                bstats.volatility_pct, bstats.percentile, next(iter(fee_sources)) if len(fee_sources)==1 else "mixed", holding,
                slippage_details, capital.__dict__, spot.exchange != perp.exchange,
                expected_net_apr=expected_apr,conservative_net_apr=conservative_net,maker_scenario_apr=maker_apr,benchmark_apr=settings.benchmark.aer_pct,
                excess_apr=excess,survival_adjusted_apr=survival_adjusted,survivability_score=survival.score,hard_reject_reasons=tuple(dict.fromkeys(hard_rejects)),
                execution_class=execution_class,asset_tier=tier.tier,funding_extremeness_score=extreme.score,median_funding_across_venues=extreme.median_across_venues,
                venue_funding_deviation=extreme.venue_deviation,derivatives_to_spot_volume_ratio=deriv_ratio,oi_to_spot_volume_ratio=oi_ratio,
                settlement_asset=perp.settlement_asset or perp.quote_asset,collateral_asset=perp.collateral_asset or perp.quote_asset,stablecoin_basis_pct=stable.basis_pct,
                conversion_cost_pct=stable.conversion_cost_pct,stablecoin_risk_flags=stable.risk_flags,borrow=borrow.__dict__ if borrow else {},
                breakeven_holding_period_days=econ.breakeven_holding_period_days,best_horizon_days=econ.best_horizon_days,
                probability_funding_remains_favorable=econ.probability_favorable,expected_profitable_holding_duration_days=forecast.expected_favorable_duration_days,
                economic_status=econ.status,economic_qualified=econ.qualified,external_yield_name=settings.benchmark.name,
                best_available_external_yield=settings.benchmark.aer_pct,excess_yield=excess,
                activation_status=activation_status(survival_adjusted,settings.benchmark.aer_pct,econ.qualified)))
    return sorted(opportunities, key=lambda x: (x.survival_adjusted_apr is not None,x.survival_adjusted_apr if x.survival_adjusted_apr is not None else -1e12,x.conservative_net_apr or -1e12), reverse=True)
