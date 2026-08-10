from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Iterable


ACCOUNT_API = "ACCOUNT_API"
CALCULATED_FROM_ACCOUNT_API = "CALCULATED_FROM_ACCOUNT_API"
USER_VERIFIED_CONFIG = "USER_VERIFIED_CONFIG"
ACCOUNT_PUBLIC_ADDRESS_API = "ACCOUNT_PUBLIC_ADDRESS_API"
PUBLIC_DEFAULT = "PUBLIC_DEFAULT"
MANUAL_VERIFIED = "MANUAL_VERIFIED"
UNKNOWN = "UNKNOWN"
UNVERIFIED = "UNVERIFIED"
EXECUTABLE_FEE_SOURCES = frozenset({ACCOUNT_API, CALCULATED_FROM_ACCOUNT_API, USER_VERIFIED_CONFIG,
                                    ACCOUNT_PUBLIC_ADDRESS_API, MANUAL_VERIFIED})

ACCOUNT_VERIFIED = "ACCOUNT_VERIFIED"
PARTIALLY_VERIFIED = "PARTIALLY_VERIFIED"
UNSAFE_PERMISSION = "UNSAFE_PERMISSION"
API_ERROR = "API_ERROR"
WAITING_FOR_CREDENTIALS = "WAITING_FOR_CREDENTIALS"
FEE_DISCOVERY_FAILED = "FEE_DISCOVERY_FAILED"
FEE_UNKNOWN = "FEE_UNKNOWN"

VERIFIED_READ_ONLY = "VERIFIED_READ_ONLY"
PUBLIC_ADDRESS_NO_SECRET = "PUBLIC_ADDRESS_NO_SECRET"
UNVERIFIED_PERMISSION = "UNVERIFIED_PERMISSION"

PRODUCT_TYPES = frozenset({"SPOT", "PERP", "FUTURES"})


class FeeProfileError(ValueError):
    pass


class FeeUnavailableError(RuntimeError):
    pass


def raw_payload_hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class FeeProfile:
    exchange: str
    account_reference: str
    account_tier: str
    product_type: str
    symbol: str
    maker_fee_pct: float | None
    taker_fee_pct: float | None
    discount_enabled: bool | None
    discount_asset: str | None
    discount_rate_if_known: float | None
    fee_source: str
    verified_at: datetime
    valid_from: datetime
    raw_payload_hash: str
    stale: bool = False
    permission_status: str = UNVERIFIED_PERMISSION
    details: dict[str, Any] | None = None
    account_mode: str = "UNVERIFIED"
    base_maker_rate_pct: float | None = None
    base_taker_rate_pct: float | None = None
    charged_maker_rate_pct: float | None = None
    charged_taker_rate_pct: float | None = None
    referral_rebate_rate: float | None = None
    other_rebate_rate: float | None = None
    economic_effective_maker_rate_pct: float | None = None
    economic_effective_taker_rate_pct: float | None = None
    discount_source: str = UNVERIFIED
    rebate_source: str = UNVERIFIED
    verification_status: str = "UNVERIFIED"

    def __post_init__(self) -> None:
        if self.product_type not in PRODUCT_TYPES:
            raise FeeProfileError(f"unsupported product_type: {self.product_type}")
        if self.fee_source not in {ACCOUNT_API, CALCULATED_FROM_ACCOUNT_API, USER_VERIFIED_CONFIG,
                                   ACCOUNT_PUBLIC_ADDRESS_API, PUBLIC_DEFAULT, MANUAL_VERIFIED, UNKNOWN, UNVERIFIED}:
            raise FeeProfileError(f"unsupported fee_source: {self.fee_source}")
        rates = (
            ("maker_fee_pct", self.maker_fee_pct), ("taker_fee_pct", self.taker_fee_pct),
            ("base_maker_rate_pct", self.base_maker_rate_pct), ("base_taker_rate_pct", self.base_taker_rate_pct),
            ("charged_maker_rate_pct", self.charged_maker_rate_pct), ("charged_taker_rate_pct", self.charged_taker_rate_pct),
            ("economic_effective_maker_rate_pct", self.economic_effective_maker_rate_pct),
            ("economic_effective_taker_rate_pct", self.economic_effective_taker_rate_pct),
        )
        for name, value in rates:
            if value is not None and (not math.isfinite(value) or abs(value) > 5):
                raise FeeProfileError(f"unexpected {name}")
        if self.taker_fee_pct is not None and self.taker_fee_pct < 0:
            raise FeeProfileError("negative taker fee is not accepted without a dedicated reconciliation rule")
        if self.discount_rate_if_known is not None and not 0 <= self.discount_rate_if_known <= 1:
            raise FeeProfileError("discount rate must be between zero and one")
        if self.fee_source == UNKNOWN and (self.maker_fee_pct is not None or self.taker_fee_pct is not None):
            raise FeeProfileError("UNKNOWN fee source cannot carry a numeric fee")

    @property
    def executable(self) -> bool:
        return (
            self.fee_source in EXECUTABLE_FEE_SOURCES
            and self.maker_fee_pct is not None
            and self.taker_fee_pct is not None
            and not self.stale
        )

    @property
    def venue(self) -> str:
        return self.exchange

    @property
    def account_id_masked(self) -> str:
        if self.account_reference.startswith("0x") and len(self.account_reference) > 10:
            return self.account_reference[:6] + "..." + self.account_reference[-4:]
        return self.account_reference

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["verified_at"] = self.verified_at.astimezone(UTC).isoformat()
        result["valid_from"] = self.valid_from.astimezone(UTC).isoformat()
        result["executable"] = self.executable
        return result


@dataclass(frozen=True)
class FeeDiscoveryResult:
    exchange: str
    status: str
    profiles: tuple[FeeProfile, ...]
    permission_status: str = UNVERIFIED_PERMISSION
    error_code: str | None = None
    warning: str | None = None

    @property
    def snapshots(self) -> tuple["FeeSnapshot", ...]:
        return tuple(FeeSnapshot.from_profile(profile) for profile in self.profiles if profile.maker_fee_pct is not None and profile.taker_fee_pct is not None)

    @property
    def permission_verified(self) -> bool:
        return self.permission_status in (VERIFIED_READ_ONLY, PUBLIC_ADDRESS_NO_SECRET)

    def to_dict(self) -> dict[str, Any]:
        return {
            "exchange": self.exchange,
            "status": self.status,
            "profiles": [profile.to_dict() for profile in self.profiles],
            "permission_status": self.permission_status,
            "permission_verified": self.permission_verified,
            "error_code": self.error_code,
            "warning": self.warning,
        }


@dataclass(frozen=True)
class FeeSnapshot:
    """Compatibility projection used by existing burn-in storage and economics code."""

    exchange: str
    market_type: str
    symbol_or_category: str
    maker_fee_pct: float
    taker_fee_pct: float
    fee_source: str
    retrieved_at: datetime
    permission_status: str = UNVERIFIED_PERMISSION
    fee_details: dict[str, Any] | None = None

    @classmethod
    def from_profile(cls, profile: FeeProfile) -> "FeeSnapshot":
        if profile.maker_fee_pct is None or profile.taker_fee_pct is None:
            raise FeeUnavailableError("unknown profile cannot be projected to a numeric snapshot")
        market_type = {"SPOT": "spot", "PERP": "perp", "FUTURES": "futures"}[profile.product_type]
        details = {
            "account_reference": profile.account_reference,
            "account_tier": profile.account_tier,
            "discount_enabled": profile.discount_enabled,
            "discount_asset": profile.discount_asset,
            "discount_rate_if_known": profile.discount_rate_if_known,
            "valid_from": profile.valid_from.astimezone(UTC).isoformat(),
            "raw_payload_hash": profile.raw_payload_hash,
            "stale": profile.stale,
            "account_mode": profile.account_mode,
            "base_maker_rate_pct": profile.base_maker_rate_pct,
            "base_taker_rate_pct": profile.base_taker_rate_pct,
            "charged_maker_rate_pct": profile.charged_maker_rate_pct,
            "charged_taker_rate_pct": profile.charged_taker_rate_pct,
            "referral_rebate_rate": profile.referral_rebate_rate,
            "other_rebate_rate": profile.other_rebate_rate,
            "economic_effective_maker_rate_pct": profile.economic_effective_maker_rate_pct,
            "economic_effective_taker_rate_pct": profile.economic_effective_taker_rate_pct,
            "discount_source": profile.discount_source,
            "rebate_source": profile.rebate_source,
            "verification_status": profile.verification_status,
            **(profile.details or {}),
        }
        return cls(profile.exchange, market_type, profile.symbol, profile.maker_fee_pct, profile.taker_fee_pct,
                   profile.fee_source, profile.verified_at, profile.permission_status, details)

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["retrieved_at"] = self.retrieved_at.isoformat()
        return result


def select_executable_fee(
    profiles: Iterable[FeeProfile], exchange: str, product_type: str, symbol: str,
    *, max_age_hours: float = 24, now: datetime | None = None,
) -> FeeProfile:
    candidates = [
        profile for profile in profiles
        if profile.exchange == exchange and profile.product_type == product_type and profile.symbol in (symbol, "ACCOUNT_DEFAULT")
    ]
    candidates.sort(key=lambda profile: (profile.symbol == symbol, profile.verified_at), reverse=True)
    if not candidates:
        raise FeeUnavailableError("FEE_UNKNOWN")
    selected = candidates[0]
    expired = (now or datetime.now(UTC)) - selected.verified_at > timedelta(hours=max_age_hours)
    if not selected.executable or expired:
        reason = "STALE_FEE" if selected.stale or expired else "FEE_NOT_ACCOUNT_VERIFIED"
        raise FeeUnavailableError(reason)
    return selected


def build_account_fee_snapshot_v1(results: Iterable[FeeDiscoveryResult]) -> dict[str, Any]:
    venues = []
    for result in sorted(results, key=lambda item: item.exchange):
        profiles = []
        for profile in sorted(result.profiles, key=lambda item: (item.product_type, item.symbol)):
            row = profile.to_dict()
            row["account_reference"] = profile.account_id_masked
            profiles.append(row)
        venues.append({"venue": result.exchange, "status": result.status,
                       "permission_status": result.permission_status, "error_code": result.error_code,
                       "profiles": profiles})
    payload = {"schema": "ACCOUNT_FEE_SNAPSHOT_V1", "venues": venues}
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return {**payload, "fee_snapshot_hash": hashlib.sha256(serialized.encode()).hexdigest()}
