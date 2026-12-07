"""Autenticação dos routers montados — a falha que a auditoria encontrou.

## O que estava mal

O `main.py` protege as suas próprias rotas com `Depends(require_token)`. Mas um
`APIRouter` montado com `include_router` **não herda as dependências do app**.
Resultado, medido com `API_ACCESS_TOKEN` definido:

    POST /api/v1/server/tasks/enqueue   sem token -> 202  (enfileirou trabalho)
    POST /api/v1/server/state/restore   sem token -> 428  (chegou ao portão)
    POST /api/v1/cloud/sync-vault       sem token -> 428  (chegou ao portão)
    POST /api/v1/cloud/dispatch         sem token -> 422  (só faltava o corpo)

Ou seja: qualquer pessoa na internet podia enfileirar trabalho na holding,
pedir backup do cofre financeiro, e chegar ao portão biométrico — que é uma
barreira de *governança*, não de *identidade*, e com a governança em modo
aberto deixa passar.

## Porque estes testes existem

Um teste que só verifica o caminho feliz («com token, 202») não apanha isto.
O que apanha é a asserção desagradável: **sem token, tem de ser 401**. Esta é a
primeira coisa que um atacante tenta.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

TOKEN = "token-de-auditoria-123"



def _definir(**valores):
    """Escreve numa dataclass congelada e devolve o restaurador.

    ``settings`` é ``frozen=True``: ``monkeypatch.setattr`` lança
    ``FrozenInstanceError``. ``object.__setattr__`` contorna-o, mas salta a
    protecção — por isso o restauro tem de ser explícito e garantido, senão o
    token fica a «tok» para o resto da sessão e envenena testes alheios.
    """
    from backend.config.settings import settings

    anteriores = {nome: getattr(settings, nome) for nome in valores}
    for nome, valor in valores.items():
        object.__setattr__(settings, nome, valor)

    def restaurar():
        for nome, valor in anteriores.items():
            object.__setattr__(settings, nome, valor)

    return restaurar


def _app():
    """App com os dois routers reais montados.

    Não se usa `importlib.reload(backend.main)`: recarregar o `main` re-regista
    as rotas e a app fica com duplicados (404 em caminhos que existem). Montar
    os routers à mão reproduz o caso que importa — um router montado num app —
    sem arrastar o `main` inteiro.
    """
    from backend.api.cloud_routes import cloud_router
    from backend.api.server_routes import servidor_router

    app = FastAPI()
    app.include_router(servidor_router)
    app.include_router(cloud_router)
    return app


@pytest.fixture()
def app_com_token(tmp_path):
    """App com token configurado e um servidor dedicado real sobre tmp_path."""
    from backend.server.runtime import ServidorRuntime

    restaurar = _definir(api_access_token=TOKEN, vault_dir=tmp_path)
    app = _app()
    runtime = ServidorRuntime(tmp_path / "srv")
    app.state.servidor = runtime
    try:
        yield app
    finally:
        restaurar()
        runtime.fila.fechar()


def _rotas_de_escrita():
    return [
        ("/api/v1/server/tasks/enqueue", {"nome": "replicar"}),
        ("/api/v1/server/state/backup", {"motivo": "auditoria"}),
        ("/api/v1/server/state/restore", {"confirmar": True}),
        ("/api/v1/cloud/dispatch", {}),
        ("/api/v1/cloud/sync-vault", {}),
        ("/api/v1/cloud/monitor/check", {}),
    ]


def test_sem_token_nenhuma_escrita_passa(app_com_token) -> None:
    """A asserção central: 401, não 202, não 428, não 422."""
    cliente = TestClient(app_com_token)
    falhas = []
    for rota, corpo in _rotas_de_escrita():
        codigo = cliente.post(rota, json=corpo).status_code
        if codigo != 401:
            falhas.append(f"{rota} -> {codigo}")
    assert not falhas, "rotas de escrita sem autenticação: " + "; ".join(falhas)


def test_token_errado_e_recusado(app_com_token) -> None:
    cliente = TestClient(app_com_token)
    resposta = cliente.post(
        "/api/v1/server/tasks/enqueue",
        json={"nome": "replicar"},
        headers={"X-Automaton-Token": "token-errado"},
    )
    assert resposta.status_code == 401


def test_com_token_certo_a_rota_chega_ao_handler(app_com_token, monkeypatch, tmp_path) -> None:
    """401 não pode ser a resposta a tudo: com token, a lógica corre."""
    from fastapi import FastAPI

    from backend.api.server_routes import servidor_router
    from backend.server.runtime import ServidorRuntime

    app = FastAPI()
    app.include_router(servidor_router)
    runtime = ServidorRuntime(tmp_path / "srv")
    app.state.servidor = runtime
    try:
        cliente = TestClient(app)
        resposta = cliente.post(
            "/api/v1/server/tasks/enqueue",
            json={"nome": "replicar"},
            headers={"X-Automaton-Token": TOKEN},
        )
        assert resposta.status_code == 202
        assert resposta.json()["aceite"] is True
    finally:
        runtime.fila.fechar()


def test_leitura_continua_aberta(app_com_token) -> None:
    """O APK tem de conseguir ver o estado sem token, senão não mostra nada."""
    cliente = TestClient(app_com_token)
    resposta = cliente.get("/api/v1/server/health")
    assert resposta.status_code == 200
    assert resposta.json()["ok"] is True


def test_webhook_de_pagamento_nao_exige_token(app_com_token) -> None:
    """Quem chama é o PayPal, que não tem o token do APK.

    A prova dele é o HMAC sobre o corpo — e, sem segredo configurado, a
    resposta diz `assinatura_verificada: false` em vez de fingir uma
    verificação que não houve.
    """
    cliente = TestClient(app_com_token)
    resposta = cliente.post(
        "/api/v1/server/webhooks/payment",
        json={"provider": "paypal", "amount": 10, "currency": "USD"},
    )
    assert resposta.status_code != 401


def test_sem_token_configurado_o_dev_nao_fica_bloqueado(monkeypatch, tmp_path) -> None:
    """Em desenvolvimento (sem token), a API continua utilizável.

    Fail-open é deliberado e já é o comportamento do `main.py`: um ambiente
    local sem token não pode obrigar a inventar um.
    """
    from backend.server.runtime import ServidorRuntime

    restaurar = _definir(api_access_token="", vault_dir=tmp_path)
    app = _app()
    runtime = ServidorRuntime(tmp_path / "srv")
    app.state.servidor = runtime
    try:
        cliente = TestClient(app)
        # Sem token configurado, a rota chega ao handler (202).
        codigo = cliente.post(
            "/api/v1/server/tasks/enqueue", json={"nome": "replicar"}
        ).status_code
        assert codigo == 202
    finally:
        restaurar()
        runtime.fila.fechar()
