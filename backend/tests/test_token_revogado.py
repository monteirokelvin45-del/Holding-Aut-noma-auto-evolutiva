"""O token que esteve publicado em `ligacao.json` tem de deixar de servir.

`apk-token-publico` esteve num ficheiro público, à vista de qualquer pessoa.
Enquanto o servidor o aceitar, «o servidor está autenticado» é uma afirmação
falsa — e a rotação de token que a Fase 2 pede não aconteceu, porque ficaram
dois tokens válidos em vez de um.

Estes testes fixam a única coisa que torna a rotação real: o antigo dá 401.
"""

import pytest
from fastapi.testclient import TestClient

from backend import main as modulo
from backend.main import app

NOVO = "token-novo-de-teste-256-bits-abcdefghijklmnop"
ANTIGO = "apk-token-publico"


@pytest.fixture()
def cliente(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Cliente com o token novo configurado, como o servidor de produção."""
    anterior = modulo.settings.api_access_token
    object.__setattr__(modulo.settings, "api_access_token", NOVO)
    yield TestClient(app)
    object.__setattr__(modulo.settings, "api_access_token", anterior)


def test_token_antigo_e_recusado(cliente: TestClient):
    r = cliente.get("/auth/verificar", headers={"X-Automaton-Token": ANTIGO})
    assert r.status_code == 401, (
        "O token que esteve publicado em ligacao.json continua a ser aceite: "
        "a rotação não aconteceu."
    )
    assert "revogado" in r.json().get("detail", "").lower()


def test_token_novo_e_aceite(cliente: TestClient):
    r = cliente.get("/auth/verificar", headers={"X-Automaton-Token": NOVO})
    assert r.status_code == 200
    assert r.json().get("autenticado") is True


def test_sem_token_continua_401(cliente: TestClient):
    assert cliente.get("/auth/verificar").status_code == 401


def test_revogacao_nao_depende_da_configuracao(monkeypatch: pytest.MonkeyPatch):
    """Mesmo que o servidor seja configurado com o token antigo, ele não serve.

    O caminho fácil seria confiar em que ninguém volta a pôr o token antigo no
    ambiente. Isso é uma esperança, não um controlo: um deploy com a variável
    antiga repunha o problema em silêncio.
    """
    anterior = modulo.settings.api_access_token
    object.__setattr__(modulo.settings, "api_access_token", ANTIGO)
    try:
        cliente = TestClient(app)
    finally:
        object.__setattr__(modulo.settings, "api_access_token", anterior)
    r = cliente.get("/auth/verificar", headers={"X-Automaton-Token": ANTIGO})
    assert r.status_code == 401
    assert cliente.get("/health").status_code == 200


def test_lista_de_revogados_nao_esta_vazia():
    assert ANTIGO in modulo.TOKENS_REVOGADOS


def test_a_sonda_de_provedores_exige_token(cliente: TestClient):
    """Sondar gasta quota de provedores: não pode ser aberto a quem apareça."""
    assert cliente.post("/api/brain/sondar").status_code == 401
    assert (
        cliente.post(
            "/api/brain/sondar", headers={"X-Automaton-Token": ANTIGO}
        ).status_code
        == 401
    ), "o token revogado não pode gastar quota"


def test_a_sonda_devolve_estrutura_mesmo_sem_provedores(cliente: TestClient):
    """Com o token certo, a sonda responde e diz quantos estão vivos.

    Não se exige «vivos >= 1» aqui: os testes não têm rede por contrato. O que
    se exige é que a resposta distinga «nenhum vivo» de «não sei» — é essa
    distinção que o smoke de produção usa como critério.
    """
    r = cliente.post("/api/brain/sondar", headers={"X-Automaton-Token": NOVO})
    assert r.status_code == 200
    corpo = r.json()
    assert "nenhum_vivo" in corpo
    assert "vivos" in corpo and "total" in corpo
    assert isinstance(corpo["provedores"], list)
    assert corpo["nenhum_vivo"] == (corpo["vivos"] == 0)
