from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class EconomicFeeRate:
    base_fee_rate_pct: float
    special_fee_rate_pct: float
    tax_fee_rate_pct: float
    bnb_discount_detected: bool | None
    bnb_discount_rate: float | None
    bnb_discount_multiplier: float | None
    charged_fee_rate_pct: float | None
    referral_rebate_rate: float | None
    referral_rebate_fee_pct: float | None
    other_rebate_rate: float | None
    other_rebate_fee_pct: float | None
    economic_effective_fee_rate_pct: float | None
    sources: dict[str, str]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class FeeLedgerBreakdown:
    notional: float
    gross_fee_paid: float
    bnb_discount: float
    referral_rebate: float
    other_rebate: float
    net_economic_fee: float

    def to_dict(self) -> dict:
        return asdict(self)


def calculate_spot_economic_fee(
    base_fee_rate_pct: float,
    special_fee_rate_pct: float,
    tax_fee_rate_pct: float,
    *,
    discount_enabled: bool,
    discount_multiplier: float | None,
    referral_rebate_rate: float | None,
    other_rebate_rate: float | None = None,
) -> EconomicFeeRate:
    if base_fee_rate_pct < 0 or special_fee_rate_pct < 0 or tax_fee_rate_pct < 0:
        raise ValueError("fee rates cannot be negative")
    if discount_multiplier is not None and not 0 <= discount_multiplier <= 1:
        raise ValueError("discount multiplier must be between zero and one")
    for value in (referral_rebate_rate, other_rebate_rate):
        if value is not None and not 0 <= value <= 1:
            raise ValueError("rebate rate must be between zero and one")
    multiplier = discount_multiplier if discount_enabled and discount_multiplier is not None else 1.0
    discounted_standard = base_fee_rate_pct * multiplier
    charged = discounted_standard + special_fee_rate_pct + tax_fee_rate_pct
    referral = discounted_standard * referral_rebate_rate if referral_rebate_rate is not None else None
    other = discounted_standard * other_rebate_rate if other_rebate_rate is not None else None
    effective = charged - (referral or 0.0) - (other or 0.0) if referral_rebate_rate is not None and other_rebate_rate is not None else charged - (referral or 0.0) if referral_rebate_rate is not None and other_rebate_rate is None else None
    return EconomicFeeRate(
        base_fee_rate_pct=base_fee_rate_pct,
        special_fee_rate_pct=special_fee_rate_pct,
        tax_fee_rate_pct=tax_fee_rate_pct,
        bnb_discount_detected=discount_enabled,
        bnb_discount_rate=(1.0 - multiplier) if discount_enabled else 0.0,
        bnb_discount_multiplier=multiplier,
        charged_fee_rate_pct=charged,
        referral_rebate_rate=referral_rebate_rate,
        referral_rebate_fee_pct=referral,
        other_rebate_rate=other_rebate_rate,
        other_rebate_fee_pct=other,
        economic_effective_fee_rate_pct=effective,
        sources={
            "base_fee_rate": "ACCOUNT_API",
            "special_fee_rate": "ACCOUNT_API",
            "tax_fee_rate": "ACCOUNT_API",
            "bnb_discount": "ACCOUNT_API",
            "referral_rebate": "USER_VERIFIED_CONFIG" if referral_rebate_rate is not None else "UNVERIFIED",
            "other_rebate": "USER_VERIFIED_CONFIG" if other_rebate_rate is not None else "UNVERIFIED",
            "economic_effective_fee_rate": "MIXED_ACCOUNT_API_USER_VERIFIED" if effective is not None else "UNVERIFIED",
        },
    )


def ledger_breakdown(notional: float, fee: EconomicFeeRate) -> FeeLedgerBreakdown:
    if notional < 0 or fee.charged_fee_rate_pct is None:
        raise ValueError("notional and charged fee must be known")
    undiscounted = fee.base_fee_rate_pct + fee.special_fee_rate_pct + fee.tax_fee_rate_pct
    gross = notional * fee.charged_fee_rate_pct / 100
    bnb_discount = notional * max(0.0, undiscounted - fee.charged_fee_rate_pct) / 100
    referral = notional * (fee.referral_rebate_fee_pct or 0.0) / 100
    other = notional * (fee.other_rebate_fee_pct or 0.0) / 100
    return FeeLedgerBreakdown(notional, gross, bnb_discount, referral, other, gross - referral - other)
