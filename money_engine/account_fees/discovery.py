from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import subprocess
import time
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode

import httpx

from money_engine.config import Settings
from money_engine.account_fees.economics import calculate_spot_economic_fee


ACCOUNT_API = "ACCOUNT_API"
FEE_NOT_ACCOUNT_VERIFIED = "FEE_NOT_ACCOUNT_VERIFIED"
VERIFIED_READ_ONLY = "VERIFIED_READ_ONLY"
PUBLIC_ADDRESS_NO_SECRET = "PUBLIC_ADDRESS_NO_SECRET"
UNVERIFIED_PERMISSION = "UNVERIFIED_PERMISSION"


class DangerousApiPermissionError(RuntimeError):
    pass


class SecretLeakError(RuntimeError):
    pass


@dataclass(frozen=True)
class FeeSnapshot:
    exchange: str
    market_type: str
    symbol_or_category: str
    maker_fee_pct: float
    taker_fee_pct: float
    fee_source: str
    retrieved_at: datetime
    permission_status: str = UNVERIFIED_PERMISSION
    fee_details: dict | None = None

    def to_dict(self) -> dict:
        result = asdict(self)
        result["retrieved_at"] = self.retrieved_at.isoformat()
        return result


@dataclass(frozen=True)
class FeeDiscoveryResult:
    exchange: str
    status: str
    snapshots: tuple[FeeSnapshot, ...]
    permission_status: str
    warning: str | None = None

    @property
    def permission_verified(self) -> bool:
        return self.permission_status in (VERIFIED_READ_ONLY, PUBLIC_ADDRESS_NO_SECRET)

    def to_dict(self) -> dict:
        return {
            "exchange": self.exchange,
            "status": self.status,
            "snapshots": [x.to_dict() for x in self.snapshots],
            "permission_status": self.permission_status,
            "permission_verified": self.permission_verified,
            "warning": self.warning,
        }


class SecretLeakAuditor:
    """Checks persisted/local artifacts for configured secrets without exposing them."""

    SECRET_NAMES = (
        "BINANCE_API_KEY",
        "BINANCE_API_SECRET",
        "BYBIT_API_KEY",
        "BYBIT_API_SECRET",
        "OKX_API_KEY",
        "OKX_API_SECRET",
        "OKX_API_PASSPHRASE",
        "MONEY_ENGINE_BINANCE_READONLY_KEY",
        "MONEY_ENGINE_BINANCE_READONLY_SECRET",
        "MONEY_ENGINE_BYBIT_READONLY_KEY",
        "MONEY_ENGINE_BYBIT_READONLY_SECRET",
        "MONEY_ENGINE_OKX_READONLY_KEY",
        "MONEY_ENGINE_OKX_READONLY_SECRET",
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
            if not folder.exists():
                continue
            for path in folder.rglob("*"):
                if path.is_file() and any(secret in path.read_bytes() for secret in secrets):
                    leaks.append(str(path.relative_to(self.root)))
        diff = _git_diff(self.root).encode()
        if any(secret in diff for secret in secrets):
            leaks.append("git_diff")
        if leaks:
            raise SecretLeakError(f"secret persistence audit failed in {sorted(set(leaks))}")
        return {"checked": True, "configured_secret_count": len(secrets), "leaks": []}


class AccountFeeDiscovery:
    """Reads fee data only. Credentials stay in process environment and are never returned or persisted."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.auditor = SecretLeakAuditor()

    async def discover_all(self) -> list[FeeDiscoveryResult]:
        self.auditor.assert_clean()
        async with httpx.AsyncClient(timeout=12, headers={"User-Agent": "money-engine-rc1/fee-discovery"}) as client:
            results = []
            for exchange in self.settings.scanner.exchanges:
                try:
                    results.append(await getattr(self, f"_{exchange}")(client))
                except DangerousApiPermissionError:
                    raise
                except Exception:
                    results.append(self._public(exchange, "Account fee lookup failed safely; no credential details exposed"))
        self.auditor.assert_clean()
        return results

    def _public(self, exchange: str, warning: str | None = None) -> FeeDiscoveryResult:
        fee = self.settings.costs.exchanges[exchange]
        now = datetime.now(UTC)
        snapshots = (
            FeeSnapshot(exchange, "spot", "default", fee.spot_maker_fee_pct, fee.spot_taker_fee_pct, "PUBLIC_DEFAULT", now, UNVERIFIED_PERMISSION),
            FeeSnapshot(exchange, "perp", "default", fee.perp_maker_fee_pct, fee.perp_taker_fee_pct, "PUBLIC_DEFAULT", now, UNVERIFIED_PERMISSION),
        )
        return FeeDiscoveryResult(exchange, FEE_NOT_ACCOUNT_VERIFIED, snapshots, UNVERIFIED_PERMISSION, warning or "No read-only account credentials configured")

    async def _binance(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        key = _env("BINANCE_API_KEY", "MONEY_ENGINE_BINANCE_READONLY_KEY")
        secret = _env("BINANCE_API_SECRET", "MONEY_ENGINE_BINANCE_READONLY_SECRET")
        if not key or not secret:
            return self._public("binance")
        permissions = await _binance_get(client, "https://api.binance.com/sapi/v1/account/apiRestrictions", key, secret, {})
        _verify_binance_permissions(permissions)
        spot = await _binance_get(client, "https://api.binance.com/api/v3/account/commission", key, secret, {"symbol": "BTCUSDT"})
        account_mode="STANDARD";api_family="FAPI"
        try:
            await _binance_get(client,"https://api.binance.com/sapi/v1/portfolio/account",key,secret,{})
            account_mode="PORTFOLIO_MARGIN";api_family="PAPI"
        except httpx.HTTPStatusError as exc:
            try:code=exc.response.json().get("code")
            except Exception:code=None
            if code in (-2015,-1002):account_mode="UNVERIFIED";api_family="UNVERIFIED"
        perp_url="https://papi.binance.com/papi/v1/um/commissionRate" if api_family=="PAPI" else "https://fapi.binance.com/fapi/v1/commissionRate"
        perp = await _binance_get(client, perp_url, key, secret, {"symbol": "BTCUSDT"})
        now = datetime.now(UTC)
        discount=spot.get("discount",{});discount_enabled=bool(discount.get("enabledForAccount")) and bool(discount.get("enabledForSymbol")) and discount.get("discountAsset")=="BNB"
        discount_multiplier=float(discount["discount"]) if discount_enabled and discount.get("discount") is not None else None
        referral=_optional_rate("BINANCE_SPOT_REFERRAL_REBATE_RATE")
        maker_economic=calculate_spot_economic_fee(float(spot["standardCommission"]["maker"])*100,float(spot["specialCommission"]["maker"])*100,float(spot["taxCommission"]["maker"])*100,discount_enabled=discount_enabled,discount_multiplier=discount_multiplier,referral_rebate_rate=referral)
        taker_economic=calculate_spot_economic_fee(float(spot["standardCommission"]["taker"])*100,float(spot["specialCommission"]["taker"])*100,float(spot["taxCommission"]["taker"])*100,discount_enabled=discount_enabled,discount_multiplier=discount_multiplier,referral_rebate_rate=referral)
        spot_details={"standardCommission":spot["standardCommission"],"specialCommission":spot["specialCommission"],"taxCommission":spot["taxCommission"],"discount":discount,"maker_economics":maker_economic.to_dict(),"taker_economics":taker_economic.to_dict(),"referral_rebate_source":"USER_VERIFIED_CONFIG" if referral is not None else "UNVERIFIED"}
        perp_details={"account_mode":account_mode,"api_family":api_family,"base_maker_fee_pct":float(perp["makerCommissionRate"])*100,"base_taker_fee_pct":float(perp["takerCommissionRate"])*100,"base_fee_source":"ACCOUNT_API","bnb_discount":"UNVERIFIED","bnb_discount_source":"UNVERIFIED","charged_maker_fee_pct":None,"charged_taker_fee_pct":None,"charged_fee_source":"UNVERIFIED","referral_rebate":"UNVERIFIED","referral_rebate_source":"UNVERIFIED","economic_effective_maker_fee_pct":None,"economic_effective_taker_fee_pct":None,"economic_effective_fee_source":"UNVERIFIED","verification_status":"BASE_RATE_ACCOUNT_VERIFIED_EFFECTIVE_RATE_UNVERIFIED"}
        snapshots = (
            FeeSnapshot("binance", "spot", "BTCUSDT",maker_economic.economic_effective_fee_rate_pct if maker_economic.economic_effective_fee_rate_pct is not None else maker_economic.charged_fee_rate_pct,taker_economic.economic_effective_fee_rate_pct if taker_economic.economic_effective_fee_rate_pct is not None else taker_economic.charged_fee_rate_pct, ACCOUNT_API, now, VERIFIED_READ_ONLY,spot_details),
            FeeSnapshot("binance", "perp", "BTCUSDT", float(perp["makerCommissionRate"]) * 100, float(perp["takerCommissionRate"]) * 100, ACCOUNT_API, now, VERIFIED_READ_ONLY,perp_details),
        )
        return FeeDiscoveryResult("binance", ACCOUNT_API, snapshots, VERIFIED_READ_ONLY)

    async def _bybit(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        key = _env("BYBIT_API_KEY", "MONEY_ENGINE_BYBIT_READONLY_KEY")
        secret = _env("BYBIT_API_SECRET", "MONEY_ENGINE_BYBIT_READONLY_SECRET")
        if not key or not secret:
            return self._public("bybit")
        info = await _bybit_get(client, "/v5/user/query-api", key, secret, {})
        result = info.get("result", {})
        _verify_bybit_permissions(result)
        now = datetime.now(UTC)
        snapshots = []
        for category, market_type in (("spot", "spot"), ("linear", "perp")):
            data = await _bybit_get(client, "/v5/account/fee-rate", key, secret, {"category": category, "symbol": "BTCUSDT"})
            row = data["result"]["list"][0]
            snapshots.append(FeeSnapshot("bybit", market_type, "BTCUSDT", float(row["makerFeeRate"]) * 100, float(row["takerFeeRate"]) * 100, ACCOUNT_API, now, VERIFIED_READ_ONLY))
        return FeeDiscoveryResult("bybit", ACCOUNT_API, tuple(snapshots), VERIFIED_READ_ONLY)

    async def _okx(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        key = _env("OKX_API_KEY", "MONEY_ENGINE_OKX_READONLY_KEY")
        secret = _env("OKX_API_SECRET", "MONEY_ENGINE_OKX_READONLY_SECRET")
        phrase = _env("OKX_API_PASSPHRASE", "MONEY_ENGINE_OKX_READONLY_PASSPHRASE")
        if not key or not secret or not phrase:
            return self._public("okx")
        config = await _okx_get(client, "/api/v5/account/config", key, secret, phrase, {})
        _verify_okx_permissions(config["data"][0].get("perm", ""))
        now = datetime.now(UTC)
        spot_row = (await _okx_get(client, "/api/v5/account/trade-fee", key, secret, phrase, {"instType": "SPOT", "instId": "BTC-USDT"}))["data"][0]
        derivative_rows = []
        for instrument_type in ("SWAP", "FUTURES"):
            derivative_rows.append((await _okx_get(client, "/api/v5/account/trade-fee", key, secret, phrase, {"instType": instrument_type}))["data"][0])
        derivative_maker = max(_okx_charge(row["maker"]) for row in derivative_rows)
        derivative_taker = max(_okx_charge(row["taker"]) for row in derivative_rows)
        snapshots = (
            FeeSnapshot("okx", "spot", "BTC-USDT", _okx_charge(spot_row["maker"]), _okx_charge(spot_row["taker"]), ACCOUNT_API, now, VERIFIED_READ_ONLY),
            FeeSnapshot("okx", "perp", "SWAP/FUTURES_MAX", derivative_maker, derivative_taker, ACCOUNT_API, now, VERIFIED_READ_ONLY),
        )
        return FeeDiscoveryResult("okx", ACCOUNT_API, snapshots, VERIFIED_READ_ONLY)

    async def _hyperliquid(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        address = _env("HYPERLIQUID_ADDRESS", "MONEY_ENGINE_HYPERLIQUID_ADDRESS")
        if not address:
            return self._public("hyperliquid", "Set only a public address; no private key is accepted")
        response = await client.post("https://api.hyperliquid.xyz/info", json={"type": "userFees", "user": address})
        response.raise_for_status()
        data = response.json()
        now = datetime.now(UTC)
        snapshots = (
            FeeSnapshot("hyperliquid", "spot", "account", float(data["userSpotAddRate"]) * 100, float(data["userSpotCrossRate"]) * 100, ACCOUNT_API, now, PUBLIC_ADDRESS_NO_SECRET),
            FeeSnapshot("hyperliquid", "perp", "account", float(data["userAddRate"]) * 100, float(data["userCrossRate"]) * 100, ACCOUNT_API, now, PUBLIC_ADDRESS_NO_SECRET),
        )
        return FeeDiscoveryResult("hyperliquid", ACCOUNT_API, snapshots, PUBLIC_ADDRESS_NO_SECRET, "Public-address query; there is no API-key permission surface")


async def _binance_get(client, url, key, secret, params):
    payload = {**params, "timestamp": int(time.time() * 1000)}
    query = urlencode(payload)
    payload["signature"] = hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()
    response = await client.get(url, params=payload, headers={"X-MBX-APIKEY": key})
    response.raise_for_status()
    return response.json()


async def _bybit_get(client, path, key, secret, params):
    timestamp = str(int(time.time() * 1000))
    query = urlencode(sorted(params.items()))
    signature = hmac.new(secret.encode(), f"{timestamp}{key}5000{query}".encode(), hashlib.sha256).hexdigest()
    response = await client.get("https://api.bybit.com" + path, params=params, headers={"X-BAPI-API-KEY": key, "X-BAPI-TIMESTAMP": timestamp, "X-BAPI-RECV-WINDOW": "5000", "X-BAPI-SIGN": signature})
    response.raise_for_status()
    data = response.json()
    if data.get("retCode") != 0:
        raise RuntimeError("Bybit account API rejected request")
    return data


async def _okx_get(client, path, key, secret, phrase, params):
    timestamp = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    query = "?" + urlencode(params) if params else ""
    signature = base64.b64encode(hmac.new(secret.encode(), f"{timestamp}GET{path}{query}".encode(), hashlib.sha256).digest()).decode()
    response = await client.get("https://www.okx.com" + path, params=params, headers={"OK-ACCESS-KEY": key, "OK-ACCESS-SIGN": signature, "OK-ACCESS-TIMESTAMP": timestamp, "OK-ACCESS-PASSPHRASE": phrase})
    response.raise_for_status()
    data = response.json()
    if data.get("code") != "0":
        raise RuntimeError("OKX account API rejected request")
    return data


def _env(primary: str, legacy: str) -> str | None:
    return os.getenv(primary) or os.getenv(legacy)


def _optional_rate(name:str)->float|None:
    value=os.getenv(name)
    if value is None or not value.strip():return None
    result=float(value)
    if not 0<=result<=1:raise ValueError(f"{name} must be between zero and one")
    return result


def _okx_charge(value: str | float) -> float:
    return abs(float(value)) * 100


def _verify_binance_permissions(permissions: dict) -> str:
    dangerous = (
        "enableWithdrawals", "enableInternalTransfer", "permitsUniversalTransfer", "enableMargin", "enableFutures",
        "enableVanillaOptions", "enableFixApiTrade", "enableSpotAndMarginTrading", "enablePortfolioMarginTrading",
    )
    if any(bool(permissions.get(name)) for name in dangerous) or not permissions.get("enableReading"):
        raise DangerousApiPermissionError("Binance API key has trade/withdraw/transfer permission or lacks read permission; failed closed")
    return VERIFIED_READ_ONLY


def _verify_bybit_permissions(result: dict) -> str:
    if result.get("readOnly") not in (1, "1"):
        raise DangerousApiPermissionError("Bybit API key is not read-only; failed closed")
    if any(bool(values) for values in result.get("permissions", {}).values()):
        raise DangerousApiPermissionError("Bybit API key includes trade/wallet permissions; failed closed")
    return VERIFIED_READ_ONLY


def _verify_okx_permissions(raw: str) -> str:
    permissions = {item.strip().lower() for item in str(raw).split(",")}
    if "trade" in permissions or "withdraw" in permissions or "read_only" not in permissions and "read" not in permissions:
        raise DangerousApiPermissionError("OKX API key has trade/withdraw permission or lacks read permission; failed closed")
    return VERIFIED_READ_ONLY


def _git_diff(root: Path) -> str:
    try:
        path = str(root).replace("\\", "/")
        return subprocess.run(["git", "-c", f"safe.directory={path}", "diff", "--", "."], cwd=root, capture_output=True, text=True, timeout=5, check=True).stdout
    except Exception:
        return ""


def apply_fee_snapshots(settings: Settings, snapshots: list[dict]):
    exchanges = dict(settings.costs.exchanges)
    grouped: dict[str, dict[str, dict]] = {}
    for row in snapshots:
        grouped.setdefault(row["exchange"], {})[row["market_type"]] = row
    for exchange, markets in grouped.items():
        if exchange not in exchanges:
            continue
        current = exchanges[exchange]
        spot = markets.get("spot")
        perp = markets.get("perp")
        source = ACCOUNT_API if spot and perp and all(x.get("fee_source") == ACCOUNT_API for x in (spot, perp)) else current.fee_source
        exchanges[exchange] = replace(
            current,
            spot_maker_fee_pct=float(spot["maker_fee_pct"]) if spot else current.spot_maker_fee_pct,
            spot_taker_fee_pct=float(spot["taker_fee_pct"]) if spot else current.spot_taker_fee_pct,
            perp_maker_fee_pct=float(perp["maker_fee_pct"]) if perp else current.perp_maker_fee_pct,
            perp_taker_fee_pct=float(perp["taker_fee_pct"]) if perp else current.perp_taker_fee_pct,
            fee_source=source,
        )
    return replace(settings, costs=replace(settings.costs, exchanges=exchanges))
