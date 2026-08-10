from __future__ import annotations

from dataclasses import dataclass

ALIASES = {"XBT": "BTC"}
MULTIPLIERS = {"1000SHIB": ("SHIB", 1000.0), "1000PEPE": ("PEPE", 1000.0)}


@dataclass(frozen=True)
class MappingResult:
    canonical_base: str
    multiplier: float
    confident: bool
    reason: str


def map_contract(base: str, explicit_multiplier: float | None = None) -> MappingResult:
    raw = base.upper()
    if raw in ALIASES: return MappingResult(ALIASES[raw], explicit_multiplier or 1.0, True, "known alias")
    if raw in MULTIPLIERS:
        canonical, known = MULTIPLIERS[raw]
        if explicit_multiplier is not None and explicit_multiplier != known: return MappingResult(canonical, explicit_multiplier, False, "contract multiplier conflict")
        return MappingResult(canonical, known, True, "known multiplier contract")
    if raw.startswith("1000") and len(raw) > 4: return MappingResult(raw[4:], explicit_multiplier or 1000.0, False, "unregistered multiplier contract")
    return MappingResult(raw, explicit_multiplier or 1.0, True, "direct mapping")

