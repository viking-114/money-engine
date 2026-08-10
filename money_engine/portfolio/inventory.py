from __future__ import annotations
from dataclasses import dataclass

@dataclass(frozen=True)
class InventoryDrift:
    balances:dict[str,float];rebalance_required:bool;estimated_rebalance_cost:float;estimated_rebalance_delay_hours:float

def calculate_inventory_drift(positions:list[dict],threshold:float=1000,cost_pct:float=.05,delay_hours:float=1)->InventoryDrift:
    balances={}
    for p in positions:
        pnl=float(p.get("realized_net_pnl") or p.get("funding_pnl") or 0);balances[p["perp_exchange"]]=balances.get(p["perp_exchange"],0)+pnl;balances[p["spot_exchange"]]=balances.get(p["spot_exchange"],0)-pnl
    drift=max((abs(x) for x in balances.values()),default=0);return InventoryDrift(balances,drift>=threshold,drift*cost_pct/100,delay_hours if drift>=threshold else 0)
