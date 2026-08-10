from __future__ import annotations

from enum import StrEnum


class PositionState(StrEnum):
    DETECTED="DETECTED"; VALIDATED="VALIDATED"; ENTERING="ENTERING"; OPEN="OPEN"; EXIT_PENDING="EXIT_PENDING"; EXITING="EXITING"; CLOSED="CLOSED"; REJECTED="REJECTED"; FAILED="FAILED"


ALLOWED_TRANSITIONS = {
    PositionState.DETECTED: {PositionState.VALIDATED,PositionState.REJECTED},
    PositionState.VALIDATED: {PositionState.ENTERING,PositionState.REJECTED},
    PositionState.ENTERING: {PositionState.OPEN,PositionState.FAILED},
    PositionState.OPEN: {PositionState.EXIT_PENDING},
    PositionState.EXIT_PENDING: {PositionState.EXITING,PositionState.OPEN,PositionState.FAILED},
    PositionState.EXITING: {PositionState.CLOSED,PositionState.EXIT_PENDING,PositionState.FAILED},
    PositionState.CLOSED: set(), PositionState.REJECTED: set(), PositionState.FAILED: set(),
}


def validate_transition(old: PositionState, new: PositionState) -> None:
    if new not in ALLOWED_TRANSITIONS[old]: raise ValueError(f"invalid shadow transition {old} -> {new}")

