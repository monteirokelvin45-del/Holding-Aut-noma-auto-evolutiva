"""Cassettes de LLM: testar a IA sem modelo e sem rede.

Comparar com o crewAI mostrou o que faltava aqui: eles têm 242 cassettes em
`lib/crewai/tests/cassettes`. Os testes de LLM deles exercitam o caminho
real (prompt entra, resposta sai) sem depender de haver modelo. Os nossos
não — no CI, o teste do motor via sempre o stub, e um teste que só vê o
stub está a testar o stub, não a IA.
"""

from __future__ import annotations

import json

import pytest

from backend.core import llm_cassettes as cap


def test_modo_por_omissao_e_desligado(tmp_path, monkeypatch):
    """Sem nada forçado, o modo vem do settings e é `desligado`.

    Este teste exigiu `auto` durante meses, e `auto` era o comportamento
    correcto para o problema que existia então (o limite da pollinations a
    fazer a mesma pergunta duas vezes pagar duas). Deixou de ser correcto
    quando se descobriu que `auto`, somado ao directório por omissão
    `backend/tests/cassettes`, punha a produção a ler fixtures de teste.
    A asserção mudou porque a MEDIÇÃO mudou, não porque o teste incomodava.
    """
    monkeypatch.setattr(cap, "DIR_PADRAO", tmp_path)
    monkeypatch.delenv("LLM_CASSETTES_MODE", raising=False)
    monkeypatch.setitem(cap._estado, "modo", None)  # type: ignore[attr-defined]
    # Era `auto`. Passou a `desligado` depois de a auditoria encontrar a
    # produção a servir-se das fixtures de `backend/tests/cassettes` — o ciclo
    # criou um smoke test com a ideia de uma cassette. Um cache ligado por
    # omissão tem de ser pedido, não herdado.
    assert cap.modo() == "desligado"
    assert cap.deve_gravar() is False


def test_modo_desligado_nao_le(tmp_path, monkeypatch):
    monkeypatch.setattr(cap, "DIR_PADRAO", tmp_path)
    pedido = {"prompt": "olá", "system": "s", "temperature": 0.2, "max_tokens": 50}
    with cap.cassettes_modo("desligado"):
        assert cap.modo() == "desligado"
        assert cap.deve_gravar() is False
        assert cap.interceptar(pedido) is None


def test_auto_grava_e_reproduz(tmp_path, monkeypatch):
    """`auto` usa o que existe e grava o que não existe. Nunca falha."""
    monkeypatch.setattr(cap, "DIR_PADRAO", tmp_path)
    pedido = {"prompt": "2+2?", "system": "", "temperature": 0.0, "max_tokens": 10}
    with cap.cassettes_modo("auto"):
        assert cap.interceptar(pedido) is None  # não existe
        cap.gravar(pedido, {"text": "4", "provider": "pollinations"})
        resposta = cap.interceptar(pedido)  # existe
    assert resposta["text"] == "4"


def test_auto_nao_falha_quando_falta():
    """Ao contrário de `reproduzir`, o `auto` não levanta excepção.

    Um cache que falha alto quando está vazio é um cache que impede o
    trabalho de ser feito. `reproduzir` continua a falhar alto — é o modo dos
    testes, onde uma cassette em falta tem de ser visível.
    """
    pedido = {"prompt": "nunca gravado xyz", "system": "", "temperature": 0.0}
    with cap.cassettes_modo("auto"):
        assert cap.interceptar(pedido) is None


def test_gravar_e_reproduzir_devolve_o_mesmo(tmp_path, monkeypatch):
    monkeypatch.setattr(cap, "DIR_PADRAO", tmp_path)
    pedido = {"prompt": "capital de Moçambique?", "system": "factos", "temperature": 0.1, "max_tokens": 64}
    with cap.cassettes_modo("gravar"):
        assert cap.interceptar(pedido) is None
        cap.gravar(pedido, {"text": "Maputo", "provider": "cassette", "model": "gravado"})
    with cap.cassettes_modo("reproduzir"):
        resposta = cap.interceptar(pedido)
    assert resposta["text"] == "Maputo"
    assert resposta["provider"] == "cassette"


def test_chave_muda_com_a_temperatura(tmp_path, monkeypatch):
    """Uma resposta gravada a 0.1 não serve para um pedido a 0.9."""
    monkeypatch.setattr(cap, "DIR_PADRAO", tmp_path)
    base = {"prompt": "x", "system": "s", "max_tokens": 10}
    a = dict(base, temperature=0.1)
    b = dict(base, temperature=0.9)
    with cap.cassettes_modo("gravar"):
        cap.gravar(a, {"text": "fria"})
    with cap.cassettes_modo("reproduzir"):
        assert cap.interceptar(a)["text"] == "fria"
        with pytest.raises(LookupError, match="cassette em falta"):
            cap.interceptar(b)


def test_modo_reproduzir_falha_em_vez_de_cair_no_stub(tmp_path, monkeypatch):
    """Cair no stub em silêncio é a mentira que as cassettes evitam."""
    monkeypatch.setattr(cap, "DIR_PADRAO", tmp_path)
    with cap.cassettes_modo("reproduzir"):
        with pytest.raises(LookupError):
            cap.interceptar({"prompt": "nunca gravado", "system": "", "max_tokens": 5})


def test_gravar_nao_sobrescreve(tmp_path, monkeypatch):
    """A primeira resposta é a verdadeira; regravações não a apagam."""
    monkeypatch.setattr(cap, "DIR_PADRAO", tmp_path)
    pedido = {"prompt": "p", "system": "s", "temperature": 0.0, "max_tokens": 8}
    cap.gravar(pedido, {"text": "primeira"})
    cap.gravar(pedido, {"text": "segunda"})
    dados = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert dados["resposta"]["text"] == "primeira"


def test_cassette_nao_guarda_segredos(tmp_path, monkeypatch):
    """Guardar o pedido não pode guardar a chave do provider."""
    monkeypatch.setattr(cap, "DIR_PADRAO", tmp_path)
    pedido = {
        "prompt": "p", "system": "s", "temperature": 0.0, "max_tokens": 8,
        "api_key": "gsk_SEGREDO_QUE_NAO_PODE_SAIR",
    }
    cap.gravar(pedido, {"text": "ok"})
    bruto = next(tmp_path.glob("*.json")).read_text(encoding="utf-8")
    assert "gsk_SEGREDO" not in bruto
    assert "api_key" not in bruto


def test_router_usa_a_cassette_em_vez_do_provider(tmp_path, monkeypatch):
    """O caminho real: o router devolve a resposta gravada sem chamar nada."""
    from backend.core.llm_router import LLMRequest, llm_router

    monkeypatch.setattr(cap, "DIR_PADRAO", tmp_path)
    pedido = LLMRequest(prompt="Qual é a capital de Moçambique?", task="general")
    prompt_efectivo, system_efectivo = pedido.build_prompt()

    from backend.core import grounding
    chave = {
        "prompt": prompt_efectivo,
        "system": grounding.ancorar(system_efectivo),
        "temperature": getattr(pedido, "temperature", None),
        "max_tokens": getattr(pedido, "max_tokens", None),
        "json_mode": getattr(pedido, "json_mode", False),
    }
    cap.gravar(chave, {
        "text": "Maputo.", "provider": "cassette", "model": "gravado",
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "latency_ms": 0, "error": None, "fallback_chain": ["cassette"],
    })
    with cap.cassettes_modo("reproduzir"):
        resposta = llm_router.complete(pedido)
    assert resposta.text == "Maputo."
    assert resposta.provider == "cassette"


# ---------------------------------------------------------------------------
# Defeitos encontrados na auditoria de 2026-12-07
# ---------------------------------------------------------------------------


def test_sem_diretorio_configurado_nao_le_nem_grava(monkeypatch):
    """Produção não pode servir-se de fixtures de teste nem escrever nelas.

    O defeito medido: o ciclo criou um smoke test em produção com a ideia
    «Proposta de Smoke Test para demanda com preço de $150» — uma resposta
    gravada por um teste em `backend/tests/cassettes/`.
    """
    monkeypatch.setattr(cap, "DIR_PADRAO", None)
    monkeypatch.setitem(cap._estado, "modo", "auto")  # type: ignore[attr-defined]

    pedido = {"prompt": "olá", "system": "s", "temperature": 0.2, "max_tokens": 50}
    assert cap._caminho(pedido) is None
    assert cap.interceptar(pedido) is None
    # `gravar` não rebenta e não escreve em lado nenhum.
    assert cap.gravar(pedido, {"text": "resposta"}) is not None


def test_o_diretorio_por_omissao_nunca_aponta_para_os_testes():
    """A camada de produção não adivinha caminhos da camada de testes."""
    import importlib
    import os

    if os.environ.get("LLM_CASSETTES_DIR"):
        pytest.skip("LLM_CASSETTES_DIR definido no ambiente; nada a medir")
    modulo = importlib.reload(importlib.import_module("backend.core.llm_cassettes"))
    try:
        assert modulo.DIR_PADRAO is None, (
            f"DIR_PADRAO aponta para {modulo.DIR_PADRAO} sem configuração explícita; "
            "produção não pode ler fixtures de teste"
        )
    finally:
        importlib.reload(modulo)
