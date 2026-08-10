from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from money_engine.account_fees import (
    ACCOUNT_API,
    ACCOUNT_PUBLIC_ADDRESS_API,
    API_ERROR,
    FEE_DISCOVERY_FAILED,
    MANUAL_VERIFIED,
    PUBLIC_DEFAULT,
    UNKNOWN,
    WAITING_FOR_CREDENTIALS,
    AccountFeeDiscovery,
    FeeProfile,
    FeeUnavailableError,
    FinancialWriteBlockedError,
    FinancialWriteGuard,
    HyperliquidFeeDiscovery,
    mark_stale,
    build_account_fee_snapshot_v1,
    load_fee_environment,
    select_executable_fee,
)
from money_engine.account_fees.adapters import (
    BaseFeeDiscovery,
    BybitFeeDiscovery,
    BitgetFeeDiscovery,
    FeeDiscoveryFailure,
    _bitget_get_prehash,
    _bitget_hmac_signature,
    _bitget_query_string,
    _bybit_credential_kind,
    _bybit_hmac_signature,
    _bybit_query_string,
    _bybit_signing_payload,
    _number,
)
from money_engine.account_fees.models import raw_payload_hash
from money_engine.config import load_settings
from money_engine.storage import Repository


NOW = datetime.now(UTC)


def profile(*, source=ACCOUNT_API, product="SPOT", symbol="ACCOUNT_DEFAULT", maker=.01, taker=.02,
            stale=False, discount_enabled=None, discount_asset=None, discount_rate=None) -> FeeProfile:
    return FeeProfile("venue", "credential:abc", "VIP_1", product, symbol, maker, taker,
                      discount_enabled, discount_asset, discount_rate, source, NOW, NOW,
                      raw_payload_hash({"maker": maker, "taker": taker}), stale)


def test_maker_taker_and_spot_perp_are_separate() -> None:
    spot=profile(product="SPOT",maker=.01,taker=.02);perp=profile(product="PERP",maker=-.005,taker=.04)
    assert spot.maker_fee_pct != spot.taker_fee_pct
    assert perp.maker_fee_pct == -.005 and perp.taker_fee_pct == .04
    assert spot.product_type == "SPOT" and perp.product_type == "PERP"


def test_symbol_specific_override_wins_over_account_default() -> None:
    default=profile(symbol="ACCOUNT_DEFAULT",maker=.1,taker=.1)
    special=profile(symbol="ZEROUSDT",maker=0,taker=0)
    selected=select_executable_fee((default,special),"venue","SPOT","ZEROUSDT")
    assert selected.symbol == "ZEROUSDT" and selected.maker_fee_pct == 0 and selected.taker_fee_pct == 0


def test_public_default_and_unknown_are_never_executable() -> None:
    with pytest.raises(FeeUnavailableError,match="FEE_NOT_ACCOUNT_VERIFIED"):
        select_executable_fee((profile(source=PUBLIC_DEFAULT),),"venue","SPOT","BTCUSDT")
    unknown=profile(source=UNKNOWN,maker=None,taker=None)
    assert not unknown.executable
    with pytest.raises(FeeUnavailableError):select_executable_fee((unknown,),"venue","SPOT","BTCUSDT")


def test_manual_verified_is_executable() -> None:
    selected=select_executable_fee((profile(source=MANUAL_VERIFIED),),"venue","SPOT","BTCUSDT")
    assert selected.executable


def test_stale_fee_is_blocked() -> None:
    old=FeeProfile("venue","credential:abc","VIP_1","SPOT","ACCOUNT_DEFAULT",.01,.02,None,None,None,
                   ACCOUNT_API,NOW-timedelta(hours=25),NOW-timedelta(hours=25),raw_payload_hash({"x":1}))
    stale=mark_stale(old,24,NOW)
    assert stale.stale
    with pytest.raises(FeeUnavailableError,match="STALE_FEE"):
        select_executable_fee((stale,),"venue","SPOT","BTCUSDT")


def test_negative_maker_rebate_and_zero_fee_pair_are_valid() -> None:
    assert profile(maker=-.001).executable
    assert profile(symbol="SPECIAL",maker=0,taker=0).executable


def test_discount_metadata_is_preserved() -> None:
    item=profile(discount_enabled=True,discount_asset="BNB",discount_rate=.25)
    assert item.discount_enabled and item.discount_asset == "BNB" and item.discount_rate_if_known == .25


class DummyDiscovery(BaseFeeDiscovery):
    exchange="dummy"
    async def discover(self,client):raise NotImplementedError


@pytest.mark.asyncio
@pytest.mark.parametrize("status,code",[(401,"INVALID_CREDENTIAL"),(403,"INVALID_CREDENTIAL"),(429,"RATE_LIMITED")])
async def test_http_failures_are_classified_without_defaults(status: int, code: str) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request:httpx.Response(status,request=request))) as client:
        with pytest.raises(FeeDiscoveryFailure,match=code):
            await DummyDiscovery().request(client,"GET","https://example.test/account")


@pytest.mark.asyncio
async def test_timeout_is_classified_without_defaults() -> None:
    def timeout(request):raise httpx.ReadTimeout("timeout",request=request)
    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
        with pytest.raises(FeeDiscoveryFailure,match="TIMEOUT"):
            await DummyDiscovery().request(client,"GET","https://example.test/account")


@pytest.mark.asyncio
async def test_provider_error_code_is_preserved_without_message() -> None:
    response = lambda request: httpx.Response(
        400, request=request, json={"code": "40017", "msg": "sensitive provider message"}
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        with pytest.raises(FeeDiscoveryFailure, match="HTTP_400_PROVIDER_40017") as caught:
            await DummyDiscovery().request(client, "GET", "https://example.test/account")
    assert "sensitive provider message" not in str(caught.value)


def test_missing_and_malformed_fee_fields_fail_closed() -> None:
    with pytest.raises(FeeDiscoveryFailure,match="MISSING_FIELD"):_number({},"maker")
    with pytest.raises(FeeDiscoveryFailure,match="MALFORMED_RESPONSE"):_number({"maker":"not-a-number"},"maker")
    with pytest.raises(FeeDiscoveryFailure,match="UNEXPECTED_FEE"):_number({"maker":"9"},"maker")


def test_bybit_official_get_example_signing_payload_fixture() -> None:
    timestamp = "1658384314791"
    api_key = "XXXXXXXXXX"
    recv_window = "5000"
    query = "category=option&symbol=BTC-29JUL22-25000-C"
    assert _bybit_signing_payload(timestamp, api_key, recv_window, query) == (
        "1658384314791XXXXXXXXXX5000category=option&symbol=BTC-29JUL22-25000-C"
    )


def test_bybit_hmac_signature_is_deterministic_lowercase_hex() -> None:
    signature = _bybit_hmac_signature(
        "1658384314791",
        "XXXXXXXXXX",
        "5000",
        "category=option&symbol=BTC-29JUL22-25000-C",
        "XXXXXXXXXX",
    )
    assert signature == "c00720f96c5934ca7057ac28ae65b823f83b8b67a8fe784e7795ca0fa3c148ec"
    assert len(signature) == 64 and signature == signature.lower()


@pytest.mark.asyncio
async def test_bybit_signed_query_exactly_matches_request_and_get_has_no_body(monkeypatch) -> None:
    monkeypatch.setattr("money_engine.account_fees.adapters.time.time_ns", lambda: 1_658_384_314_791_000_000)
    expected_query = "category=linear&symbol=BTCUSDT"
    assert _bybit_query_string({"symbol": "BTCUSDT", "category": "linear"}) == expected_query

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.bybit.com"
        assert request.url.query.decode() == expected_query
        assert request.content == b""
        assert request.headers["X-BAPI-SIGN"] == _bybit_hmac_signature(
            "1658384314791", "fixture-key", "5000", expected_query, "fixture-secret"
        )
        assert request.headers["X-BAPI-SIGN-TYPE"] == "2"
        return httpx.Response(200, request=request, json={"retCode": 0, "result": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await BybitFeeDiscovery()._get(
            client,
            "/v5/account/fee-rate",
            "fixture-key",
            "fixture-secret",
            {"symbol": "BTCUSDT", "category": "linear"},
        )
    assert result["retCode"] == 0


def test_bybit_rsa_material_is_not_misclassified_as_hmac() -> None:
    assert _bybit_credential_kind("ordinary-system-generated-secret") == "HMAC"
    assert _bybit_credential_kind("-----BEGIN PRIVATE KEY-----\nredacted") == "RSA"


def test_bitget_official_uta_fee_rate_prehash_fixture() -> None:
    query = _bitget_query_string({"symbol": "BTCUSDT", "category": "SPOT"})
    assert query == "category=SPOT&symbol=BTCUSDT"
    assert _bitget_get_prehash("16273667805456", "/api/v3/account/fee-rate", query) == (
        "16273667805456GET/api/v3/account/fee-rate?category=SPOT&symbol=BTCUSDT"
    )


def test_bitget_hmac_signature_is_deterministic_base64() -> None:
    prehash = "16273667805456GET/api/v3/account/fee-rate?category=SPOT&symbol=BTCUSDT"
    signature = _bitget_hmac_signature("fixture-secret", prehash)
    assert signature == "YU1OmY6drj72eOPHXQKXFXphsmLgHwP0AquCxciAZgU="
    assert len(base64.b64decode(signature, validate=True)) == 32


@pytest.mark.asyncio
async def test_bitget_signed_query_exactly_matches_request_and_get_has_no_body(monkeypatch) -> None:
    monkeypatch.setattr("money_engine.account_fees.adapters.time.time_ns", lambda: 1_627_366_780_545_600_000)
    expected_query = "category=SPOT&symbol=BTCUSDT"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.bitget.com"
        assert request.url.query.decode() == expected_query
        assert request.content == b""
        prehash = _bitget_get_prehash("1627366780545", "/api/v3/account/fee-rate", expected_query)
        assert request.headers["ACCESS-SIGN"] == _bitget_hmac_signature("fixture-secret", prehash)
        assert request.headers["locale"] == "en-US"
        return httpx.Response(200, request=request, json={"code": "00000", "data": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await BitgetFeeDiscovery()._get(
            client,
            "/api/v3/account/fee-rate",
            "fixture-key",
            "fixture-secret",
            "fixture-passphrase",
            {"symbol": "BTCUSDT", "category": "SPOT"},
        )
    assert result["code"] == "00000"


@pytest.mark.asyncio
async def test_bitget_provider_signature_code_is_preserved(monkeypatch) -> None:
    monkeypatch.setattr("money_engine.account_fees.adapters.time.time_ns", lambda: 1_627_366_780_545_000_000)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, request=request, json={"code": "40009", "msg": "signature error"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(FeeDiscoveryFailure, match="BITGET_PROVIDER_40009"):
            await BitgetFeeDiscovery()._get(
                client, "/api/v3/account/info", "fixture-key", "fixture-secret", "fixture-passphrase", {}
            )


@pytest.mark.asyncio
async def test_hyperliquid_public_wallet_fee_lookup_needs_no_secret(monkeypatch) -> None:
    address="0x"+"1"*40;monkeypatch.setenv("HYPERLIQUID_ADDRESS",address)
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and request.url.path == "/info"
        assert json.loads(request.content) == {"type":"userFees","user":address}
        assert not any("key" in name.lower() or "sign" in name.lower() for name in request.headers)
        return httpx.Response(200,request=request,json={"userSpotAddRate":"0.0001","userSpotCrossRate":"0.0002",
            "userAddRate":"-0.00001","userCrossRate":"0.0003","activeStakingDiscount":{"discount":"0.20"}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result=await HyperliquidFeeDiscovery().discover(client)
    assert result.status == "ACCOUNT_VERIFIED" and len(result.profiles) == 2
    assert result.profiles[0].account_reference == address and result.profiles[1].maker_fee_pct < 0


def test_financial_write_guard_allows_only_hyperliquid_user_fees_post() -> None:
    FinancialWriteGuard.validate("GET","https://api.exchange.test/account/fees")
    FinancialWriteGuard.validate("POST","https://api.hyperliquid.xyz/info",json_body={"type":"userFees","user":"0xabc"})
    for url in ("https://api.exchange.test/order","https://api.exchange.test/withdraw","https://api.exchange.test/transfer"):
        with pytest.raises(FinancialWriteBlockedError):FinancialWriteGuard.validate("POST",url,json_body={})


@pytest.mark.asyncio
async def test_orchestrator_converts_failure_to_auditable_non_numeric_result() -> None:
    class Broken:
        exchange="broken"
        async def discover(self,client):raise FeeDiscoveryFailure("RATE_LIMITED")
    discovery=AccountFeeDiscovery(load_settings(),adapters=(Broken(),))
    async with httpx.AsyncClient() as client:
        result=await discovery._discover_one(Broken(),client)
    assert result.status == API_ERROR and result.error_code == "RATE_LIMITED" and not result.profiles


def test_missing_credentials_reports_waiting(monkeypatch) -> None:
    monkeypatch.delenv("HYPERLIQUID_ADDRESS",raising=False);monkeypatch.delenv("MONEY_ENGINE_HYPERLIQUID_ADDRESS",raising=False)
    assert HyperliquidFeeDiscovery().waiting().status == WAITING_FOR_CREDENTIALS


def test_fee_profiles_and_separate_audit_are_persisted(tmp_path) -> None:
    from money_engine.account_fees.models import FeeDiscoveryResult
    item=profile();result=FeeDiscoveryResult("venue","ACCOUNT_VERIFIED",(item,),"VERIFIED_READ_ONLY")
    repo=Repository(tmp_path/"fees.db");repo.save_fee_discovery_run("run-1",[result])
    row=repo.latest_account_fee_profiles()[0];audit=repo.fee_discovery_audit("run-1")[0]
    assert row["maker_fee_pct"] == .01 and row["taker_fee_pct"] == .02
    assert row["raw_payload_hash"] == item.raw_payload_hash and audit["profile_count"] == 1
    assert "secret" not in str(row).lower()


def test_snapshot_v1_hash_is_deterministic_and_account_reference_is_masked() -> None:
    from money_engine.account_fees.models import FeeDiscoveryResult
    public=FeeProfile("hyperliquid","0x"+"1"*40,"ACCOUNT","PERP","ACCOUNT_DEFAULT",.01,.02,
                      None,None,None,ACCOUNT_PUBLIC_ADDRESS_API,NOW,NOW,raw_payload_hash({"fee":1}),
                      account_mode="PUBLIC_ADDRESS",base_maker_rate_pct=.01,base_taker_rate_pct=.02,
                      charged_maker_rate_pct=.01,charged_taker_rate_pct=.02,
                      economic_effective_maker_rate_pct=.01,economic_effective_taker_rate_pct=.02,
                      verification_status="ACCOUNT_VERIFIED")
    result=FeeDiscoveryResult("hyperliquid","ACCOUNT_VERIFIED",(public,),"PUBLIC_ADDRESS_NO_SECRET")
    first=build_account_fee_snapshot_v1((result,));second=build_account_fee_snapshot_v1((result,))
    assert first["fee_snapshot_hash"] == second["fee_snapshot_hash"]
    assert first["venues"][0]["profiles"][0]["account_reference"] == "0x1111...1111"


def test_fee_environment_aliases_are_normalized_without_returning_values(tmp_path,monkeypatch) -> None:
    for name in ("BITGET_API_KEY","GATE_API_SECRET","HYPERLIQUID_ADDRESS"):monkeypatch.delenv(name,raising=False)
    env=tmp_path/".env";env.write_text("Bitget_API_KEY=value-one\nGate_API_SECRET=value-two\nHyperliquid=0x"+"1"*40+"\n",encoding="utf-8")
    loaded=load_fee_environment(env)
    assert set(loaded)=={"BITGET_API_KEY","GATE_API_SECRET","HYPERLIQUID_ADDRESS"}
    assert "value-one" not in str(loaded) and "value-two" not in str(loaded)


def test_hyperliquid_account_address_name_is_supported(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("HYPERLIQUID_ACCOUNT_ADDRESS", raising=False)
    env = tmp_path / ".env"
    env.write_text("HYPERLIQUID_ACCOUNT_ADDRESS=0x" + "1" * 40 + "\n", encoding="utf-8")
    loaded = load_fee_environment(env)
    assert loaded == ("HYPERLIQUID_ACCOUNT_ADDRESS",)
