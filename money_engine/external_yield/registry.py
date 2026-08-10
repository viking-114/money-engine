from __future__ import annotations

from dataclasses import asdict,dataclass
from datetime import datetime


@dataclass(frozen=True)
class ExternalYieldBenchmark:
    name:str
    current_yield:float
    yield_type:str
    available_for_new_capital:bool
    retrieved_at:datetime
    source:str
    confidence:float

    def __post_init__(self)->None:
        if self.current_yield<0:raise ValueError("external yield cannot be negative")
        if not 0<=self.confidence<=1:raise ValueError("confidence must be between 0 and 1")

    def to_dict(self)->dict:
        value=asdict(self);value["retrieved_at"]=self.retrieved_at.isoformat();return value


class ExternalYieldRegistry:
    def __init__(self,benchmarks:list[ExternalYieldBenchmark]|tuple[ExternalYieldBenchmark,...])->None:
        self.benchmarks=tuple(benchmarks)

    def best_available(self)->ExternalYieldBenchmark:
        latest={}
        for item in sorted(self.benchmarks,key=lambda x:x.retrieved_at):latest[item.name]=item
        available=[x for x in latest.values() if x.available_for_new_capital]
        if not available:raise RuntimeError("no external yield product is available for new capital")
        return max(available,key=lambda x:(x.current_yield,x.confidence,x.retrieved_at))


def activation_status(survival_adjusted_apr:float|None,best_external_yield:float,economic_qualified:bool)->str:
    if survival_adjusted_apr is None or survival_adjusted_apr<=best_external_yield:return "BELOW_ALTERNATIVE"
    if economic_qualified:return "ACTIVATION_CANDIDATE"
    return "STANDBY"
