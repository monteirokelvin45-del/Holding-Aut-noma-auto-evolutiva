"""Testes da montagem da Automaton Cloud dentro da app do produto.

O que estes testes protegem não é a cloud (que tem testes próprios vindos do
ramo da ilha, em ``test_automaton_cloud.py``). É a **junção** — o único sítio
onde as duas metades podem partir uma à outra:

1. a app do produto continua a responder às rotas do produto;
2. as rotas da cloud respondem no mesmo processo;
3. um «Congelar» no telemóvel pára também o despacho para a cloud;
4. uma cloud que não arranca **não** derruba o produto, e diz porquê.
"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from backend.cloud.governance_bridge import BridgedGovernanceState
from backend.core.security_guard import KillSwitch


@pytest.fixture()
def app_mod():
    """Importa ``backend.main`` com um vault temporário (não toca em dados reais)."""
    import backend.main as m

    importlib.reload(m)
    return m


# ---------------------------------------------------------------- a montagem
def test_cloud_montada_na_app_do_produto(app_mod):
    """A cloud faz parte da app do produto, não de uma app paralela."""
    assert app_mod.cloud_erro_arranque is None, (
        f"a cloud não montou: {app_mod.cloud_erro_arranque}"
    )
    rotas = set(app_mod.app.openapi()["paths"])
    assert "/api/v1/cloud/status" in rotas
    assert "/api/v1/cloud/costs" in rotas


def test_rotas_do_produto_continuam_a_existir(app_mod):
    """O ponto da montagem: os dois mundos no mesmo processo.

    Se este teste falhar, alguém voltou a pôr a cloud como app separada — que é
    exactamente o erro que o ramo da ilha cometeu (82 rotas → 1).
    """
    # O schema OpenAPI é a fonte estável (``app.routes`` mudou de forma entre
    # versões do FastAPI: routers incluídos passaram a ser ``_IncludedRouter``).
    rotas = set(app_mod.app.openapi()["paths"])
    for rota_do_produto in ("/system/status", "/health"):
        assert rota_do_produto in rotas, f"rota do produto desapareceu: {rota_do_produto}"


def test_system_status_publica_o_estado_da_cloud(app_mod):
    with TestClient(app_mod.app) as c:
        r = c.get("/system/status")
        assert r.status_code == 200
        cloud = r.json()["cloud"]
        assert cloud["estado"] == "montada", cloud
        assert set(cloud["subsistemas"]) == {
            "compute_grid",
            "storage_vault",
            "cost_guard",
            "health_monitor",
            "workflow_engine",
        }


# ------------------------------------------------- a ponte de governança
def test_kill_switch_do_produto_manda_na_cloud(tmp_path):
    """O teste que justifica a ponte inteira.

    Activa-se a trava **pelo produto** e verifica-se que a cloud a vê. Sem a
    ponte, ``GovernanceState`` teria a sua própria bandeira a ``False`` e o
    grid continuaria a despachar trabalho depois de o dono ter congelado tudo.
    """
    ks = KillSwitch(state_path=tmp_path / "emergency_stop.json")
    gov = BridgedGovernanceState(ks)

    assert gov.kill_switch_active is False
    ks.engage(reason="pânico no telemóvel", actor="dono")

    assert gov.kill_switch_active is True
    assert gov.kill_switch_reason == "pânico no telemóvel"


def test_congelar_pela_cloud_congela_o_produto(tmp_path):
    """A recíproca: a cloud não pode ser uma porta lateral para o dinheiro."""
    ks = KillSwitch(state_path=tmp_path / "emergency_stop.json")
    gov = BridgedGovernanceState(ks)

    gov.activate_kill_switch("ordem da cloud")
    assert ks.status()["engaged"] is True

    gov.deactivate_kill_switch("já passou")
    assert ks.status()["engaged"] is False


def test_dispatch_bloqueado_com_a_trava_do_produto_activa(tmp_path):
    from backend.core.governance import KillSwitchActiveError

    ks = KillSwitch(state_path=tmp_path / "emergency_stop.json")
    gov = BridgedGovernanceState(ks)
    gov.ensure_cloud_dispatch_allowed()  # não levanta

    ks.engage(reason="teste", actor="teste")
    with pytest.raises(KillSwitchActiveError):
        gov.ensure_cloud_dispatch_allowed()


def test_nao_se_pode_escrever_na_bandeira_derivada(tmp_path):
    """Escrever ``kill_switch_active`` criaria uma segunda verdade.

    Um atributo que parece um campo mas é derivado é o tipo de armadilha que
    passa despercebida seis meses. Falhar alto é melhor.
    """
    ks = KillSwitch(state_path=tmp_path / "emergency_stop.json")
    gov = BridgedGovernanceState(ks)
    with pytest.raises(AttributeError, match="derivado"):
        gov.kill_switch_active = True


# ------------------------------------------- a cloud em baixo não derruba o produto
def test_cloud_em_baixo_nao_derruba_o_produto(app_mod):
    """Simula a avaria de arranque e confirma que o produto responde à mesma."""
    app_mod.app.state.runtime = None
    app_mod.app.state.cloud_erro_arranque = "OSError: sem espaço em disco"
    try:
        with TestClient(app_mod.app) as c:
            r = c.get("/system/status")
            assert r.status_code == 200, "o produto morreu por causa da cloud"
            cloud = r.json()["cloud"]
            assert cloud["estado"] == "falhou"
            assert "sem espaço" in cloud["erro"]
    finally:
        app_mod._montar_cloud(app_mod.app)


def test_importar_a_app_nao_escreve_na_raiz_do_repositorio(app_mod):
    """Um ``import`` não pode deixar lixo — e muito menos uma chave.

    A primeira versão desta montagem chamava ``CloudRuntime.build()`` com o
    valor por omissão (``root_dir="."``), e o construtor do cofre escreve
    ``storage/cloud_vault/.hmac_key`` no directório corrente. O resultado era
    uma chave de assinatura de 32 bytes a nascer na raiz do repositório sempre
    que se importava ``backend.main`` — esteve prestes a ser commitada.

    Este teste é barato e falha alto se o valor por omissão voltar a ser usado.
    """
    from pathlib import Path

    raiz_do_repo = Path(__file__).resolve().parents[2]
    for nome_proibido in ("storage", "state"):
        caminho = raiz_do_repo / nome_proibido
        assert not caminho.exists(), (
            f"importar a app criou {caminho} na raiz do repositório. "
            "O CloudRuntime precisa de um root_dir explícito."
        )
