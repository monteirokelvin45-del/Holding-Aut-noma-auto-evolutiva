"""Compatibilidade: a aplicação vive em ``backend.main``, e só aí.

O ramo da ilha servia a cloud como uma aplicação FastAPI própria. Isso deixou
o repositório com duas aplicações: uma com as 80 rotas do produto e o APK, e
outra com a cloud — e nada a ligá-las.

A montagem certa é uma só aplicação, com o router da cloud incluído. Este
módulo existe apenas para que os testes da cloud (escritos quando ela era uma
app separada) continuem a funcionar sem reescrever 900 linhas de teste: eles
pedem ``create_app``, e recebem a app verdadeira.
"""

from __future__ import annotations

from typing import Optional

from fastapi import FastAPI

from backend.api.cloud_routes import cloud_router
from backend.cloud.runtime import CloudRuntime

# ``app`` não entra em ``__all__``: é construída por ``__getattr__`` e um
# ``from backend.api.main import *`` falharia com ImportError. Quem a quer,
# pede-a pelo nome.
__all__ = ["create_app"]


def create_app(runtime: Optional[CloudRuntime] = None) -> FastAPI:
    """App mínima com o router da cloud, para testes isolados.

    Não é a app de produção — essa é ``backend.main.app``. Esta serve para que
    um teste possa injectar um ``CloudRuntime`` com os seus duplos (dispatcher
    falso, monitor com valores fixos) sem tocar no produto.
    """
    application = FastAPI(
        title="Automaton Cloud API (isolada)",
        description=(
            "Superfície da Automaton Cloud usada pelos testes. Em produção "
            "estas rotas vivem dentro de backend.main.app."
        ),
        version="2.0.0",
    )
    application.state.runtime = runtime or CloudRuntime.build()
    application.include_router(cloud_router)

    @application.get("/healthz", tags=["health"])
    def healthz() -> dict:
        """Health-check do nó mestre local."""
        state: CloudRuntime = application.state.runtime
        return {
            "status": "ok",
            "node": "local-master",
            "kill_switch_active": state.governance.kill_switch_active,
            "biometric_gate_open": state.governance.biometric_gate_open,
        }

    return application


def __getattr__(name: str):
    """``app`` construída só quando alguém a pede.

    A versão anterior tinha ``app = create_app()`` no fim do módulo. Isso
    construía um ``CloudRuntime`` **no import**, com ``root_dir="."`` — e o
    construtor do cofre escreve um ``storage/cloud_vault/.hmac_key`` no
    directório corrente. Ou seja: importar este módulo (ou qualquer teste que o
    importasse) sujava a raiz do repositório com uma chave de assinatura. Uma
    chave de cofre que aparece na raiz do repo por efeito secundário de um
    ``import`` é o tipo de coisa que acaba commitada.

    Agora a app só nasce quando é pedida, e o ``.gitignore`` cobre ``storage/``
    como segunda linha de defesa.
    """
    if name == "app":
        app = create_app()
        globals()["app"] = app  # memoiza: construída uma vez
        return app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

