"""App FastAPI principal da Automaton Cloud (AI Automaton Corp).

Monta o CloudRuntime (módulos 1-3) e registra o router /api/v1/cloud (módulo 5).
Execução: uvicorn backend.api.main:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import FastAPI

from backend.api.cloud_routes import cloud_router
from backend.cloud.runtime import CloudRuntime

__all__ = ["create_app", "app"]


def create_app(runtime: Optional[CloudRuntime] = None) -> FastAPI:
    """Fábrica de aplicação com injeção de runtime (usada pelos testes)."""
    application = FastAPI(
        title="Automaton Cloud API",
        description=(
            "Nuvem Híbrida Distribuída de Custo Zero (US$ 0.00/mês) da "
            "AI Automaton Corp - Grounding: Moçambique | MZN | USD."
        ),
        version="1.0.0",
    )
    application.state.runtime = runtime or CloudRuntime.build()
    application.include_router(cloud_router)

    @application.get("/healthz", tags=["health"])
    def healthz() -> Dict[str, Any]:
        """Health-check raiz do nó mestre local."""
        state: CloudRuntime = application.state.runtime
        return {
            "status": "ok",
            "node": "local-master",
            "kill_switch_active": state.governance.kill_switch_active,
            "biometric_gate_open": state.governance.biometric_gate_open,
        }

    return application


app = create_app()
