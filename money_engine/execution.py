from __future__ import annotations

from typing import Callable,Protocol,TypeVar

from money_engine.decision_engine import EntryDecision

T=TypeVar("T")


class LiveTradingDisabledError(RuntimeError):
    pass


class ExecutionAdapter(Protocol):
    def execute(self,decision:EntryDecision,handler:Callable[[],T]|None=None)->T:...


class ShadowExecution:
    """Last-layer adapter for local simulated fills only."""
    def execute(self,decision:EntryDecision,handler:Callable[[],T]|None=None)->T:
        if not decision.approved:raise RuntimeError("decision engine rejected shadow execution")
        if handler is None:raise ValueError("shadow execution requires a simulation handler")
        return handler()


class LiveExecution:
    """Safety boundary: live execution is deliberately unavailable."""
    def execute(self,*args,**kwargs):
        raise LiveTradingDisabledError("NO LIVE TRADING: Money Engine only supports shadow execution")
