"""O `/health` tem de permitir PROVAR se o token do APK é o certo.

Contexto real (2026-12-08): o APK mostrava «token do APK inválido» ao carregar
em «Ciclo». Não havia forma de saber, de fora, qual dos lados estava errado —
o telemóvel tinha um token, o servidor exigia outro, e ninguém publicava nada
comparável. A app tentava adivinhar; o utilizador via um erro.

A partir daqui o servidor publica a **impressão** (sha256 truncado) do token
que exige. Nunca o token: o `/health` é público.

Estes testes existem para travar três regressões concretas:

  1. alguém «resolve» o problema devolvendo o token em claro no `/health`;
  2. a impressão muda de algoritmo (ou de tamanho) e o APK, que faz a mesma
     conta, passa a dizer sempre «não coincide» — pior que não verificar;
  3. a impressão deixa de acompanhar o token configurado (ficaria a dizer
     «coincide» com o token errado, que é o defeito original disfarçado).
"""

import hashlib

import pytest
from fastapi.testclient import TestClient

from backend.main import app


def _impressao_esperada(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]


@pytest.fixture()
def cliente():
    return TestClient(app)


@pytest.fixture()
def definir_token():
    """Troca o token em uso e GARANTE o restauro.

    `settings` é `frozen=True`, portanto `monkeypatch.setattr` rebenta com
    `FrozenInstanceError`. `object.__setattr__` contorna o congelamento, e é
    precisamente por o contornar que o restauro não pode depender de o teste
    chegar ao fim: um teste que falhe a meio deixaria o token de mentira a
    envenenar todos os outros. O `finally` dentro do `yield` resolve isso.
    """
    from backend.config.settings import settings as cfg

    anteriores = {}

    def aplicar(token: str):
        if "api_access_token" not in anteriores:
            anteriores["api_access_token"] = cfg.api_access_token
        object.__setattr__(cfg, "api_access_token", token)

    try:
        yield aplicar
    finally:
        for nome, valor in anteriores.items():
            object.__setattr__(cfg, nome, valor)


def test_health_publica_a_impressao_do_token_exigido(cliente, definir_token):
    definir_token("token-de-teste-forte-nao-revogado")

    resposta = cliente.get("/health")

    assert resposta.status_code == 200
    assert resposta.json()["token_exigido"] == _impressao_esperada("token-de-teste-forte-nao-revogado")


def test_health_nunca_devolve_o_token_em_claro(cliente, definir_token):
    """A impressão é pública; o segredo não.

    Este é o teste que impede a «correcção» fácil: devolver o token no /health
    faria tudo funcionar e expunha a credencial de escrita a quem quer que
    abrisse a app.
    """
    segredo = "segredo-que-nao-pode-sair-no-health"
    definir_token(segredo)

    corpo = cliente.get("/health").text

    assert segredo not in corpo
    assert _impressao_esperada(segredo) in corpo


def test_impressao_muda_quando_o_token_muda(cliente, definir_token):
    definir_token("um-token")
    primeiro = cliente.get("/health").json()["token_exigido"]

    definir_token("outro-token")
    segundo = cliente.get("/health").json()["token_exigido"]

    assert primeiro != segundo
    assert len(primeiro) == 12


def test_sem_token_configurado_a_impressao_e_vazia(cliente, definir_token):
    """Sem token, as rotas de escrita estão abertas — não há nada a comparar.

    Devolver uma impressão de string vazia faria a app achar que existe um
    token exigido e recusar-se a ligar a um servidor que aceita tudo.
    """
    definir_token("")

    assert cliente.get("/health").json()["token_exigido"] == ""


def test_impressao_do_token_e_hexadecimal_de_12_caracteres(definir_token):
    from backend.main import impressao_do_token

    definir_token("token-de-teste-forte-nao-revogado")

    valor = impressao_do_token()

    assert len(valor) == 12
    assert set(valor) <= set("0123456789abcdef")
    # Valor fixo: se este teste começar a falhar sem o token mudar, o algoritmo
    # mudou — e o APK também tem de mudar, no mesmo dia e com o mesmo valor.
    #
    # `f9dc3f3b29f8` era a impressão de `apk-token-publico`, que ficou REVOGADO
    # na Fase 2 (esteve num ficheiro público). O valor fixo passa a ser o de um
    # token que não está na lista de revogados: o objectivo do teste é fixar o
    # algoritmo, não guardar o token que está em produção.
    assert valor == "7ad6d7da4391"


# ---------------------------------------------------------------------------
# /auth/verificar — a prova de credencial que NÃO tem efeitos
# ---------------------------------------------------------------------------
# O que aconteceu sem esta rota (2026-12-08 10:11:59, produção): a sonda de
# token provava a credencial com `POST /cycle/run` de corpo vazio e com
# `POST /kill-switch/engage`. O primeiro criou o ciclo `cyc_20261208T101159`;
# o segundo engatilhou a paragem de emergência da holding. Ambos devolveram
# 200, e a sonda leu «token aceite» — que era verdade, e irrelevante: o custo
# da verificação era maior do que o problema que ela media.


def test_auth_verificar_aceita_o_token_certo(cliente, definir_token):
    definir_token("token-de-teste-forte-nao-revogado")

    resposta = cliente.get(
        "/auth/verificar", headers={"X-Automaton-Token": "token-de-teste-forte-nao-revogado"}
    )

    assert resposta.status_code == 200
    assert resposta.json()["autenticado"] is True


def test_auth_verificar_recusa_sem_token(cliente, definir_token):
    definir_token("token-de-teste-forte-nao-revogado")

    assert cliente.get("/auth/verificar").status_code == 401


def test_auth_verificar_recusa_token_errado(cliente, definir_token):
    definir_token("token-de-teste-forte-nao-revogado")

    resposta = cliente.get(
        "/auth/verificar", headers={"X-Automaton-Token": "outro"}
    )

    assert resposta.status_code == 401


def test_auth_verificar_nao_altera_estado(cliente, definir_token, monkeypatch):
    """A prova não pode correr ciclos nem mexer no kill switch.

    Este teste é o que impede o regresso: se alguém «simplificar» esta rota
    para reutilizar o caminho do ciclo, o teste falha antes de o efeito
    chegar a produção.
    """
    from backend.core.security_guard import kill_switch

    definir_token("token-de-teste-forte-nao-revogado")
    antes = kill_switch.status()["engaged"]

    def nao_pode_ser_chamado(*args, **kwargs):
        raise AssertionError(
            "a verificação de credencial correu um ciclo ou mexeu no kill switch"
        )

    monkeypatch.setattr("backend.main.ceo.run_cycle", nao_pode_ser_chamado)
    monkeypatch.setattr(kill_switch, "engage", nao_pode_ser_chamado)

    resposta = cliente.get(
        "/auth/verificar", headers={"X-Automaton-Token": "token-de-teste-forte-nao-revogado"}
    )

    assert resposta.status_code == 200
    assert kill_switch.status()["engaged"] == antes


def test_cycle_run_com_corpo_vazio_e_aceite_nao_rejeitado(cliente, definir_token):
    """A premissa errada que causou o estrago, fixada como teste.

    A sonda assumia que `{}` em `/cycle/run` dava 422 porque os campos seriam
    obrigatórios. Não são: `force_scan` e `produce` têm valores por omissão.
    Um pedido vazio é válido e corre um ciclo. Se este teste começar a falhar
    com 422, alguém tornou os campos obrigatórios — e aí a documentação toda
    sobre «como provar um token» tem de ser revista, não só o teste.
    """
    definir_token("")
    from backend.main import CycleRequest

    pedido = CycleRequest.model_validate({})

    assert pedido.force_scan is False
    assert pedido.produce is True
