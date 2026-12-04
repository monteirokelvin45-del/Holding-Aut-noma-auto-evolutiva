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

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from backend.core.governance import (
    BiometricGateClosedError,
    GovernanceState,
    KillSwitchActiveError,
)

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
@cloud_router.post("/dispatch")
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
@cloud_router.post("/sync-vault")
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
@cloud_router.post("/biometric-gate")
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
