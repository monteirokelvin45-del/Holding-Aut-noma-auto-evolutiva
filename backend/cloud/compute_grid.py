"""Módulo 1 - Orquestrador de Computação Distribuída (CloudComputeGrid).

Balanceia a carga entre o Nó Local (3.8 GB RAM, 2 vCPUs, sem GPU) e os
Workers Gratuitos na Nuvem (GitHub Actions Runners: 16 GB RAM, 4 vCPUs).

Regras implementadas:
* Monitoramento de recursos em tempo real via /proc/meminfo (fallback psutil/sysconf);
* route_task: RAM > 75% OU heavy=True => despacha para o GitHub Actions;
* Sem credenciais de nuvem ou sem rede => Local Safe Queue (FIFO, gc.collect(),
  limite de threads n_threads=2) - fallback offline-first determinístico;
* Kill Switch ativo => nenhum job vai para a nuvem (cai na fila local);
* Rastreamento completo de jobs (CloudJob) para a MissionTimeline do APK.

Grounding: Moçambique | MZN local | USD global | Custo da nuvem: US$ 0.00/mês.
"""

from __future__ import annotations

import gc
import hashlib
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.core.governance import GovernanceState

__all__ = [
    "JobType",
    "JobStatus",
    "CloudJob",
    "ResourceSnapshot",
    "ResourceMonitor",
    "CloudDispatchError",
    "CloudDispatcher",
    "GitHubActionsDispatcher",
    "LocalSafeQueue",
    "CloudComputeGrid",
    "DEFAULT_RAM_THRESHOLD_PERCENT",
    "DEFAULT_N_THREADS",
]

DEFAULT_RAM_THRESHOLD_PERCENT: float = 75.0
DEFAULT_N_THREADS: int = 2
GITHUB_WORKFLOW_FILE: str = "automaton_cloud_worker.yml"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobType(str, Enum):
    """Tipos de job suportados pela grade de computação."""

    VIDEO_RENDER = "VIDEO_RENDER"
    SEO_SITE_BUILD = "SEO_SITE_BUILD"
    MARKET_SCRAPE = "MARKET_SCRAPE"
    LLM_BATCH = "LLM_BATCH"


class JobStatus(str, Enum):
    """Estados do ciclo de vida de um CloudJob."""

    QUEUED = "QUEUED"
    DISPATCHED_TO_CLOUD = "DISPATCHED_TO_CLOUD"
    RUNNING_LOCAL = "RUNNING_LOCAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


_ALLOWED_TRANSITIONS: Dict[JobStatus, Tuple[JobStatus, ...]] = {
    JobStatus.QUEUED: (JobStatus.DISPATCHED_TO_CLOUD, JobStatus.RUNNING_LOCAL, JobStatus.FAILED),
    JobStatus.RUNNING_LOCAL: (JobStatus.COMPLETED, JobStatus.FAILED),
    JobStatus.DISPATCHED_TO_CLOUD: (
        JobStatus.COMPLETED,
        JobStatus.FAILED,
        JobStatus.RUNNING_LOCAL,
    ),
    JobStatus.COMPLETED: (),
    JobStatus.FAILED: (),
}


@dataclass
class CloudJob:
    """Unidade de trabalho rastreada do início ao fim na MissionTimeline."""

    id: str
    job_type: JobType
    status: JobStatus
    heavy: bool
    payload: Dict[str, Any]
    created_at: str = field(default_factory=_utc_now)
    updated_at: str = field(default_factory=_utc_now)
    assigned_node: Optional[str] = None
    artifact_url: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    history: List[str] = field(default_factory=list)

    @classmethod
    def create(cls, job_type: JobType, payload: Dict[str, Any], heavy: bool = False) -> "CloudJob":
        job = cls(
            id=uuid.uuid4().hex,
            job_type=job_type,
            status=JobStatus.QUEUED,
            heavy=heavy,
            payload=dict(payload),
        )
        job.history.append(f"{job.created_at} criado type={job.job_type.value} heavy={heavy}")
        return job

    def transition(self, new_status: JobStatus, note: str = "") -> None:
        """Aplica uma transição de estado validada e registra no histórico."""
        if new_status not in _ALLOWED_TRANSITIONS[self.status]:
            raise ValueError(
                f"Transição inválida de {self.status.value} para {new_status.value} "
                f"no job {self.id}."
            )
        self.status = new_status
        self.updated_at = _utc_now()
        entry = f"{self.updated_at} -> {new_status.value}"
        if note:
            entry = f"{entry} ({note})"
        self.history.append(entry)

    def to_dict(self) -> Dict[str, Any]:
        """Serialização completa para a MissionTimelineView do APK Android."""
        return {
            "id": self.id,
            "job_type": self.job_type.value,
            "status": self.status.value,
            "heavy": self.heavy,
            "payload": self.payload,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "assigned_node": self.assigned_node,
            "artifact_url": self.artifact_url,
            "result": self.result,
            "error": self.error,
            "history": list(self.history),
        }


@dataclass
class ResourceSnapshot:
    """Fotografia dos recursos do nó local num instante."""

    ram_total_mb: float
    ram_available_mb: float
    ram_used_mb: float
    ram_usage_percent: float
    cpu_percent: float
    captured_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ram_total_mb": round(self.ram_total_mb, 1),
            "ram_available_mb": round(self.ram_available_mb, 1),
            "ram_used_mb": round(self.ram_used_mb, 1),
            "ram_usage_percent": round(self.ram_usage_percent, 2),
            "cpu_percent": round(self.cpu_percent, 2),
            "captured_at": self.captured_at,
        }


class ResourceMonitor:
    """Monitor de recursos do nó local.

    Fonte primária: /proc/meminfo (Linux, zero dependências). Fallbacks:
    psutil (se instalado) e os.sysconf. Um sampler customizado pode ser
    injetado para simulação determinística (testes de pressão de RAM).
    """

    def __init__(self, sampler: Optional[Callable[[], ResourceSnapshot]] = None) -> None:
        self._sampler = sampler

    def snapshot(self) -> ResourceSnapshot:
        if self._sampler is not None:
            return self._sampler()
        try:
            return self._snapshot_from_proc()
        except (OSError, ValueError):
            return self._snapshot_from_psutil_or_sysconf()

    def _snapshot_from_proc(self) -> ResourceSnapshot:
        meminfo: Dict[str, float] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                parts = line.split()
                if len(parts) >= 2:
                    key = parts[0].rstrip(":")
                    meminfo[key] = float(parts[1])  # valores em kB
        total_mb = meminfo["MemTotal"] / 1024.0
        if "MemAvailable" in meminfo:
            available_mb = meminfo["MemAvailable"] / 1024.0
        else:
            available_mb = (meminfo.get("MemFree", 0.0) + meminfo.get("Cached", 0.0)) / 1024.0
        used_mb = max(0.0, total_mb - available_mb)
        usage_percent = (used_mb / total_mb * 100.0) if total_mb > 0 else 0.0

        try:
            with open("/proc/loadavg", "r", encoding="utf-8") as handle:
                load1 = float(handle.read().split()[0])
            cpu_count = max(1, os.cpu_count() or 1)
            cpu_percent = min(100.0, load1 / cpu_count * 100.0)
        except (OSError, ValueError, IndexError):
            cpu_percent = 0.0

        return ResourceSnapshot(
            ram_total_mb=total_mb,
            ram_available_mb=available_mb,
            ram_used_mb=used_mb,
            ram_usage_percent=usage_percent,
            cpu_percent=cpu_percent,
        )

    def _snapshot_from_psutil_or_sysconf(self) -> ResourceSnapshot:
        try:
            import psutil  # type: ignore

            virtual = psutil.virtual_memory()
            total_mb = virtual.total / (1024.0 * 1024.0)
            available_mb = virtual.available / (1024.0 * 1024.0)
            used_mb = virtual.used / (1024.0 * 1024.0)
            usage_percent = float(virtual.percent)
            cpu_percent = float(psutil.cpu_percent(interval=0.0))
        except (ImportError, OSError):
            page_size = os.sysconf("SC_PAGE_SIZE")
            total_pages = os.sysconf("SC_PHYS_PAGES")
            available_pages = os.sysconf("SC_AVPHYS_PAGES")
            total_mb = page_size * total_pages / (1024.0 * 1024.0)
            available_mb = page_size * available_pages / (1024.0 * 1024.0)
            used_mb = max(0.0, total_mb - available_mb)
            usage_percent = (used_mb / total_mb * 100.0) if total_mb > 0 else 0.0
            cpu_percent = 0.0
        return ResourceSnapshot(
            ram_total_mb=total_mb,
            ram_available_mb=available_mb,
            ram_used_mb=used_mb,
            ram_usage_percent=usage_percent,
            cpu_percent=cpu_percent,
        )


class CloudDispatchError(Exception):
    """Falha ao despachar um job para a grade de nuvem (rede/credenciais)."""


class CloudDispatcher(ABC):
    """Interface de despacho para workers remotos de 16 GB RAM."""

    @abstractmethod
    def is_configured(self) -> bool:
        """Indica se as credenciais de nuvem estão prontas para uso."""

    @abstractmethod
    def dispatch(self, job: CloudJob) -> str:
        """Despacha o job e retorna a URL/referência do artefato remoto."""


class GitHubActionsDispatcher(CloudDispatcher):
    """Despacha jobs via workflow_dispatch do GitHub Actions (runner gratuito).

    Endpoint: POST /repos/{owner}/{repo}/actions/workflows/{workflow}/dispatches
    Erros de rede/HTTP são normalizados em CloudDispatchError para que
    o CloudComputeGrid caia graciosamente na Local Safe Queue (offline-first).
    """

    def __init__(
        self,
        token: Optional[str],
        owner: Optional[str],
        repo: Optional[str],
        workflow_file: str = GITHUB_WORKFLOW_FILE,
        api_base: str = "https://api.github.com",
        timeout: float = 15.0,
        ref: str = "main",
        opener: Optional[Callable[..., Any]] = None,
    ) -> None:
        self._token = token
        self._owner = owner
        self._repo = repo
        self._workflow_file = workflow_file
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout
        self._ref = ref
        self._opener = opener or urllib.request.urlopen

    def is_configured(self) -> bool:
        return bool(self._token and self._owner and self._repo)

    @staticmethod
    def workflow_job_type(job_type: JobType) -> str:
        """Mapeia o JobType interno para o input job_type do workflow YAML.

        SEO_SITE_BUILD NÃO é despachável para o worker: a SEO própria da
        holding indexa a loja real. Esse job corre na fila local (offline-first).
        """
        mapping = {
            JobType.VIDEO_RENDER: "video_card",
            JobType.MARKET_SCRAPE: "market_scrape",
            JobType.LLM_BATCH: "llm_batch",
        }
        if job_type not in mapping:
            raise CloudDispatchError(
                f"{job_type.value} não é despachável para o worker Automaton "
                "(a stack SEO própria indexa a loja real); usando a fila local."
            )
        return mapping[job_type]

    def dispatch(self, job: CloudJob) -> str:
        if not self.is_configured():
            raise CloudDispatchError(
                "Credenciais GitHub não configuradas (AUTOMATON_GITHUB_TOKEN/OWNER/REPO); "
                "fallback offline-first para a fila local."
            )
        url = (
            f"{self._api_base}/repos/{self._owner}/{self._repo}"
            f"/actions/workflows/{self._workflow_file}/dispatches"
        )
        body = {
            "ref": self._ref,
            "inputs": {
                "job_id": job.id,
                "job_type": self.workflow_job_type(job.job_type),
                "payload_json": json.dumps(job.payload, ensure_ascii=False, sort_keys=True),
            },
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            response = self._opener(request, timeout=self._timeout)
            response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise CloudDispatchError(
                f"GitHub Actions recusou o despacho (HTTP {exc.code}): {detail}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise CloudDispatchError(f"Sem conectividade com o GitHub Actions: {exc}") from exc
        return f"github-actions://{self._owner}/{self._repo}/jobs/{job.id}"


class LocalSafeQueue:
    """Fila local segura: FIFO sequencial, gc.collect() após cada job,
    limite de threads n_threads (padrão 2) para nunca estourar a RAM local.
    """

    def __init__(
        self,
        n_threads: int = DEFAULT_N_THREADS,
        handlers: Optional[Dict[JobType, Callable[[CloudJob], Dict[str, Any]]]] = None,
    ) -> None:
        if n_threads < 1:
            raise ValueError("n_threads deve ser >= 1.")
        self._queue: "queue.Queue[CloudJob]" = queue.Queue()
        self._handlers: Dict[JobType, Callable[[CloudJob], Dict[str, Any]]] = dict(handlers or {})
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._active = 0
        self._workers: List[threading.Thread] = []
        for index in range(n_threads):
            worker = threading.Thread(
                target=self._worker_loop,
                name=f"automaton-local-safe-{index}",
                daemon=True,
            )
            worker.start()
            self._workers.append(worker)

    def register_handler(self, job_type: JobType, handler: Callable[[CloudJob], Dict[str, Any]]) -> None:
        """Registra o processador determinístico de um tipo de job."""
        self._handlers[job_type] = handler

    def enqueue(self, job: CloudJob) -> CloudJob:
        """Enfileira um job (status QUEUED) para execução local sequencial."""
        if job.status != JobStatus.QUEUED:
            job.transition(JobStatus.QUEUED, note="local safe queue")
        else:
            job.history.append(f"{_utc_now()} enfileirado na local safe queue")
        self._queue.put(job)
        return job

    def depth(self) -> int:
        return self._queue.qsize()

    def join(self, timeout: float = 10.0) -> bool:
        """Bloqueia até a fila esvaziar. Retorna False se o tempo esgotar."""
        deadline = time.monotonic() + timeout
        with self._condition:
            while not (self._queue.empty() and self._active == 0):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True

    def _worker_loop(self) -> None:
        while True:
            job = self._queue.get()
            with self._condition:
                self._active += 1
            try:
                self._execute(job)
            finally:
                with self._condition:
                    self._active -= 1
                    self._queue.task_done()
                    if self._queue.empty() and self._active == 0:
                        self._condition.notify_all()

    def _execute(self, job: CloudJob) -> None:
        job.transition(JobStatus.RUNNING_LOCAL, note="execução no nó mestre")
        handler = self._handlers.get(job.job_type, self._default_handler)
        try:
            job.result = handler(job)
            job.transition(JobStatus.COMPLETED, note="processado localmente")
        except Exception as exc:  # noqa: BLE001 - fila nunca pode derrubar o orquestrador
            job.error = f"{type(exc).__name__}: {exc}"
            job.transition(JobStatus.FAILED, note="handler local falhou")
        finally:
            gc.collect()

    @staticmethod
    def _default_handler(job: CloudJob) -> Dict[str, Any]:
        """Processador offline-first determinístico: digere o payload sem rede."""
        canonical = json.dumps(job.payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        return {
            "processed_locally": True,
            "job_id": job.id,
            "job_type": job.job_type.value,
            "payload_digest": hashlib.sha256(canonical).hexdigest()[:16],
            "node": "local-master",
        }


class CloudComputeGrid:
    """Roteador inteligente de tarefas entre nó local e GitHub Actions Grid."""

    def __init__(
        self,
        monitor: Optional[ResourceMonitor] = None,
        dispatcher: Optional[CloudDispatcher] = None,
        governance: Optional[GovernanceState] = None,
        local_queue: Optional[LocalSafeQueue] = None,
        ram_threshold_percent: float = DEFAULT_RAM_THRESHOLD_PERCENT,
        n_threads: int = DEFAULT_N_THREADS,
        cost_guard: Optional[Any] = None,
    ) -> None:
        self.monitor = monitor or ResourceMonitor()
        self.dispatcher = dispatcher or GitHubActionsDispatcher(
            token=os.environ.get("AUTOMATON_GITHUB_TOKEN") or os.environ.get("GITHUB_TOKEN"),
            owner=os.environ.get("AUTOMATON_GITHUB_OWNER"),
            repo=os.environ.get("AUTOMATON_GITHUB_REPO"),
        )
        self.governance = governance or GovernanceState()
        self.local_queue = local_queue or LocalSafeQueue(n_threads=n_threads)
        self.ram_threshold_percent = ram_threshold_percent
        self.cost_guard = cost_guard
        self._jobs: Dict[str, CloudJob] = {}
        self._jobs_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Roteamento inteligente
    # ------------------------------------------------------------------
    def route_task(
        self,
        job_type: JobType | str,
        payload: Dict[str, Any],
        heavy: bool = False,
        job_id: Optional[str] = None,
    ) -> CloudJob:
        """Roteia um job conforme pressão de RAM, flag heavy e Kill Switch.

        Ordem de decisão:
        1. RAM > threshold OU heavy=True => tenta a nuvem (16 GB GitHub Grid);
        2. Kill Switch ativo / sem credenciais / sem rede => Local Safe Queue;
        3. Caso contrário => execução direta na Local Safe Queue.
        """
        resolved_type = job_type if isinstance(job_type, JobType) else JobType(str(job_type))
        job = CloudJob.create(resolved_type, payload, heavy=heavy)
        if job_id:
            job.id = job_id
        self._register_job(job)

        snapshot = self.monitor.snapshot()
        under_pressure = snapshot.ram_usage_percent > self.ram_threshold_percent
        needs_cloud = under_pressure or heavy

        if not needs_cloud:
            self.local_queue.enqueue(job)
            return job

        kill_switch_blocks = self.governance.kill_switch_active
        if kill_switch_blocks:
            job.error = (
                "Kill Switch ativo: despacho para a nuvem proibido; "
                "redirecionado para a Local Safe Queue (423 Locked)."
            )
            self.local_queue.enqueue(job)
            return job

        if not self.dispatcher.is_configured():
            job.error = (
                "Credenciais de nuvem ausentes: fallback offline-first "
                "para a Local Safe Queue."
            )
            self.local_queue.enqueue(job)
            return job

        if self.cost_guard is not None:
            decision = self.cost_guard.check_dispatch(resolved_type.value, heavy=heavy)
            if not decision.allowed:
                job.error = (
                    f"Cost Guard bloqueou o despacho para preservar US$ 0.00/mês: "
                    f"{decision.reason}"
                )
                self.local_queue.enqueue(job)
                return job

        try:
            artifact = self.dispatcher.dispatch(job)
        except CloudDispatchError as exc:
            job.error = f"Despacho para a nuvem falhou: {exc}"
            self.local_queue.enqueue(job)
            return job

        if self.cost_guard is not None:
            self.cost_guard.note_dispatched(resolved_type.value)
        job.assigned_node = "github-actions-grid-16gb"
        job.artifact_url = artifact
        job.transition(JobStatus.DISPATCHED_TO_CLOUD, note="runner ubuntu-latest 16 GB")
        return job

    def _register_job(self, job: CloudJob) -> None:
        with self._jobs_lock:
            self._jobs[job.id] = job

    # ------------------------------------------------------------------
    # Rastreamento / MissionTimeline
    # ------------------------------------------------------------------
    def get_job(self, job_id: str) -> Optional[CloudJob]:
        with self._jobs_lock:
            return self._jobs.get(job_id)

    def list_jobs(self) -> List[Dict[str, Any]]:
        """Lista cronológica de jobs - alimenta a MissionTimelineView do APK."""
        with self._jobs_lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j.created_at)
        return [job.to_dict() for job in jobs]

    def mission_timeline(self) -> Dict[str, Any]:
        """Linha do Tempo de Missões com jobs agrupados por status."""
        entries = self.list_jobs()
        by_status: Dict[str, int] = {}
        for entry in entries:
            by_status[entry["status"]] = by_status.get(entry["status"], 0) + 1
        return {"total": len(entries), "by_status": by_status, "jobs": entries}

    def wait_for_local_jobs(self, timeout: float = 10.0) -> bool:
        """Aguarda a Local Safe Queue terminar os jobs pendentes."""
        return self.local_queue.join(timeout=timeout)

    # ------------------------------------------------------------------
    # Telemetria
    # ------------------------------------------------------------------
    def telemetry(self) -> Dict[str, Any]:
        """Telemetria completa para GET /api/v1/cloud/status."""
        snapshot = self.monitor.snapshot()
        with self._jobs_lock:
            jobs = list(self._jobs.values())
        by_status: Dict[str, int] = {}
        for job in jobs:
            by_status[job.status.value] = by_status.get(job.status.value, 0) + 1
        return {
            "node": {
                "name": "local-master",
                "hardware": "3.8 GB RAM / 2 vCPUs / no GPU",
                "snapshot": snapshot.to_dict(),
                "ram_threshold_percent": self.ram_threshold_percent,
            },
            "cloud": {
                "provider": "GitHub Actions (free tier)",
                "worker_hardware": "16 GB RAM / 4 vCPUs",
                "configured": self.dispatcher.is_configured(),
                "workflow_file": GITHUB_WORKFLOW_FILE,
            },
            "local_queue": {
                "depth": self.local_queue.depth(),
                "n_threads": DEFAULT_N_THREADS,
            },
            "jobs": {"total": len(jobs), "by_status": by_status},
            "governance": self.governance.to_dict(),
            "grounding": {"country": "Moçambique", "local_currency": "MZN", "global_currency": "USD"},
        }
