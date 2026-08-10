from __future__ import annotations

from dataclasses import asdict,dataclass


@dataclass(frozen=True)
class PredictedExecution:
    fill:float
    fee:float
    slippage:float
    funding:float
    pnl:float


@dataclass(frozen=True)
class ActualExecution:
    fill:float
    fee:float
    slippage:float
    funding:float
    pnl:float


@dataclass(frozen=True)
class ExecutionReconciliation:
    reconciliation_id:str
    shadow_position_id:str
    canary_trade_id:str
    predicted:PredictedExecution
    actual:ActualExecution
    fill_error:float
    fee_error:float
    slippage_error:float
    funding_error:float
    pnl_error:float

    def to_dict(self)->dict:return asdict(self)


def reconcile_execution(reconciliation_id:str,shadow_position_id:str,canary_trade_id:str,predicted:PredictedExecution,actual:ActualExecution)->ExecutionReconciliation:
    return ExecutionReconciliation(reconciliation_id,shadow_position_id,canary_trade_id,predicted,actual,
        actual.fill-predicted.fill,actual.fee-predicted.fee,actual.slippage-predicted.slippage,
        actual.funding-predicted.funding,actual.pnl-predicted.pnl)
