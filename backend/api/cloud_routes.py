"""Módulo 5 - Rotas FastAPI da Nuvem (/api/v1/cloud).

Endpoints:
* GET  /api/v1/cloud/status      -> telemetria completa (RAM, túnel, nós, backup, fila);
* POST /api/v1/cloud/dispatch    -> despacha job (HTTP 423 se Kill Switch ativo);
* POST /api/v1/cloud/sync-vault  -> backup/restauração atômica do cofre financeiro
                                    (HTTP 428 se Portão Biométrico fechado);
* GET  /api/v1/cloud/jobs        -> jobs em execução (MissionTimelineView do APK).

Governança: o Kill Switch devolve 423 Locked e o Portão Biométrico devolve
428 Precondition Required - exatamente como especificado nas regras de negócio.
"""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from backend.cloud.agenda import (
    agenda_de_aprovacoes,
    agenda_do_ciclo,
    montar_ics,
)
from backend.config.settings import settings
from backend.core.governance import (
    BiometricGateClosedError,
    GovernanceState,
    KillSwitchActiveError,
)


def require_token(x_automaton_token: Optional[str] = Header(default=None)) -> None:
    """Token do APK, quando configurado.

    O `main.py` protege as **suas** rotas com `Depends(require_token)`, mas um
    router montado não herda essas dependências. Medido com
    `API_ACCESS_TOKEN=tok`: `POST /api/v1/cloud/sync-vault` sem cabeçalho
    devolvia 428 (portão biométrico) — ou seja, a autenticação nunca era
    avaliada e a única barreira era um portão que, com a governança em modo
    aberto, deixa passar. Qualquer pessoa na internet podia pedir backup ou
    restauro do cofre financeiro.
    """
    esperado = settings.api_access_token
    if not esperado:
        return
    import secrets as _secrets

    if not x_automaton_token or not _secrets.compare_digest(
        str(x_automaton_token), str(esperado)
    ):
        raise HTTPException(
            status_code=401,
            detail="Token do APK ausente ou inválido (cabeçalho X-Automaton-Token).",
        )


def require_token_ou_na_query(
    x_automaton_token: Optional[str] = Header(default=None),
    token: Optional[str] = Query(default=None),
) -> None:
    """Como [require_token], mas aceita o token no URL.

    ## Porque é preciso uma segunda forma

    Um **URL de subscrição de calendário** é aberto pelo Google Calendar, pelo
    Apple Calendar ou pelo Outlook — e esses clientes não enviam cabeçalhos
    nossos. Não há forma de lhes dizer «manda o `X-Automaton-Token`». Se a rota
    exigir cabeçalho, a subscrição simplesmente não funciona.

    ## O que se perde, e porque é aceitável aqui

    Segredos em URLs ficam em históricos, em logs de proxy e no registo do
    próprio fornecedor. É por isso que o caminho **normal** continua a ser o
    cabeçalho. Nesta rota aceita-se o token na query por uma razão específica:
    o recurso servido é a agenda (títulos de aprovações e a hora do próximo
    ciclo), não dinheiro nem chaves. O pior que acontece a quem obtém o URL é
    saber que há uma aprovação pendente — informação que já é visível na
    página de estado.

    A comparação continua a ser `compare_digest`, para não abrir uma fenda de
    temporização a quem tente adivinhar o token letra a letra.
    """
    esperado = settings.api_access_token
    if not esperado:
        return
    import secrets as _secrets

    fornecido = x_automaton_token or token
    if not fornecido or not _secrets.compare_digest(str(fornecido), str(esperado)):
        raise HTTPException(
            status_code=401,
            detail=(
                "Token ausente ou inválido. Envie X-Automaton-Token, "
                "ou ?token=… no URL de subscrição do calendário."
            ),
        )


#: Aplicada rota a rota em todas as escritas deste router.
AUTENTICADO = [Depends(require_token)]

#: Para a rota de calendário, que é consumida por clientes de calendário.
AUTENTICADO_POR_URL = [Depends(require_token_ou_na_query)]

cloud_router = APIRouter(prefix="/api/v1/cloud", tags=["automaton-cloud"])


# ----------------------------------------------------------------------
# Modelos de requisição (Pydantic v2)
# ----------------------------------------------------------------------
class DispatchRequest(BaseModel):
    """Corpo de POST /api/v1/cloud/dispatch."""

    job_type: Literal["VIDEO_RENDER", "SEO_SITE_BUILD", "MARKET_SCRAPE", "LLM_BATCH"]
    payload: Dict[str, Any] = Field(default_factory=dict)
    heavy: bool = False


class SyncVaultRequest(BaseModel):
    """Corpo de POST /api/v1/cloud/sync-vault."""

    action: Literal["backup", "restore"] = "backup"


class BiometricRequest(BaseModel):
    """Corpo de POST /api/v1/cloud/biometric-gate (abre o portão biométrico)."""

    token: str = Field(min_length=4)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def _runtime(request: Request):
    runtime = getattr(request.app.state, "runtime", None)
    if runtime is None:
        raise HTTPException(status_code=500, detail="CloudRuntime não registrado no app.")
    return runtime


def _governance(request: Request) -> GovernanceState:
    return _runtime(request).governance


# ----------------------------------------------------------------------
# GET /api/v1/cloud/status
# ----------------------------------------------------------------------
@cloud_router.get("/status")
def cloud_status(request: Request) -> Dict[str, Any]:
    """Telemetria completa: RAM local, túnel HTTPS, nós da nuvem, backup e fila."""
    runtime = _runtime(request)
    telemetry = runtime.full_status()
    telemetry["grounding"] = {
        "country": "Moçambique",
        "local_currency": "MZN (Metical)",
        "global_currency": "USD",
        "payments": ["M-Pesa (MZN)", "e-Mola (MZN)", "PayPal (USD/EUR)", "Wise"],
    }
    return telemetry


# ----------------------------------------------------------------------
# POST /api/v1/cloud/dispatch  (Kill Switch -> HTTP 423)
# ----------------------------------------------------------------------
@cloud_router.post("/dispatch", dependencies=AUTENTICADO)
def dispatch_job(body: DispatchRequest, request: Request) -> Dict[str, Any]:
    """Despacha um job para a grade (nuvem ou fila local)."""
    runtime = _runtime(request)
    try:
        runtime.governance.ensure_cloud_dispatch_allowed()
    except KillSwitchActiveError as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc

    job = runtime.grid.route_task(
        job_type=body.job_type,
        payload=body.payload,
        heavy=body.heavy,
    )
    return {
        "accepted": True,
        "job": job.to_dict(),
        "routing": {
            "heavy": body.heavy,
            "node": job.assigned_node or "local-master",
        },
    }


# ----------------------------------------------------------------------
# POST /api/v1/cloud/sync-vault  (Portão Biométrico -> HTTP 428)
# ----------------------------------------------------------------------
@cloud_router.post("/sync-vault", dependencies=AUTENTICADO)
def sync_vault(body: SyncVaultRequest, request: Request) -> Dict[str, Any]:
    """Força backup (HMAC-SHA256) ou restauração atômica do cofre financeiro."""
    runtime = _runtime(request)
    try:
        runtime.governance.ensure_critical_operation_allowed()
    except BiometricGateClosedError as exc:
        raise HTTPException(status_code=428, detail=str(exc)) from exc

    if body.action == "backup":
        try:
            report = runtime.vault.sync_financial_ledger()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"action": "backup", "report": report.to_dict()}

    try:
        report = runtime.vault.restore_financial_ledger()
    except Exception as exc:  # noqa: BLE001 - erro de integridade vira 409 explicítito
        raise HTTPException(status_code=409, detail=f"Restauração falhou: {exc}") from exc
    return {"action": "restore", "report": report.to_dict()}


# ----------------------------------------------------------------------
# POST /api/v1/cloud/biometric-gate (abre o portão para operações críticas)
# ----------------------------------------------------------------------
@cloud_router.post("/biometric-gate", dependencies=AUTENTICADO)
def open_biometric_gate(body: BiometricRequest, request: Request) -> Dict[str, Any]:
    """Abre o Portão Biométrico mediante token válido (hash SHA-256 verificado)."""
    governance = _governance(request)
    accepted = governance.open_biometric_gate(body.token)
    if not accepted:
        raise HTTPException(status_code=428, detail="Token biométrico inválido (428).")
    return {"biometric_gate_open": True, "state": governance.to_dict()}


# ----------------------------------------------------------------------
# GET /api/v1/cloud/jobs
# ----------------------------------------------------------------------
@cloud_router.get("/jobs")
def list_jobs(request: Request) -> Dict[str, Any]:
    """Lista os jobs (MissionTimelineView do APK Android)."""
    runtime = _runtime(request)
    return runtime.grid.mission_timeline()


# ----------------------------------------------------------------------
# GET /api/v1/cloud/agenda.ics — a agenda, sem Google Calendar nem Notion
# ----------------------------------------------------------------------
@cloud_router.get("/agenda.ics", dependencies=AUTENTICADO_POR_URL)
def agenda_ics(request: Request) -> Response:
    """Agenda da holding em iCalendar (RFC 5545), para subscrever no telefone.

    ## Porque esta rota existe

    O Google Calendar e o Notion não se ligaram, e o pedido foi explícito:
    resolver **sem** eles. Isto é a substituição, não um consolo: um feed
    `.ics` é lido nativamente pelo Google Calendar, pelo Apple Calendar e pelo
    Outlook. Quem subscrever o URL vê as aprovações pendentes e a hora do
    próximo ciclo no calendário que já abre todos os dias.

    Não há OAuth, não há conta de serviço, não há ecrã de consentimento e nada
    pode «ficar por ligar»: é um ficheiro de texto que qualquer cliente de
    calendário sabe ler.

    ## Leitura só

    Não escreve em calendário nenhum nem lê os do utilizador. Publica o que a
    holding tem por decidir e quando corre o próximo ciclo. Um feed de escrita
    exigiria OAuth e não está aqui — está dito, não escondido.
    """
    runtime = _runtime(request)
    eventos: list = []

    # 1. Aprovações pendentes: o que estava no Notion passa a estar no dia.
    try:
        estado = runtime.governance.to_dict()
        pendentes = list(estado.get("pending_approvals") or estado.get("approvals") or [])
    except Exception:  # pragma: no cover - governança em formato antigo
        pendentes = []
    if pendentes:
        eventos.extend(agenda_de_aprovacoes(pendentes))

    # 2. O próximo ciclo, para que «a holding está parada» se veja antes de
    #    ser um problema de três dias.
    eventos.append(agenda_do_ciclo())

    corpo = montar_ics(eventos, nome_calendario="Holding Autónoma")
    return Response(
        content=corpo,
        media_type="text/calendar; charset=utf-8",
        headers={
            # `inline`: alguns clientes recusam descarregar, outros recusam
            # abrir. Inline deixa o cliente decidir.
            "Content-Disposition": 'inline; filename="agenda.ics"',
            # Sem cache: uma aprovação decidida não pode continuar a aparecer
            # durante uma hora no telefone.
            "Cache-Control": "no-store, max-age=0",
        },
    )


# ----------------------------------------------------------------------
# Monitor de saúde estilo upptime/Uptime Kuma
# ----------------------------------------------------------------------
@cloud_router.get("/monitor")
def monitor_status(request: Request) -> Dict[str, Any]:
    """Status page: uptime %, latência e incidentes por alvo."""
    runtime = _runtime(request)
    return runtime.health.status_page()


@cloud_router.post("/monitor/check", dependencies=AUTENTICADO)
def monitor_check(request: Request) -> Dict[str, Any]:
    """Executa uma rodada de probes nos alvos monitorados."""
    runtime = _runtime(request)
    results = runtime.health.check_all()
    return {
        "checked": len(results),
        "results": [result.to_dict() for result in results],
        "summary": runtime.health.status_page()["summary"],
    }


# ----------------------------------------------------------------------
# Cost Guard: guardião do US$ 0.00/mês
# ----------------------------------------------------------------------
@cloud_router.get("/costs")
def cost_status(request: Request) -> Dict[str, Any]:
    """Orçamentos dos tiers gratuitos e custo projetado (sempre US$ 0.00)."""
    runtime = _runtime(request)
    return runtime.costs.status()


# ----------------------------------------------------------------------
# Notificações internas do workflow_engine (biblioteca notifier) -
# endpoints dedicados ficaram de fora da montagem enxuta.
# ----------------------------------------------------------------------


# ----------------------------------------------------------------------
# Workflows DAG (estilo n8n/Coolify pipelines)
# ----------------------------------------------------------------------
class WorkflowRunRequest(BaseModel):
    """Corpo de POST /api/v1/cloud/workflows/run."""

    workflow: Optional[str] = None
    definition: Optional[Dict[str, Any]] = None


@cloud_router.post("/workflows/run", dependencies=AUTENTICADO)
def run_workflow(body: WorkflowRunRequest, request: Request) -> Dict[str, Any]:
    """Executa um workflow embutido (revenue_pipeline) ou uma definição custom."""
    runtime = _runtime(request)
    from backend.cloud.workflow_engine import (
        REVENUE_PIPELINE_NAME,
        WorkflowDefinition,
        WorkflowError,
        revenue_pipeline,
    )

    try:
        if body.definition is not None:
            definition = WorkflowDefinition.from_dict(body.definition)
        elif body.workflow == REVENUE_PIPELINE_NAME:
            definition = revenue_pipeline()
        else:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Informe workflow='revenue_pipeline' ou uma definição "
                    "completa em 'definition'."
                ),
            )
        run = runtime.workflows.run(definition)
    except WorkflowError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"accepted": True, "run": run}


@cloud_router.get("/workflows")
def list_workflows(request: Request) -> Dict[str, Any]:
    """Histórico de execuções de workflows para a MissionTimeline."""
    runtime = _runtime(request)
    return {"runs": runtime.workflows.runs()}
