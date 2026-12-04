"""Pacote backend.cloud - infraestrutura da Automaton Cloud."""

from backend.cloud.compute_grid import (
    CloudComputeGrid,
    CloudDispatchError,
    CloudDispatcher,
    CloudJob,
    GitHubActionsDispatcher,
    JobStatus,
    JobType,
    LocalSafeQueue,
    ResourceMonitor,
    ResourceSnapshot,
)
from backend.cloud.cost_guard import CostGuard, DispatchDecision
from backend.cloud.health_monitor import DefaultProber, HealthMonitor, Incident, MonitorTarget, ProbeResult
from backend.cloud.notifier import (
    ConsoleChannel,
    FileSpoolChannel,
    Notification,
    Notifier,
    NtfyChannel,
    WebhookChannel,
)
from backend.cloud.storage_vault import (
    CloudStorageVault,
    GitHubStateBranchBackend,
    LedgerIntegrityError,
    LocalCASVault,
    R2Backend,
)
from backend.cloud.tunnel_manager import (
    CloudflareQuickTunnel,
    LocalLanProvider,
    TailscaleMeshProvider,
    TunnelManager,
    TunnelUnavailableError,
)
from backend.cloud.workflow_engine import (
    WorkflowDefinition,
    WorkflowEngine,
    WorkflowError,
    WorkflowStep,
    revenue_pipeline,
)

__all__ = [
    "CloudComputeGrid",
    "CloudDispatchError",
    "CloudDispatcher",
    "CloudJob",
    "GitHubActionsDispatcher",
    "JobStatus",
    "JobType",
    "LocalSafeQueue",
    "ResourceMonitor",
    "ResourceSnapshot",
    "CostGuard",
    "DispatchDecision",
    "DefaultProber",
    "HealthMonitor",
    "Incident",
    "MonitorTarget",
    "ProbeResult",
    "ConsoleChannel",
    "FileSpoolChannel",
    "Notification",
    "Notifier",
    "NtfyChannel",
    "WebhookChannel",
    "CloudStorageVault",
    "GitHubStateBranchBackend",
    "LedgerIntegrityError",
    "LocalCASVault",
    "R2Backend",
    "CloudflareQuickTunnel",
    "LocalLanProvider",
    "TailscaleMeshProvider",
    "TunnelManager",
    "TunnelUnavailableError",
    "WorkflowDefinition",
    "WorkflowEngine",
    "WorkflowError",
    "WorkflowStep",
    "revenue_pipeline",
]
