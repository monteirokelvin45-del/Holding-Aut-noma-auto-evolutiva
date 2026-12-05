"""A fila que impede o sistema de inventar trabalho.

O defeito que isto previne é subtil e caro: um trabalho que não consegue um LLM
é marcado como feito, e o resultado — texto heurístico — entra no cofre ou na
loja como se fosse trabalho de um modelo. Cada teste aqui protege um aspecto
dessa promessa.

O caso central é ``test_trabalho_sem_llm_e_adiado_e_nao_inventado``: se algum
dia alguém "simplificar" a fila para devolver string vazia, é ali que falha.
"""

from __future__ import annotations

import json

import pytest

from backend.cloud.fila_persistente import (
    EstadoTrabalho,
    FilaPersistente,
    PrecisaDeLLM,
    Trabalho,
)


@pytest.fixture()
def fila(tmp_path):
    return FilaPersistente(tmp_path / "fila" / "estado.json", max_tentativas=2)


# ------------------------------------------------------------- persistência
def test_o_trabalho_sobrevive_ao_processo(fila, tmp_path):
    """O ponto inteiro: um runner efémero não pode levar trabalho consigo."""
    trabalho = fila.enfileirar("publicar_produto", {"sku": "guia-01"})

    # Simula um reinício: objecto novo, mesmo ficheiro.
    outra = FilaPersistente(tmp_path / "fila" / "estado.json")
    pendentes = outra.por_fazer()

    assert len(pendentes) == 1
    assert pendentes[0].id == trabalho.id
    assert pendentes[0].payload == {"sku": "guia-01"}


def test_a_gravacao_e_atomica_e_nao_deixa_temporarios(fila, tmp_path):
    fila.enfileirar("a")
    fila.enfileirar("b")
    temporarios = list((tmp_path / "fila").glob("*.tmp"))
    assert temporarios == [], "ficou um .tmp para trás"


def test_ficheiro_corrompido_nao_derruba_a_fila(tmp_path):
    caminho = tmp_path / "estado.json"
    caminho.write_text("{isto nao e json", encoding="utf-8")

    fila = FilaPersistente(caminho)
    assert fila.por_fazer() == []
    # O dano fica ao lado, para se poder olhar para ele.
    assert (tmp_path / "estado.corrompido").exists()


# ------------------------------------------- o caso central: não inventar
def test_trabalho_sem_llm_e_adiado_e_nao_inventado(fila):
    """Sem LLM, o trabalho volta à fila. Não é marcado como feito.

    Este é o teste que justifica o módulo. Um handler que levanta
    ``PrecisaDeLLM`` não produz resultado nenhum — e isso é o comportamento
    correcto: melhor uma ausência declarada do que um texto inventado com ar
    de sucesso.
    """

    def handler(trabalho):
        raise PrecisaDeLLM("nenhum provedor respondeu à pergunta de controlo")

    trabalho = fila.enfileirar("escrever_copy", {"produto": "guia"})
    desfechos = fila.processar(handler)

    assert desfechos == {"concluido": 0, "adiado": 1, "falhado": 0}

    (registado,) = fila.todos()
    assert registado.estado == EstadoTrabalho.ADIADO
    assert registado.resultado is None, "um trabalho adiado não pode ter resultado"
    assert "llm" in registado.motivo.lower()
    assert registado.id == trabalho.id


def test_o_trabalho_adiado_volta_a_ser_tentado(fila):
    """Adiar não é desistir: quando o LLM volta, o trabalho corre."""
    chamadas = {"n": 0}

    def handler(trabalho):
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            raise PrecisaDeLLM("sem provedor")
        return {"texto": "copy escrita"}

    fila.enfileirar("escrever_copy")
    assert fila.processar(handler)["adiado"] == 1
    assert len(fila.por_fazer()) == 1

    assert fila.processar(handler)["concluido"] == 1
    (registado,) = fila.todos()
    assert registado.estado == EstadoTrabalho.CONCLUIDO
    assert registado.resultado == {"texto": "copy escrita"}


def test_desiste_ao_fim_das_tentativas_e_diz_porque(fila):
    """Desistir em silêncio é o que se quer evitar.

    A fila tem ``max_tentativas=2`` nesta fixture. À segunda, o estado passa a
    FALHADO e o motivo diz que desistiu — o dono consegue ver que houve um
    trabalho que nunca foi feito.
    """

    def handler(trabalho):
        raise PrecisaDeLLM("sem provedor")

    fila.enfileirar("tarefa_teimosa")
    fila.processar(handler)
    fila.processar(handler)

    (registado,) = fila.todos()
    assert registado.estado == EstadoTrabalho.FALHADO
    assert "desistiu" in registado.motivo
    assert fila.por_fazer() == []


# ------------------------------------------------------- erros que não são LLM
def test_erro_comum_marca_falhado_com_o_motivo(fila):
    """Um ``TypeError`` não é falta de LLM: é um bug, e tem de aparecer."""

    def handler(trabalho):
        raise TypeError("payload sem 'items'")

    fila.enfileirar("llm_batch", {"oops": True})
    desfechos = fila.processar(handler)

    assert desfechos["falhado"] == 1
    (registado,) = fila.todos()
    assert registado.estado == EstadoTrabalho.FALHADO
    assert "TypeError" in registado.motivo
    assert "items" in registado.motivo


def test_uma_excepcao_no_handler_nao_para_a_fila(fila):
    """O segundo trabalho tem de correr mesmo que o primeiro rebente."""

    def handler(trabalho):
        if trabalho.tipo == "rebenta":
            raise RuntimeError("boom")
        return {"ok": True}

    fila.enfileirar("rebenta")
    fila.enfileirar("corre")
    desfechos = fila.processar(handler)

    assert desfechos == {"concluido": 1, "adiado": 0, "falhado": 1}


# ------------------------------------------------------------------ resumo
def test_o_resumo_conta_os_adiados_por_falta_de_llm(fila):
    """O número que o dono precisa de ver: quantos estão à espera de um modelo."""
    fila.enfileirar("a")
    fila.enfileirar("b")

    def handler(trabalho):
        raise PrecisaDeLLM("sem provedor")

    fila.processar(handler, limite=1)

    resumo = fila.resumo()
    assert resumo["total"] == 2
    assert resumo["por_fazer"] == 2  # uma pendente + uma adiada
    assert resumo["adiados_por_falta_de_llm"] == 1


def test_o_ficheiro_ficou_json_legivel(fila, tmp_path):
    """Um ficheiro de estado que não se lê a olho não serve de auditoria."""
    fila.enfileirar("inspecionavel", {"campo": "valor"})
    dados = json.loads((tmp_path / "fila" / "estado.json").read_text(encoding="utf-8"))
    assert dados[0]["tipo"] == "inspecionavel"
    assert dados[0]["estado"] == EstadoTrabalho.PENDENTE


def test_trabalho_serializa_e_volta_igual():
    original = Trabalho(tipo="x", payload={"a": 1}, max_tentativas=5)
    copia = Trabalho.from_dict(original.to_dict())
    assert copia.id == original.id
    assert copia.payload == {"a": 1}
    assert copia.max_tentativas == 5


# ------------------------------------------------------------- o endpoint
def test_o_endpoint_mostra_o_trabalho_parado():
    """O contrato público: quantos trabalhos esperam, e porquê."""
    from fastapi.testclient import TestClient

    import backend.main as m

    with TestClient(m.app) as cliente:
        dados = cliente.get("/ia/fila").json()

    assert {"total", "por_fazer", "adiados_por_falta_de_llm"} <= set(dados)
    assert isinstance(dados["total"], int)
    assert "exemplos_adiados" in dados


def test_o_endpoint_nao_rebenta_sem_ficheiro():
    """Sem fila ainda, devolve zeros honestos — não 404, não 500."""
    from fastapi.testclient import TestClient

    import backend.main as m

    with TestClient(m.app) as cliente:
        resposta = cliente.get("/ia/fila")

    assert resposta.status_code == 200
    assert resposta.json()["total"] >= 0
