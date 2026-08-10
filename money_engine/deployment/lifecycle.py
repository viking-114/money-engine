from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC,datetime
from enum import StrEnum


class DeploymentState(StrEnum):
    SHADOW_ONLY="SHADOW_ONLY"
    SHADOW_VALIDATED="SHADOW_VALIDATED"
    LIVE_CANARY="LIVE_CANARY"
    LIVE_PILOT="LIVE_PILOT"
    STANDBY_READY="STANDBY_READY"
    ACTIVE="ACTIVE"
    SUSPENDED="SUSPENDED"


@dataclass(frozen=True)
class ManualApproval:
    approved_by:str
    reason:str
    approval_reference:str


class DeploymentStateManager:
    _TRANSITIONS={
        DeploymentState.SHADOW_ONLY:{DeploymentState.SHADOW_VALIDATED,DeploymentState.SUSPENDED},
        DeploymentState.SHADOW_VALIDATED:{DeploymentState.LIVE_CANARY,DeploymentState.SUSPENDED},
        DeploymentState.LIVE_CANARY:{DeploymentState.LIVE_PILOT,DeploymentState.SUSPENDED},
        DeploymentState.LIVE_PILOT:{DeploymentState.STANDBY_READY,DeploymentState.SUSPENDED},
        DeploymentState.STANDBY_READY:{DeploymentState.ACTIVE,DeploymentState.SUSPENDED},
        DeploymentState.ACTIVE:{DeploymentState.STANDBY_READY,DeploymentState.SUSPENDED},
        DeploymentState.SUSPENDED:{DeploymentState.SHADOW_ONLY},
    }
    _LIVE_STATES={DeploymentState.LIVE_CANARY,DeploymentState.LIVE_PILOT,DeploymentState.STANDBY_READY,DeploymentState.ACTIVE}

    def __init__(self,repository,*,live_execution_enabled:bool=False)->None:
        self.repo=repository;self.live_execution_enabled=live_execution_enabled;self.repo.initialize();self._ensure_default()

    def current(self)->DeploymentState:
        row=self.repo.latest_deployment_state();return DeploymentState(row["to_state"])

    def transition(self,expected_current:DeploymentState,target:DeploymentState,approval:ManualApproval)->DeploymentState:
        current=self.current()
        if current!=expected_current:raise RuntimeError(f"deployment state changed: expected {expected_current}, found {current}")
        if not all((approval.approved_by.strip(),approval.reason.strip(),approval.approval_reference.strip())):raise ValueError("manual approval identity, reason, and reference are required")
        if target not in self._TRANSITIONS[current]:raise RuntimeError(f"transition {current}->{target} is not allowed")
        if target in self._LIVE_STATES and not self.live_execution_enabled:raise RuntimeError("fail closed: live execution is disabled in this build")
        self.repo.add_deployment_state_event(current.value,target.value,datetime.now(UTC),approval.approved_by,approval.reason,approval.approval_reference,"MANUAL_APPROVAL")
        return target

    def _ensure_default(self)->None:
        if self.repo.latest_deployment_state() is None:
            self.repo.add_deployment_state_event(None,DeploymentState.SHADOW_ONLY.value,datetime.now(UTC),"SYSTEM","fail-closed initial deployment state","INITIAL_STATE","SYSTEM_BOOTSTRAP")
