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
]
