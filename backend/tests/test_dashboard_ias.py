"""O dashboard mostra o que interessa ao dono — incluindo o que está parado.

Estes testes existem por causa de uma confusão concreta: a holding podia estar
parada há três dias, com dezenas de tarefas à espera de um modelo que não
existe, e o ``/system/status`` dizia «ok». O tesouro dizia US$ 0, o widget dizia
«LIVRE», e nada distinguia «nada por fazer» de «nada a acontecer».

O que se fixa aqui:

  1. O bloco ``ias`` existe no dashboard.
  2. Nunca sondado não é o mesmo que vivo: o veredicto é ``nao_sondado``.
  3. Uma sonda que encontrou tudo morto aparece como morto, com o motivo.
  4. A fila aparece, incluindo quantos trabalhos esperam por um LLM.
  5. O bloco nunca rebenta o dashboard — se a fila estiver ilegível, o APK
     continua a ter tesouro, aprovações e kill switch.
"""

from __future__ import annotations

import pytest

from backend.governance import ceo_orchestrator as orq
from backend.governance.ceo_orchestrator import _estado_ias_seguro


@pytest.fixture()
def isolado(monkeypatch: pytest.MonkeyPatch):
    """Isola o módulo de qualquer estado real do processo."""
    import backend.main as m

    monkeypatch.setattr(m, "_ultimo_relatorio_ia", None, raising=False)
    return m


def test_o_dashboard_tem_um_bloco_de_ias(isolado):
    """Sem isto, `ias` seria um campo que ninguém sabe se existe."""
    estado = _estado_ias_seguro()

    assert set(estado) >= {"vigia", "fila"}
    assert "veredicto" in estado["vigia"]
    assert "por_fazer" in estado["fila"]


def test_nunca_sondado_nao_e_o_mesmo_que_vivo(isolado):
    """O defeito original: cinco provedores «pronto» que ninguém testou.

    Com zero sondagens feitas, a resposta honesta é «não sei». Um veredicto
    «ok» aqui faria o dono acreditar em texto que é heurística local.
    """
    estado = _estado_ias_seguro()

    assert estado["vigia"]["veredicto"] == "nao_sondado"
    assert estado["vigia"]["sondas"] == []
    assert "heurística" in estado["vigia"]["nota"].lower()


def test_ias_mortas_aparecem_como_mortas(isolado, monkeypatch):
    """Se a sonda correu e tudo caiu, o dashboard tem de o dizer.

    É o caso real deste ambiente: os provedores sem chave são bloqueados por
    TLS. O sistema continua a funcionar, mas o que escreve não é raciocínio de
    um modelo — e isso tem de estar à vista no topo do app.
    """
    isolado._ultimo_relatorio_ia = {
        "veredicto": "sem_llm",
        "sondas": [
            {"nome": "llm7", "estado": "morto", "latencia_ms": 3851.6},
            {"nome": "pollinations", "estado": "morto", "latencia_ms": 3481.5},
        ],
        "nota": "Nenhum provedor respondeu; a saída é heurística local.",
    }

    estado = _estado_ias_seguro()

    assert estado["vigia"]["veredicto"] == "sem_llm"
    assert len(estado["vigia"]["sondas"]) == 2
    assert {s["estado"] for s in estado["vigia"]["sondas"]} == {"morto"}
    assert estado["vigia"]["sondas"][0]["nome"] == "llm7"


def test_a_fila_aparece_no_dashboard(isolado, monkeypatch):
    """Trabalho adiado por falta de LLM tem de ser visível no topo.

    Uma fila de 12 tarefas à espera de um modelo é a diferença entre «a
    holding não tem nada para fazer» e «a holding está bloqueada».
    """
    resumo = {
        "total": 12,
        "por_fazer": 9,
        "por_estado": {"adiado": 12},
        "adiados_por_falta_de_llm": 12,
    }

    class FilaFalsa:
        def resumo(self) -> dict:
            return resumo

    monkeypatch.setattr(isolado, "_fila_de_trabalho", lambda: FilaFalsa())

    estado = _estado_ias_seguro()

    assert estado["fila"]["por_fazer"] == 9
    assert estado["fila"]["adiados_por_falta_de_llm"] == 12


def test_a_fila_ilegivel_nao_derruba_o_dashboard(isolado, monkeypatch):
    """Um ficheiro de fila corrompido não pode apagar o tesouro do APK.

    O dono prefere ver «indeterminado» ao lado de um saldo certo, a ver um erro
    500 e nenhum saldo de todo.
    """

    def rebenta():
        raise OSError("disco cheio")

    monkeypatch.setattr(isolado, "_fila_de_trabalho", rebenta)

    estado = _estado_ias_seguro()

    assert estado["vigia"]["veredicto"] == "indeterminado"
    assert "erro" in estado
    assert "OSError" in estado["erro"]


def test_o_status_completo_nao_rebenta_com_o_bloco_novo():
    """O caminho real: `/system/status` monta o dashboard inteiro.

    Este é o teste que teria apanhado um `NameError` na função auxiliar — que
    é literalmente o que aconteceu ao escrevê-la, e só se viu ao chamar a rota.
    """
    from fastapi.testclient import TestClient

    import backend.main as m

    resposta = TestClient(m.app).get("/system/status")

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert "ias" in corpo
    assert "cloud" in corpo
    # O que já existia não pode ter desaparecido.
    assert {"kill_switch", "treasury", "approvals", "portfolio"} <= set(corpo)
