from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from urllib.parse import urlencode
from pathlib import Path

import httpx

from money_engine.account_fees.economics import calculate_spot_economic_fee
from money_engine.account_fees.models import (
    ACCOUNT_API,
    ACCOUNT_PUBLIC_ADDRESS_API,
    ACCOUNT_VERIFIED,
    CALCULATED_FROM_ACCOUNT_API,
    PARTIALLY_VERIFIED,
    PUBLIC_ADDRESS_NO_SECRET,
    UNVERIFIED,
    USER_VERIFIED_CONFIG,
    VERIFIED_READ_ONLY,
    WAITING_FOR_CREDENTIALS,
    FeeDiscoveryResult,
    FeeProfile,
    raw_payload_hash,
)


class DangerousApiPermissionError(RuntimeError):
    pass


class FeeDiscoveryFailure(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class FinancialWriteBlockedError(RuntimeError):
    pass


class FinancialWriteGuard:
    FORBIDDEN_TOKENS = (
        "order", "trade", "withdraw", "transfer", "convert", "subscribe", "subscription",
        "redeem", "redemption", "borrow", "repay", "leverage", "api-key", "api_key",
    )

    @classmethod
    def validate(cls, method: str, url: str, *, json_body: dict | None = None) -> None:
        method = method.upper()
        if method == "GET":
            return
        if method == "POST" and url == "https://api.hyperliquid.xyz/info" and json_body == {"type": "userFees", "user": json_body.get("user")}:
            return
        raise FinancialWriteBlockedError("financial write operation blocked")


def _account_reference(value: str, *, public: bool = False) -> str:
    return value if public else "credential:" + hashlib.sha256(value.encode()).hexdigest()[:16]


def _number(payload: dict, field: str, *, allow_negative: bool = False) -> float:
    if field not in payload or payload[field] in (None, ""):
        raise FeeDiscoveryFailure("MISSING_FIELD")
    try:
        value = float(payload[field])
    except (TypeError, ValueError) as exc:
        raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
    if not allow_negative and value < 0:
        raise FeeDiscoveryFailure("UNEXPECTED_FEE")
    if abs(value) > 0.05:
        raise FeeDiscoveryFailure("UNEXPECTED_FEE")
    return value * 100


def _profile(exchange: str, account_reference: str, account_tier: str, product_type: str, symbol: str,
             maker: float, taker: float, payload: object, *, discount_enabled: bool | None = None,
             discount_asset: str | None = None, discount_rate: float | None = None,
             permission_status: str = VERIFIED_READ_ONLY, details: dict | None = None,
             account_mode: str = "UNVERIFIED", base_maker: float | None = None,
             base_taker: float | None = None, charged_maker: float | None = None,
             charged_taker: float | None = None, referral_rebate: float | None = None,
             other_rebate: float | None = None, fee_source: str = ACCOUNT_API,
             discount_source: str = UNVERIFIED, rebate_source: str = UNVERIFIED,
             verification_status: str = ACCOUNT_VERIFIED) -> FeeProfile:
    now = datetime.now(UTC)
    return FeeProfile(exchange, account_reference, account_tier, product_type, symbol, maker, taker,
                      discount_enabled, discount_asset, discount_rate, fee_source, now, now,
                      raw_payload_hash(payload), False, permission_status, details, account_mode,
                      maker if base_maker is None else base_maker, taker if base_taker is None else base_taker,
                      maker if charged_maker is None else charged_maker, taker if charged_taker is None else charged_taker,
                      referral_rebate, other_rebate, maker, taker, discount_source, rebate_source, verification_status)


class BaseFeeDiscovery(ABC):
    exchange: str

    @abstractmethod
    async def discover(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        raise NotImplementedError

    def waiting(self, warning: str = "account credentials are not configured") -> FeeDiscoveryResult:
        return FeeDiscoveryResult(self.exchange, WAITING_FOR_CREDENTIALS, (), warning=warning)

    async def request(self, client: httpx.AsyncClient, method: str, url: str, **kwargs) -> httpx.Response:
        FinancialWriteGuard.validate(method, url, json_body=kwargs.get("json"))
        try:
            response = await client.request(method, url, **kwargs)
        except httpx.TimeoutException as exc:
            raise FeeDiscoveryFailure("TIMEOUT") from exc
        provider = _safe_provider_code(response)
        suffix = f"_PROVIDER_{provider}" if provider else ""
        if response.status_code in (401, 403):
            raise FeeDiscoveryFailure(f"INVALID_CREDENTIAL_HTTP_{response.status_code}{suffix}")
        if response.status_code == 429:
            raise FeeDiscoveryFailure(f"RATE_LIMITED_HTTP_429{suffix}")
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise FeeDiscoveryFailure(f"HTTP_{response.status_code}{suffix}") from exc
        return response


class BinanceFeeDiscovery(BaseFeeDiscovery):
    exchange = "binance"

    async def discover(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        key = _env("BINANCE_API_KEY", "MONEY_ENGINE_BINANCE_READONLY_KEY")
        secret = _env("BINANCE_API_SECRET", "MONEY_ENGINE_BINANCE_READONLY_SECRET")
        if not key or not secret:
            return self.waiting()
        permissions = await self._get(client, "https://api.binance.com/sapi/v1/account/apiRestrictions", key, secret, {})
        _verify_binance_permissions(permissions)
        spot = await self._get(client, "https://api.binance.com/api/v3/account/commission", key, secret, {"symbol": "BTCUSDT"})
        account_mode, api_family = "STANDARD", "FAPI"
        try:
            await self._get(client, "https://api.binance.com/sapi/v1/portfolio/account", key, secret, {})
            account_mode, api_family = "PORTFOLIO_MARGIN", "PAPI"
        except FeeDiscoveryFailure as exc:
            if exc.code not in ("INVALID_CREDENTIAL", "HTTP_ERROR"):
                raise
            account_mode, api_family = "UNVERIFIED", "UNVERIFIED"
        if api_family == "UNVERIFIED":
            raise FeeDiscoveryFailure("ACCOUNT_MODE_UNVERIFIED")
        perp_url = "https://papi.binance.com/papi/v1/um/commissionRate" if api_family == "PAPI" else "https://fapi.binance.com/fapi/v1/commissionRate"
        perp = await self._get(client, perp_url, key, secret, {"symbol": "BTCUSDT"})
        try:
            standard, special, tax = spot["standardCommission"], spot["specialCommission"], spot["taxCommission"]
            discount = spot["discount"]
        except (KeyError, TypeError) as exc:
            raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
        enabled = bool(discount.get("enabledForAccount") and discount.get("enabledForSymbol"))
        multiplier = float(discount["discount"]) if enabled and discount.get("discount") not in (None, "") else None
        referral = _optional_rate("BINANCE_SPOT_REFERRAL_REBATE_RATE")
        maker_econ = calculate_spot_economic_fee(float(standard["maker"]) * 100, float(special["maker"]) * 100,
                                                  float(tax["maker"]) * 100, discount_enabled=enabled,
                                                  discount_multiplier=multiplier, referral_rebate_rate=referral)
        taker_econ = calculate_spot_economic_fee(float(standard["taker"]) * 100, float(special["taker"]) * 100,
                                                  float(tax["taker"]) * 100, discount_enabled=enabled,
                                                  discount_multiplier=multiplier, referral_rebate_rate=referral)
        maker = maker_econ.economic_effective_fee_rate_pct if maker_econ.economic_effective_fee_rate_pct is not None else maker_econ.charged_fee_rate_pct
        taker = taker_econ.economic_effective_fee_rate_pct if taker_econ.economic_effective_fee_rate_pct is not None else taker_econ.charged_fee_rate_pct
        ref = _account_reference(key)
        profiles = (
            _profile("binance", ref, "UNVERIFIED", "SPOT", "BTCUSDT", maker, taker, spot,
                     discount_enabled=enabled, discount_asset=discount.get("discountAsset"),
                     discount_rate=1 - multiplier if multiplier is not None else None,
                     details={"standardCommission": standard, "specialCommission": special, "taxCommission": tax,
                              "discount_multiplier": multiplier}, account_mode="SPOT",
                     base_maker=(float(standard["maker"])+float(special["maker"])+float(tax["maker"]))*100,
                     base_taker=(float(standard["taker"])+float(special["taker"])+float(tax["taker"]))*100,
                     charged_maker=maker_econ.charged_fee_rate_pct, charged_taker=taker_econ.charged_fee_rate_pct,
                     referral_rebate=referral, fee_source=CALCULATED_FROM_ACCOUNT_API,
                     discount_source=ACCOUNT_API, rebate_source=USER_VERIFIED_CONFIG if referral is not None else UNVERIFIED,
                     verification_status=ACCOUNT_VERIFIED if referral is not None else PARTIALLY_VERIFIED),
            _profile("binance", ref, account_mode, "PERP", "BTCUSDT",
                     _number(perp, "makerCommissionRate", allow_negative=True), _number(perp, "takerCommissionRate"), perp,
                     details={"api_family": api_family, "futures_discount": "UNVERIFIED",
                              "futures_referral_rebate": "UNVERIFIED"}, account_mode=account_mode,
                     verification_status=PARTIALLY_VERIFIED),
        )
        return FeeDiscoveryResult("binance", PARTIALLY_VERIFIED, profiles, VERIFIED_READ_ONLY)

    async def _get(self, client: httpx.AsyncClient, url: str, key: str, secret: str, params: dict) -> dict:
        payload = {**params, "timestamp": int(time.time() * 1000)}
        query = urlencode(payload)
        payload["signature"] = hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()
        response = await self.request(client, "GET", url, params=payload, headers={"X-MBX-APIKEY": key})
        try:
            data = response.json()
        except ValueError as exc:
            raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
        if not isinstance(data, dict):
            raise FeeDiscoveryFailure("MALFORMED_RESPONSE")
        return data


class BybitFeeDiscovery(BaseFeeDiscovery):
    exchange = "bybit"

    async def discover(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        key, secret = _env("BYBIT_API_KEY", "MONEY_ENGINE_BYBIT_READONLY_KEY"), _env("BYBIT_API_SECRET", "MONEY_ENGINE_BYBIT_READONLY_SECRET")
        if not key or not secret:
            return self.waiting()
        if _bybit_credential_kind(secret) != "HMAC":
            raise FeeDiscoveryFailure("BYBIT_RSA_KEY_REJECTED_BY_HMAC_ADAPTER")
        info = await self._get(client, "/v5/user/query-api", key, secret, {})
        result = info.get("result")
        if not isinstance(result, dict):
            raise FeeDiscoveryFailure("MALFORMED_RESPONSE")
        _verify_bybit_permissions(result)
        ref = _account_reference(key)
        profiles = []
        for category, product in (("spot", "SPOT"), ("linear", "PERP")):
            payload = await self._get(client, "/v5/account/fee-rate", key, secret, {"category": category, "symbol": "BTCUSDT"})
            try:
                row = payload["result"]["list"][0]
            except (KeyError, IndexError, TypeError) as exc:
                raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
            profiles.append(_profile("bybit", ref, str(result.get("vipLevel", "UNVERIFIED")), product, "BTCUSDT",
                                     _number(row, "makerFeeRate", allow_negative=True), _number(row, "takerFeeRate"), row,
                                     account_mode=str(result.get("uta", result.get("accountType", "UNVERIFIED")))))
        return FeeDiscoveryResult("bybit", ACCOUNT_VERIFIED, tuple(profiles), VERIFIED_READ_ONLY)

    async def _get(self, client: httpx.AsyncClient, path: str, key: str, secret: str, params: dict) -> dict:
        timestamp = str(time.time_ns() // 1_000_000)
        recv_window = "5000"
        query = _bybit_query_string(params)
        signature = _bybit_hmac_signature(timestamp, key, recv_window, query, secret)
        url = "https://api.bybit.com" + path + ("?" + query if query else "")
        response = await self.request(
            client,
            "GET",
            url,
            headers={
                "X-BAPI-API-KEY": key,
                "X-BAPI-TIMESTAMP": timestamp,
                "X-BAPI-RECV-WINDOW": recv_window,
                "X-BAPI-SIGN": signature,
                "X-BAPI-SIGN-TYPE": "2",
                "Content-Type": "application/json",
            },
        )
        try: data = response.json()
        except ValueError as exc: raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
        if not isinstance(data, dict):
            raise FeeDiscoveryFailure("MALFORMED_RESPONSE")
        ret_code = data.get("retCode")
        if ret_code != 0:
            safe_codes = {
                10002: "REQUEST_TIME_WINDOW",
                10003: "INVALID_CREDENTIAL_OR_DOMAIN",
                10004: "INVALID_SIGNATURE",
                10005: "PERMISSION_DENIED",
                10006: "RATE_LIMITED",
                10010: "IP_ALLOWLIST_MISMATCH",
            }
            raise FeeDiscoveryFailure(safe_codes.get(ret_code, "BYBIT_API_ERROR"))
        return data


def _bybit_query_string(params: dict) -> str:
    """Serialize once so the signed bytes exactly match the GET request query."""
    return urlencode([(key, value) for key, value in sorted(params.items()) if value is not None])


def _bybit_signing_payload(timestamp: str, api_key: str, recv_window: str, query: str) -> str:
    return f"{timestamp}{api_key}{recv_window}{query}"


def _bybit_hmac_signature(
    timestamp: str,
    api_key: str,
    recv_window: str,
    query: str,
    secret: str,
) -> str:
    payload = _bybit_signing_payload(timestamp, api_key, recv_window, query)
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def _bybit_credential_kind(secret: str) -> str:
    return "RSA" if "PRIVATE KEY-----" in secret else "HMAC"


class OKXFeeDiscovery(BaseFeeDiscovery):
    exchange = "okx"

    async def discover(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        key = _env("OKX_API_KEY", "MONEY_ENGINE_OKX_READONLY_KEY"); secret = _env("OKX_API_SECRET", "MONEY_ENGINE_OKX_READONLY_SECRET")
        phrase = _env("OKX_API_PASSPHRASE", "MONEY_ENGINE_OKX_READONLY_PASSPHRASE")
        if not key or not secret or not phrase:
            return self.waiting()
        config = await self._get(client, "/api/v5/account/config", key, secret, phrase, {})
        try: account = config["data"][0]
        except (KeyError, IndexError, TypeError) as exc: raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
        _verify_okx_permissions(account.get("perm", "")); ref = _account_reference(key); tier = "UNVERIFIED"
        account_mode = str(account.get("acctLv", "UNVERIFIED"))
        profiles = []
        for inst_type, product, symbol in (("SPOT", "SPOT", "BTC-USDT"), ("SWAP", "PERP", "ACCOUNT_DEFAULT"), ("FUTURES", "FUTURES", "ACCOUNT_DEFAULT")):
            params = {"instType": inst_type, **({"instId": symbol} if inst_type == "SPOT" else {})}
            payload = await self._get(client, "/api/v5/account/trade-fee", key, secret, phrase, params)
            try: row = payload["data"][0]
            except (KeyError, IndexError, TypeError) as exc: raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
            maker_key, taker_key = ("maker", "taker");tier=str(row.get("level",tier))
            profiles.append(_profile("okx", ref, tier, product, symbol, abs(_number(row, maker_key, allow_negative=True)),
                                     abs(_number(row, taker_key, allow_negative=True)), row, account_mode=account_mode,
                                     details={key:row.get(key) for key in ("maker","taker","makerU","takerU","makerUSDC","takerUSDC","level","feeGroup") if key in row}))
        return FeeDiscoveryResult("okx", ACCOUNT_VERIFIED, tuple(profiles), VERIFIED_READ_ONLY)

    async def _get(self, client: httpx.AsyncClient, path: str, key: str, secret: str, phrase: str, params: dict) -> dict:
        timestamp = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        query = "?" + urlencode(params) if params else ""
        signature = base64.b64encode(hmac.new(secret.encode(), f"{timestamp}GET{path}{query}".encode(), hashlib.sha256).digest()).decode()
        response = await self.request(client, "GET", "https://www.okx.com" + path, params=params,
                                      headers={"OK-ACCESS-KEY": key, "OK-ACCESS-SIGN": signature,
                                               "OK-ACCESS-TIMESTAMP": timestamp, "OK-ACCESS-PASSPHRASE": phrase})
        try: data = response.json()
        except ValueError as exc: raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
        if not isinstance(data, dict) or data.get("code") != "0": raise FeeDiscoveryFailure("INVALID_SIGNATURE_OR_SCHEMA")
        return data


class BitgetFeeDiscovery(BaseFeeDiscovery):
    exchange = "bitget"

    async def discover(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        key, secret, phrase = os.getenv("BITGET_API_KEY"), os.getenv("BITGET_API_SECRET"), os.getenv("BITGET_API_PASSPHRASE")
        if not key or not secret or not phrase: return self.waiting()
        info = await self._get(client, "/api/v3/account/info", key, secret, phrase, {})
        account = info.get("data")
        if not isinstance(account, dict): raise FeeDiscoveryFailure("MALFORMED_RESPONSE")
        _verify_bitget_uta_permissions(account); ref = _account_reference(key)
        settings = await self._get(client, "/api/v3/account/settings", key, secret, phrase, {})
        settings_row=settings.get("data")
        if not isinstance(settings_row,dict):raise FeeDiscoveryFailure("MALFORMED_RESPONSE")
        profiles = []
        for category, product in (("SPOT", "SPOT"), ("USDT-FUTURES", "PERP")):
            payload = await self._get(client, "/api/v3/account/fee-rate", key, secret, phrase, {"symbol": "BTCUSDT", "category": category})
            row = payload.get("data")
            if not isinstance(row, dict): raise FeeDiscoveryFailure("MALFORMED_RESPONSE")
            profiles.append(_profile("bitget", ref, str(settings_row.get("accountLevel", "UNVERIFIED")), product, "BTCUSDT",
                                     _number(row, "makerFeeRate", allow_negative=True), _number(row, "takerFeeRate"), row,
                                     account_mode=str(settings_row.get("accountMode","UNVERIFIED"))))
        return FeeDiscoveryResult("bitget", ACCOUNT_VERIFIED, tuple(profiles), VERIFIED_READ_ONLY)

    async def _get(self, client: httpx.AsyncClient, path: str, key: str, secret: str, phrase: str, params: dict) -> dict:
        timestamp = str(time.time_ns() // 1_000_000)
        query = _bitget_query_string(params)
        prehash = _bitget_get_prehash(timestamp, path, query)
        signature = _bitget_hmac_signature(secret, prehash)
        url = "https://api.bitget.com" + path + ("?" + query if query else "")
        response = await self.request(
            client,
            "GET",
            url,
            headers={
                "ACCESS-KEY": key,
                "ACCESS-SIGN": signature,
                "ACCESS-PASSPHRASE": phrase,
                "ACCESS-TIMESTAMP": timestamp,
                "Content-Type": "application/json",
                "locale": "en-US",
            },
        )
        try: data = response.json()
        except ValueError as exc: raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
        if not isinstance(data, dict):
            raise FeeDiscoveryFailure("MALFORMED_RESPONSE")
        if data.get("code") != "00000":
            provider_code = str(data.get("code", "UNKNOWN"))
            safe_code = "".join(character for character in provider_code if character.isalnum() or character in "_-")[:64]
            raise FeeDiscoveryFailure(f"BITGET_PROVIDER_{safe_code or 'UNKNOWN'}")
        return data


def _bitget_query_string(params: dict) -> str:
    """Canonical UTA query used verbatim for both signing and the request URL."""
    return urlencode([(key, value) for key, value in sorted(params.items()) if value is not None])


def _bitget_get_prehash(timestamp: str, request_path: str, query: str) -> str:
    return f"{timestamp}GET{request_path}" + (f"?{query}" if query else "")


def _bitget_hmac_signature(secret: str, prehash: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), prehash.encode("utf-8"), hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


class HyperliquidFeeDiscovery(BaseFeeDiscovery):
    exchange = "hyperliquid"

    async def discover(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        address = _env(
            "HYPERLIQUID_ACCOUNT_ADDRESS",
            "HYPERLIQUID_ADDRESS",
            "MONEY_ENGINE_HYPERLIQUID_ADDRESS",
            "Hyperliquid",
        )
        if not address: return self.waiting("public wallet address is not configured")
        if not address.startswith("0x") or len(address) != 42: raise FeeDiscoveryFailure("INVALID_PUBLIC_ADDRESS")
        response = await self.request(client, "POST", "https://api.hyperliquid.xyz/info", json={"type": "userFees", "user": address})
        try: data = response.json()
        except ValueError as exc: raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
        if not isinstance(data, dict): raise FeeDiscoveryFailure("MALFORMED_RESPONSE")
        discount = data.get("activeStakingDiscount") or {}
        referral=float(data["activeReferralDiscount"]) if data.get("activeReferralDiscount") not in (None,"") else None
        profiles = (
            _profile("hyperliquid", _account_reference(address, public=True), "ACCOUNT", "SPOT", "ACCOUNT_DEFAULT",
                     _number(data, "userSpotAddRate", allow_negative=True), _number(data, "userSpotCrossRate"), data,
                     discount_enabled=bool(discount), discount_asset="HYPE" if discount else None,
                     discount_rate=float(discount["discount"]) if discount.get("discount") not in (None, "") else None,
                     permission_status=PUBLIC_ADDRESS_NO_SECRET, account_mode="PUBLIC_ADDRESS",
                     referral_rebate=referral, fee_source=ACCOUNT_PUBLIC_ADDRESS_API,
                     discount_source=ACCOUNT_PUBLIC_ADDRESS_API, rebate_source=ACCOUNT_PUBLIC_ADDRESS_API,
                     details={"activeReferralDiscount":data.get("activeReferralDiscount"),"activeStakingDiscount":discount,
                              "dailyUserVlm":data.get("dailyUserVlm",[])}),
            _profile("hyperliquid", _account_reference(address, public=True), "ACCOUNT", "PERP", "ACCOUNT_DEFAULT",
                     _number(data, "userAddRate", allow_negative=True), _number(data, "userCrossRate"), data,
                     discount_enabled=bool(discount), discount_asset="HYPE" if discount else None,
                     discount_rate=float(discount["discount"]) if discount.get("discount") not in (None, "") else None,
                     permission_status=PUBLIC_ADDRESS_NO_SECRET, account_mode="PUBLIC_ADDRESS",
                     referral_rebate=referral, fee_source=ACCOUNT_PUBLIC_ADDRESS_API,
                     discount_source=ACCOUNT_PUBLIC_ADDRESS_API, rebate_source=ACCOUNT_PUBLIC_ADDRESS_API,
                     details={"activeReferralDiscount":data.get("activeReferralDiscount"),"activeStakingDiscount":discount,
                              "dailyUserVlm":data.get("dailyUserVlm",[])}),
        )
        return FeeDiscoveryResult("hyperliquid", ACCOUNT_VERIFIED, profiles, PUBLIC_ADDRESS_NO_SECRET,
                                  warning="public wallet lookup; no private key accepted")


class GateFeeDiscovery(BaseFeeDiscovery):
    exchange = "gate"

    async def discover(self, client: httpx.AsyncClient) -> FeeDiscoveryResult:
        key, secret = os.getenv("GATE_API_KEY"), os.getenv("GATE_API_SECRET")
        if not key or not secret: return self.waiting()
        keys = await self._get(client, "/account/main_keys", key, secret, {})
        _verify_gate_permissions(keys)
        account = await self._get(client, "/account/detail", key, secret, {})
        fees = await self._get(client, "/wallet/fee", key, secret, {"currency_pair": "BTC_USDT"})
        if not isinstance(account, dict) or not isinstance(fees, dict): raise FeeDiscoveryFailure("MALFORMED_RESPONSE")
        ref, tier = _account_reference(key), str(account.get("tier", "UNVERIFIED")); discount = bool(fees.get("gt_discount"))
        profiles = (
            _profile("gate", ref, tier, "SPOT", "BTC_USDT", _number(fees, "maker_fee", allow_negative=True),
                     _number(fees, "taker_fee"), fees, discount_enabled=discount, discount_asset="GT" if discount else None,
                     account_mode=str(account.get("key",{}).get("mode","UNVERIFIED")),discount_source=ACCOUNT_API,
                     details={"debit_fee":fees.get("debit_fee"),"gt_maker_fee":fees.get("gt_maker_fee"),"gt_taker_fee":fees.get("gt_taker_fee")}),
            _profile("gate", ref, tier, "PERP", "ACCOUNT_DEFAULT", _number(fees, "futures_maker_fee", allow_negative=True),
                     _number(fees, "futures_taker_fee"), fees, discount_enabled=discount, discount_asset="GT" if discount else None,
                     account_mode=str(account.get("key",{}).get("mode","UNVERIFIED")),discount_source=ACCOUNT_API),
            _profile("gate", ref, tier, "FUTURES", "ACCOUNT_DEFAULT", _number(fees, "delivery_maker_fee", allow_negative=True),
                     _number(fees, "delivery_taker_fee"), fees, discount_enabled=discount, discount_asset="GT" if discount else None,
                     account_mode=str(account.get("key",{}).get("mode","UNVERIFIED")),discount_source=ACCOUNT_API),
        )
        return FeeDiscoveryResult("gate", ACCOUNT_VERIFIED, profiles, VERIFIED_READ_ONLY)

    async def _get(self, client: httpx.AsyncClient, path: str, key: str, secret: str, params: dict) -> dict | list:
        query = urlencode(params); timestamp = str(int(time.time())); body_hash = hashlib.sha512(b"").hexdigest()
        signature = hmac.new(secret.encode(), f"GET\n/api/v4{path}\n{query}\n{body_hash}\n{timestamp}".encode(), hashlib.sha512).hexdigest()
        response = await self.request(client, "GET", "https://api.gateio.ws/api/v4" + path, params=params,
                                      headers={"KEY": key, "Timestamp": timestamp, "SIGN": signature,
                                               "Accept": "application/json", "Content-Type": "application/json"})
        try: data = response.json()
        except ValueError as exc: raise FeeDiscoveryFailure("MALFORMED_RESPONSE") from exc
        if not isinstance(data, (dict, list)): raise FeeDiscoveryFailure("MALFORMED_RESPONSE")
        return data


def _env(*names: str) -> str | None:
    return next((value for name in names if (value := os.getenv(name))), None)


def _safe_provider_code(response: httpx.Response) -> str | None:
    """Extract only a bounded provider code/label; never persist an error message."""
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    value = next((payload.get(name) for name in ("code", "retCode", "label")
                  if payload.get(name) not in (None, "")), None)
    if value is None:
        return None
    safe = "".join(character if character.isalnum() or character in "_-" else "_"
                   for character in str(value))[:64]
    return safe or None


def load_fee_environment(path: Path = Path(".env")) -> tuple[str, ...]:
    """Load only allowlisted fee variables into process memory; never returns their values."""
    aliases={
        "Bitget_API_KEY":"BITGET_API_KEY","Bitget_API_SECRET":"BITGET_API_SECRET",
        "Bitget_API_PASSPHRASE":"BITGET_API_PASSPHRASE","Gate_API_KEY":"GATE_API_KEY",
        "Gate_API_SECRET":"GATE_API_SECRET","Hyperliquid":"HYPERLIQUID_ADDRESS",
    }
    allowed={
        "BINANCE_API_KEY","BINANCE_API_SECRET","BINANCE_SPOT_REFERRAL_REBATE_RATE",
        "BYBIT_API_KEY","BYBIT_API_SECRET","OKX_API_KEY","OKX_API_SECRET","OKX_API_PASSPHRASE",
        "BITGET_API_KEY","BITGET_API_SECRET","BITGET_API_PASSPHRASE","GATE_API_KEY","GATE_API_SECRET",
        "HYPERLIQUID_ACCOUNT_ADDRESS", "HYPERLIQUID_ADDRESS",
    }
    loaded=[]
    if not path.exists():return ()
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        stripped=line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:continue
        name,value=stripped.split("=",1);name=aliases.get(name.strip(),name.strip());value=value.strip().strip("'\"")
        if name in allowed and value:
            os.environ.setdefault(name,value);loaded.append(name)
    return tuple(sorted(set(loaded)))


def _optional_rate(name: str) -> float | None:
    value = os.getenv(name)
    if value is None or not value.strip(): return None
    result = float(value)
    if not 0 <= result <= 1: raise FeeDiscoveryFailure("INVALID_MANUAL_RATE")
    return result


def _verify_binance_permissions(permissions: dict) -> str:
    dangerous = ("enableWithdrawals", "enableInternalTransfer", "permitsUniversalTransfer", "enableMargin", "enableFutures",
                 "enableVanillaOptions", "enableFixApiTrade", "enableSpotAndMarginTrading", "enablePortfolioMarginTrading")
    if any(bool(permissions.get(name)) for name in dangerous) or not permissions.get("enableReading"):
        raise DangerousApiPermissionError("dangerous Binance API permissions")
    return VERIFIED_READ_ONLY


def _verify_bybit_permissions(result: dict) -> str:
    # Bybit exposes the permission categories granted to the key even when the
    # key is read-only.  `readOnly` is the authoritative write-capability flag;
    # treating a non-empty category list as writable creates false failures.
    if result.get("readOnly") not in (1, "1", True):
        raise DangerousApiPermissionError("dangerous Bybit API permissions")
    return VERIFIED_READ_ONLY


def _verify_okx_permissions(raw: str) -> str:
    permissions = {item.strip().lower() for item in str(raw).split(",")}
    if "trade" in permissions or "withdraw" in permissions or not ({"read_only", "read"} & permissions):
        raise DangerousApiPermissionError("dangerous OKX API permissions")
    return VERIFIED_READ_ONLY


def _verify_bitget_permissions(authorities: list) -> str:
    write = {"coow", "cpow", "stow", "smow", "ttow", "wtow", "wwow", "chow", "p2p", "pllw", "taxw"}
    if not isinstance(authorities, list) or write.intersection(map(str, authorities)):
        raise DangerousApiPermissionError("dangerous or unverifiable Bitget API permissions")
    return VERIFIED_READ_ONLY


def _verify_bitget_uta_permissions(account: dict) -> str:
    permissions={str(item).lower() for item in account.get("permissions",[])}
    if str(account.get("permType","")).lower() != "read-only" or {"uta_trade","withdraw"}&permissions:
        raise DangerousApiPermissionError("dangerous Bitget UTA API permissions")
    if "uta_mgt" not in permissions:
        raise DangerousApiPermissionError("Bitget UTA management read permission is missing")
    return VERIFIED_READ_ONLY


def _verify_gate_permissions(payload: dict | list) -> str:
    rows = payload if isinstance(payload, list) else payload.get("data", [])
    if not isinstance(rows, list) or not rows:
        raise DangerousApiPermissionError("Gate API permissions are unverifiable")
    for row in rows:
        perms = row.get("perms", []) if isinstance(row, dict) else []
        if any(not bool(item.get("read_only")) for item in perms if isinstance(item, dict)):
            raise DangerousApiPermissionError("dangerous Gate API permissions")
    return VERIFIED_READ_ONLY
