"""Runtime da Automaton Cloud - montagem enxuta dos módulos escolhidos.

Leva 5 dos 9 módulos, conforme a auditoria:
* compute_grid     - roteamento local/nuvem (com Cost Guard como portão);
* storage_vault    - cofre financeiro anti-reset (HMAC-SHA256 + local-CAS);
* cost_guard       - guardião do US$ 0.00/mês (portão ANTES do dispatch);
* health_monitor   - uptime estilo upptime (probes, incidentes, status page);
* workflow_engine  - pipelines DAG estilo n8n (com alertas via notifier).

Fora da montagem: tunnel_manager (o workflow 02_ já faz cloudflared),
proxy_config (papel) e seo_deploy_pipeline (a stack própria indexa a loja real).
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
from backend.cloud.workflow_engine import WorkflowEngine
from backend.core.governance import GovernanceState

__all__ = ["CloudRuntime"]


@dataclass
class CloudRuntime:
    """Agrega os subsistemas escolhidos da Automaton Cloud num único ponto."""

    root_dir: Path
    governance: GovernanceState
    monitor: ResourceMonitor
    grid: CloudComputeGrid
    vault: CloudStorageVault
    costs: CostGuard
    health: HealthMonitor
    workflows: WorkflowEngine
    notifier: Notifier

    @classmethod
    def build(
        cls,
        root_dir: str | Path | None = None,
        governance: Optional[GovernanceState] = None,
        monitor: Optional[ResourceMonitor] = None,
        grid: Optional[CloudComputeGrid] = None,
        vault: Optional[CloudStorageVault] = None,
        costs: Optional[CostGuard] = None,
        health: Optional[HealthMonitor] = None,
        notifier: Optional[Notifier] = None,
    ) -> "CloudRuntime":
        """Monta o runtime completo; qualquer subsistema pode ser injetado."""
        root = Path(root_dir) if root_dir else Path(os.environ.get("AUTOMATON_ROOT", "."))
        root.mkdir(parents=True, exist_ok=True)

        gov = governance or GovernanceState()
        mon = monitor or ResourceMonitor()

        guard = costs or CostGuard(state_path=root / "storage" / "cost_guard_state.json")

        if grid is None:
            dispatcher = GitHubActionsDispatcher(
                token=os.environ.get("AUTOMATON_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN"),
                owner=os.environ.get("AUTOMATON_GITHUB_OWNER"),
                repo=os.environ.get("AUTOMATON_GITHUB_REPO"),
            )
            grid = CloudComputeGrid(
                monitor=mon, dispatcher=dispatcher, governance=gov, cost_guard=guard
            )
        elif grid.cost_guard is None:
            grid.cost_guard = guard

        if vault is None:
            vault = CloudStorageVault.build_default(
                root_dir=root,
                ledger_path=root / "ledger.json",
            )

        alerts = notifier or Notifier(
            channels=[ConsoleChannel()],
            spool=FileSpoolChannel(root / "storage" / "notifications"),
        )

        if health is None:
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

        workflows = WorkflowEngine(grid=grid, notifier=alerts)

        return cls(
            root_dir=root,
            governance=gov,
            monitor=mon,
            grid=grid,
            vault=vault,
            costs=guard,
            health=health,
            workflows=workflows,
            notifier=alerts,
        )

    def full_status(self) -> Dict[str, Any]:
        """Telemetria agregada dos 5 módulos montados."""
        return {
            "grid": self.grid.telemetry(),
            "vault": self.vault.status(),
            "costs": self.costs.status(),
            "monitor": self.health.status_page(),
        }
