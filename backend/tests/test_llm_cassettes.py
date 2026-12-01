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


def test_modo_por_omissao_e_auto(tmp_path, monkeypatch):
    """Sem nada forçado, o modo vem do settings e é `auto`.

    A versão anterior deste teste exigia `desligado`. Mudou por medição: a
    pollinations dá 1 resposta a cada 45 segundos por IP, e sem cache a mesma
    pergunta duas vezes paga o limite duas e a segunda cai no heurístico —
    observado no servidor publicado (o mesmo pedido devolveu
    provider=pollinations numa chamada e provider=local na seguinte).

    NOTA: o `conftest.py` força `desligado` durante os testes (um cache
    partilhado entre testes fá-los depender da ordem em que correm). Este
    teste mede o default **fora** desse contexto — daí o `modo_forcado` a
    `None`, que é como o `_estado` representa «ninguém forçou nada».
    """
    monkeypatch.setattr(cap, "DIR_PADRAO", tmp_path)
    monkeypatch.delenv("LLM_CASSETTES_MODE", raising=False)
    monkeypatch.setitem(cap._estado, "modo", None)  # type: ignore[attr-defined]
    assert cap.modo() == "auto"
    assert cap.deve_gravar() is True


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
