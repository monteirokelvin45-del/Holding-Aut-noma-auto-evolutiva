"""Runtime do cluster Automaton Cloud - composição dos módulos 1-3.

Centraliza a construção (com injeção de dependências para testes) do
GovernanceState, ResourceMonitor, CloudComputeGrid, CloudStorageVault e
TunnelManager usados pela API FastAPI, pelo worker do GitHub Actions e pelo APK.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from backend.cloud.compute_grid import CloudComputeGrid, GitHubActionsDispatcher, ResourceMonitor
from backend.cloud.cost_guard import CostGuard
from backend.cloud.health_monitor import HealthMonitor, MonitorTarget
from backend.cloud.notifier import ConsoleChannel, FileSpoolChannel, Notifier
from backend.cloud.storage_vault import CloudStorageVault
from backend.cloud.tunnel_manager import TunnelManager
from backend.cloud.workflow_engine import WorkflowEngine
from backend.core.governance import GovernanceState

__all__ = ["CloudRuntime"]


@dataclass
class CloudRuntime:
    """Agrega os subsistemas da Automaton Cloud num único ponto de acesso."""

    root_dir: Path
    governance: GovernanceState
    monitor: ResourceMonitor
    grid: CloudComputeGrid
    vault: CloudStorageVault
    tunnel: TunnelManager
    health: Optional[HealthMonitor] = None
    costs: Optional[CostGuard] = None
    notifier: Optional[Notifier] = None
    workflows: Optional[WorkflowEngine] = None

    @classmethod
    def build(
        cls,
        root_dir: str | Path | None = None,
        governance: Optional[GovernanceState] = None,
        monitor: Optional[ResourceMonitor] = None,
        grid: Optional[CloudComputeGrid] = None,
        vault: Optional[CloudStorageVault] = None,
        tunnel: Optional[TunnelManager] = None,
    ) -> "CloudRuntime":
        """Monta o runtime completo; qualquer subsistema pode ser injetado."""
        root = Path(root_dir) if root_dir else Path(os.environ.get("AUTOMATON_ROOT", "."))
        root.mkdir(parents=True, exist_ok=True)

        gov = governance or GovernanceState()
        mon = monitor or ResourceMonitor()

        if grid is None:
            dispatcher = GitHubActionsDispatcher(
                token=os.environ.get("AUTOMATON_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN"),
                owner=os.environ.get("AUTOMATON_GITHUB_OWNER"),
                repo=os.environ.get("AUTOMATON_GITHUB_REPO"),
            )
            grid = CloudComputeGrid(monitor=mon, dispatcher=dispatcher, governance=gov)

        if vault is None:
            vault = CloudStorageVault.build_default(
                root_dir=root,
                ledger_path=root / "ledger.json",
            )

        if tunnel is None:
            tunnel = TunnelManager(
                local_url=f"http://127.0.0.1:{os.environ.get('AUTOMATON_PORT', '8000')}",
                registry_path=root / "storage" / "tunnel_registry.json",
            )

        costs = CostGuard(state_path=root / "storage" / "cost_guard_state.json")
        if grid.cost_guard is None:
            grid.cost_guard = costs

        notifier = Notifier(
            channels=[ConsoleChannel()],
            spool=FileSpoolChannel(root / "storage" / "notifications"),
        )

        health = HealthMonitor(
            history_path=root / "state" / "health" / "history.json",
            targets=[
                MonitorTarget(
                    id="local-api",
                    kind="local_port",
                    address="127.0.0.1:8000",
                    timeout=2.0,
                ),
                MonitorTarget(
                    id="github-api",
                    kind="http",
                    address="https://api.github.com/rate_limit",
                    timeout=5.0,
                ),
            ],
        )

        workflows = WorkflowEngine(grid=grid, notifier=notifier)

        return cls(
            root_dir=root,
            governance=gov,
            monitor=mon,
            grid=grid,
            vault=vault,
            tunnel=tunnel,
            health=health,
            costs=costs,
            notifier=notifier,
            workflows=workflows,
        )

    def full_status(self) -> Dict[str, Any]:
        """Telemetria agregada dos subsistemas da Automaton Cloud."""
        return {
            "grid": self.grid.telemetry(),
            "vault": self.vault.status(),
            "tunnel": self.tunnel.status(),
            "costs": self.costs.status() if self.costs else None,
            "monitor": self.health.status_page() if self.health else None,
        }
