from __future__ import annotations

import os
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from money_engine.account_fees.adapters import (
    BinanceFeeDiscovery,
    BitgetFeeDiscovery,
    BybitFeeDiscovery,
    DangerousApiPermissionError,
    FeeDiscoveryFailure,
    GateFeeDiscovery,
    HyperliquidFeeDiscovery,
    OKXFeeDiscovery,
    _env,
    _verify_binance_permissions,
    _verify_bybit_permissions,
    _verify_okx_permissions,
)
from money_engine.account_fees.models import (
    ACCOUNT_API,
    EXECUTABLE_FEE_SOURCES,
    FEE_DISCOVERY_FAILED,
    FEE_UNKNOWN,
    API_ERROR,
    MANUAL_VERIFIED,
    PUBLIC_ADDRESS_NO_SECRET,
    PUBLIC_DEFAULT,
    UNKNOWN,
    UNSAFE_PERMISSION,
    UNVERIFIED_PERMISSION,
    VERIFIED_READ_ONLY,
    FeeDiscoveryResult,
    FeeProfile,
    FeeSnapshot,
)
from money_engine.config import Settings


FEE_NOT_ACCOUNT_VERIFIED = "FEE_NOT_ACCOUNT_VERIFIED"


class SecretLeakError(RuntimeError):
    pass


class SecretLeakAuditor:
    """Checks persisted/local artifacts for configured secrets without exposing values."""

    SECRET_NAMES = (
        "BINANCE_API_KEY", "BINANCE_API_SECRET", "BYBIT_API_KEY", "BYBIT_API_SECRET",
        "OKX_API_KEY", "OKX_API_SECRET", "OKX_API_PASSPHRASE",
        "BITGET_API_KEY", "BITGET_API_SECRET", "BITGET_API_PASSPHRASE",
        "GATE_API_KEY", "GATE_API_SECRET", "HYPERLIQUID_PRIVATE_KEY",
        "MONEY_ENGINE_BINANCE_READONLY_KEY", "MONEY_ENGINE_BINANCE_READONLY_SECRET",
        "MONEY_ENGINE_BYBIT_READONLY_KEY", "MONEY_ENGINE_BYBIT_READONLY_SECRET",
        "MONEY_ENGINE_OKX_READONLY_KEY", "MONEY_ENGINE_OKX_READONLY_SECRET",
        "MONEY_ENGINE_OKX_READONLY_PASSPHRASE",
    )

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or Path.cwd()).resolve()

    def assert_clean(self) -> dict:
        secrets = tuple(value.encode() for name in self.SECRET_NAMES if len(value := os.getenv(name, "")) >= 8)
        if not secrets:
            return {"checked": True, "configured_secret_count": 0, "leaks": []}
        leaks: list[str] = []
        for relative in ("data", "output", "logs"):
            folder = self.root / relative
            if not folder.exists(): continue
            for path in folder.rglob("*"):
                if path.is_file() and any(secret in path.read_bytes() for secret in secrets):
                    leaks.append(str(path.relative_to(self.root)))
        if any(secret in _git_diff(self.root).encode() for secret in secrets): leaks.append("git_diff")
        if leaks: raise SecretLeakError(f"secret persistence audit failed in {sorted(set(leaks))}")
        return {"checked": True, "configured_secret_count": len(secrets), "leaks": []}


class AccountFeeDiscovery:
    """Runs isolated read-only venue adapters. Failures never produce numeric defaults."""

    def __init__(self, settings: Settings, adapters: tuple | None = None) -> None:
        self.settings = settings
        self.auditor = SecretLeakAuditor()
        self.adapters = adapters or (
            BinanceFeeDiscovery(), BybitFeeDiscovery(), OKXFeeDiscovery(), BitgetFeeDiscovery(),
            HyperliquidFeeDiscovery(), GateFeeDiscovery(),
        )

    async def discover_all(self) -> list[FeeDiscoveryResult]:
        self.auditor.assert_clean()
        timeout = httpx.Timeout(self.settings.scanner.request_timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "money-engine/account-fee-discovery-v1"}) as client:
            results = [await self._discover_one(adapter, client) for adapter in self.adapters]
        self.auditor.assert_clean()
        return results

    async def _discover_one(self, adapter, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        try:
            return await adapter.discover(client)
        except DangerousApiPermissionError:
            return FeeDiscoveryResult(adapter.exchange, UNSAFE_PERMISSION, (), UNVERIFIED_PERMISSION,
                                      "DANGEROUS_OR_UNVERIFIED_PERMISSION", "failed closed")
        except FeeDiscoveryFailure as exc:
            return FeeDiscoveryResult(adapter.exchange, API_ERROR, (), UNVERIFIED_PERMISSION,
                                      exc.code, "account fee discovery failed closed")
        except (KeyError, TypeError, ValueError, httpx.HTTPError):
            return FeeDiscoveryResult(adapter.exchange, API_ERROR, (), UNVERIFIED_PERMISSION,
                                      "MALFORMED_RESPONSE", "account fee discovery failed closed")


def mark_stale(profile: FeeProfile, max_age_hours: float, now: datetime | None = None) -> FeeProfile:
    reference = now or datetime.now(UTC)
    stale = reference - profile.verified_at > timedelta(hours=max_age_hours)
    return replace(profile, stale=stale)


def apply_fee_snapshots(settings: Settings, snapshots: list[dict]):
    """Compatibility bridge: only verified, non-stale account/manual fees may enter economics."""
    exchanges = dict(settings.costs.exchanges); grouped: dict[str, dict[str, dict]] = {}
    for row in snapshots:
        if row.get("fee_source") not in EXECUTABLE_FEE_SOURCES or bool(row.get("stale")):
            continue
        grouped.setdefault(row["exchange"], {})[row["market_type"]] = row
    for exchange, markets in grouped.items():
        if exchange not in exchanges: continue
        spot, perp = markets.get("spot"), markets.get("perp")
        if not spot or not perp: continue
        current = exchanges[exchange]
        sources={x.get("fee_source") for x in (spot,perp)}
        source=next(iter(sources)) if len(sources)==1 else "MIXED_VERIFIED"
        exchanges[exchange] = replace(current,
            spot_maker_fee_pct=float(spot["maker_fee_pct"]), spot_taker_fee_pct=float(spot["taker_fee_pct"]),
            perp_maker_fee_pct=float(perp["maker_fee_pct"]), perp_taker_fee_pct=float(perp["taker_fee_pct"]),
            fee_source=source)
    return replace(settings, costs=replace(settings.costs, exchanges=exchanges))


def _git_diff(root: Path) -> str:
    try:
        path = str(root).replace("\\", "/")
        return subprocess.run(["git", "-c", f"safe.directory={path}", "diff", "--", "."], cwd=root,
                              capture_output=True, text=True, timeout=5, check=True).stdout
    except Exception:
        return ""
