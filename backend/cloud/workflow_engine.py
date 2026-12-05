"""Módulo extra D - Workflow Engine: pipelines DAG estilo n8n/Coolify.

Ideias destiladas da pesquisa no GitHub:
* n8n / Coolify (67k stars) - orquestração de fluxos com etapas encadeadas,
  outputs de uma etapa viram inputs da próxima;
* Kubero/Dokku - pipelines de deploy com dependências declaradas;
* upptime - jobs agendados encadeados com estado persistido.

Implementado aqui: definições de workflow com dependências (DAG), ordenação
topológica com detecção de ciclos, substituição de templates
{{steps.<id>.output.<chave>}} nos payloads, execução via CloudComputeGrid
(respeitando Kill Switch e Cost Guard) e histórico de execuções.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from backend.cloud.compute_grid import CloudComputeGrid, JobStatus

__all__ = [
    "WorkflowError",
    "WorkflowStep",
    "WorkflowDefinition",
    "WorkflowEngine",
    "topological_order",
    "render_payload",
    "revenue_pipeline",
    "REVENUE_PIPELINE_NAME",
]

REVENUE_PIPELINE_NAME = "revenue_pipeline"

_TEMPLATE_PATTERN = re.compile(r"\{\{\s*steps\.([a-zA-Z0-9_\-]+)\.output\.([a-zA-Z0-9_\-]+)\s*\}\}")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class WorkflowError(Exception):
    """Definição ou execução inválida de workflow."""


@dataclass
class WorkflowStep:
    """Etapas do workflow: um job da grade com dependências declaradas."""

    id: str
    job_type: str
    payload: Dict[str, Any] = field(default_factory=dict)
    depends_on: List[str] = field(default_factory=list)
    heavy: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "job_type": self.job_type,
            "payload": self.payload,
            "depends_on": list(self.depends_on),
            "heavy": self.heavy,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkflowStep":
        if not isinstance(data, dict) or not data.get("id") or not data.get("job_type"):
            raise WorkflowError(f"Etapas precisam de 'id' e 'job_type': {data!r}")
        return cls(
            id=str(data["id"]),
            job_type=str(data["job_type"]),
            payload=dict(data.get("payload", {})),
            depends_on=[str(dep) for dep in data.get("depends_on", [])],
            heavy=bool(data.get("heavy", False)),
        )


@dataclass
class WorkflowDefinition:
    """Workflow nomeado composto por etapas com dependências (DAG)."""

    name: str
    steps: List[WorkflowStep]

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkflowDefinition":
        if not isinstance(data, dict) or not data.get("name"):
            raise WorkflowError("Definição de workflow precisa de 'name'.")
        raw_steps = data.get("steps")
        if not isinstance(raw_steps, list) or not raw_steps:
            raise WorkflowError("Workflow precisa de uma lista 'steps' não vazia.")
        return cls(
            name=str(data["name"]),
            steps=[WorkflowStep.from_dict(item) for item in raw_steps],
        )

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "steps": [step.to_dict() for step in self.steps]}


def topological_order(steps: List[WorkflowStep]) -> List[WorkflowStep]:
    """Ordena as etapas respeitando dependências; levanta WorkflowError em ciclos."""
    by_id: Dict[str, WorkflowStep] = {}
    for step in steps:
        if step.id in by_id:
            raise WorkflowError(f"ID de etapa duplicado: {step.id}")
        by_id[step.id] = step
    for step in steps:
        for dependency in step.depends_on:
            if dependency not in by_id:
                raise WorkflowError(
                    f"Etapas '{step.id}' depende de '{dependency}', que não existe."
                )

    ordered: List[WorkflowStep] = []
    resolved: Dict[str, bool] = {step.id: False for step in steps}
    pending = list(steps)
    while pending:
        progressed = False
        for step in list(pending):
            if all(resolved[dep] for dep in step.depends_on):
                ordered.append(step)
                resolved[step.id] = True
                pending.remove(step)
                progressed = True
        if not progressed:
            raise WorkflowError(
                f"Ciclo de dependências detectado no workflow envolvendo: "
                f"{[step.id for step in pending]}."
            )
    return ordered


def render_payload(value: Any, context: Dict[str, Any]) -> Any:
    """Substitui {{steps.<id>.output.<chave>}} pelos outputs das etapas anteriores."""
    if isinstance(value, str):
        full = _TEMPLATE_PATTERN.fullmatch(value.strip())
        if full:
            step_id, key = full.group(1), full.group(2)
            return _lookup_output(context, step_id, key)
        def substitute(match: "re.Match[str]") -> str:
            return str(_lookup_output(context, match.group(1), match.group(2)))
        return _TEMPLATE_PATTERN.sub(substitute, value)
    if isinstance(value, dict):
        return {key: render_payload(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [render_payload(item, context) for item in value]
    return value


def _lookup_output(context: Dict[str, Any], step_id: str, key: str) -> Any:
    step_ctx = context.get(step_id)
    if not isinstance(step_ctx, dict):
        raise WorkflowError(f"Etapas '{step_id}' ainda não executou (contexto ausente).")
    outputs = step_ctx.get("output")
    if not isinstance(outputs, dict) or key not in outputs:
        raise WorkflowError(
            f"Output '{key}' indisponível na etapa '{step_id}'. "
            f"Outputs existentes: {sorted(outputs) if isinstance(outputs, dict) else outputs}."
        )
    return outputs[key]


@dataclass
class WorkflowRun:
    """Registro de uma execução de workflow (alimenta a MissionTimeline)."""

    id: str
    workflow_name: str
    status: str = "RUNNING"
    started_at: str = field(default_factory=_utc_now)
    finished_at: Optional[str] = None
    steps: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "workflow_name": self.workflow_name,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "steps": {key: dict(value) for key, value in self.steps.items()},
        }


class WorkflowEngine:
    """Executa workflows DAG na CloudComputeGrid com espera determinística local."""

    def __init__(
        self,
        grid: CloudComputeGrid,
        notifier: Optional[Any] = None,
        max_wait_per_step: float = 15.0,
    ) -> None:
        self._grid = grid
        self._notifier = notifier
        self._max_wait = max_wait_per_step
        self._runs: List[WorkflowRun] = []

    def run(self, definition: WorkflowDefinition) -> Dict[str, Any]:
        """Executa as etapas em ordem topológica propagando outputs via templates."""
        run = WorkflowRun(id=uuid.uuid4().hex[:12], workflow_name=definition.name)
        self._runs.append(run)
        context: Dict[str, Any] = {}
        ordered = topological_order(definition.steps)
        blocked: set[str] = set()

        for step in ordered:
            if any(dep in blocked for dep in step.depends_on):
                blocked.add(step.id)
                run.steps[step.id] = {
                    "status": "BLOCKED_PENDING_CLOUD",
                    "reason": "dependência aguardando conclusão na nuvem",
                }
                continue

            try:
                payload = render_payload(step.payload, context)
            except WorkflowError as exc:
                run.steps[step.id] = {"status": "FAILED", "error": str(exc)}
                run.status = "FAILED"
                run.finished_at = _utc_now()
                self._notify_failure(run, step.id, str(exc))
                return run.to_dict()

            job = self._grid.route_task(
                job_type=step.job_type, payload=payload, heavy=step.heavy
            )

            if job.status == JobStatus.DISPATCHED_TO_CLOUD:
                blocked.add(step.id)
                run.steps[step.id] = {
                    "status": "DISPATCHED_TO_CLOUD",
                    "job_id": job.id,
                    "artifact_url": job.artifact_url,
                }
                continue

            self._grid.wait_for_local_jobs(timeout=self._max_wait)
            if job.status == JobStatus.FAILED:
                run.steps[step.id] = {
                    "status": "FAILED",
                    "job_id": job.id,
                    "error": job.error,
                }
                run.status = "FAILED"
                run.finished_at = _utc_now()
                self._notify_failure(run, step.id, job.error or "job local falhou")
                return run.to_dict()

            output = job.result if isinstance(job.result, dict) else {"value": job.result}
            context[step.id] = {"output": output, "job_id": job.id}
            run.steps[step.id] = {
                "status": "COMPLETED",
                "job_id": job.id,
                "output": output,
            }

        if blocked and run.status == "RUNNING":
            run.status = "PARTIAL_AWAITING_CLOUD"
        elif run.status == "RUNNING":
            run.status = "COMPLETED"
        run.finished_at = _utc_now()
        if self._notifier is not None and run.status == "COMPLETED":
            self._notifier.notify(
                title=f"Workflow {definition.name} concluído",
                message=f"Execução {run.id} finalizada com {len(run.steps)} etapas.",
                priority="info",
                source="workflow-engine",
            )
        return run.to_dict()

    def _notify_failure(self, run: WorkflowRun, step_id: str, error: str) -> None:
        if self._notifier is not None:
            self._notifier.notify(
                title=f"Workflow {run.workflow_name} falhou",
                message=f"Etapas '{step_id}' falhou: {error}"[:400],
                priority="critical",
                source="workflow-engine",
            )

    def runs(self) -> List[Dict[str, Any]]:
        return [run.to_dict() for run in self._runs]


def revenue_pipeline() -> WorkflowDefinition:
    """Pipeline de receita autônoma: mercado -> site SEO -> resumo de IA.

    Reflete o fluxo da holding: monitorar o mercado de Maputo, publicar o site
    de captacaode receita e consolidar um resumo acionável - tudo via fila
    local ou grade de nuvem gratuita.
    """
    return WorkflowDefinition(
        name=REVENUE_PIPELINE_NAME,
        steps=[
            WorkflowStep(
                id="scrape",
                job_type="MARKET_SCRAPE",
                payload={"urls": ["https://api.github.com/rate_limit"], "market": "Maputo"},
            ),
            WorkflowStep(
                id="site",
                job_type="SEO_SITE_BUILD",
                depends_on=["scrape"],
                payload={
                    "business": "AI Automaton Corp",
                    "tagline": "Automação de negócios com IA em Moçambique",
                    "locale": "pt-MZ",
                    "keywords": ["automação", "IA", "Moçambique", "M-Pesa"],
                    "sections": [
                        {
                            "heading": "Panorama de mercado",
                            "body": "Registros capturados: {{steps.scrape.output.live}} ao vivo e {{steps.scrape.output.offline}} offline-determinísticos.",
                        }
                    ],
                },
            ),
            WorkflowStep(
                id="summary",
                job_type="LLM_BATCH",
                depends_on=["site"],
                payload={
                    "items": [
                        {
                            "id": "revenue-summary",
                            "text": "Site {{steps.site.output.pipeline}} publicado com {{steps.site.output.sections}} seções para captura de receita em MZN e USD.",
                        }
                    ]
                },
            ),
        ],
    )
