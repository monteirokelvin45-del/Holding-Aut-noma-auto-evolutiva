"""Portões de eliminação de oportunidades.

## Porque estes testes existem

Medido a 2026-12-01: o scout escolheu 8 oportunidades do GitHub e as 8
foram eliminadas pelos portões. A primeira tinha ``demand_score`` **100.0**
— a pontuação máxima possível — e era «uma tentativa de correr GTA VI num
PC». A holding ia produzir um ebook sobre isso, com um preço fixo de $19.

Isto não é um teste de gosto. É a verificação de que o número que decide o
que a holding produz deixou de ser um número de popularidade a chamar-se
«demanda».

O teste mais importante deste ficheiro é o `test_aceita_uma_oportunidade_bom`:
sem ele, os portões podiam estar a rejeitar tudo por acidente e todos os
outros testes continuariam verdes.
"""

from __future__ import annotations

import pytest

from backend.squads import portoes


def _oportunidade(**kwargs):
    base = {
        "id": "opp_teste",
        "source": "github_trending",
        "title": "Ferramenta qualquer",
        "url": "https://example.com",
        "signal": {},
        "niche": "geral",
        "demand_score": 50.0,
        "squad_type": "micro_saas_dev",
        "rationale": "",
        "raw_excerpt": "",
    }
    base.update(kwargs)
    return base


# ------------------------------------------------------------------ controlo

def test_aceita_uma_oportunidade_bom():
    """Uma oportunidade claramente boa tem de PASSAR.

    Sem este teste, um bug que rejeitasse tudo passaria despercebido: os
    outros testes só verificam que coisas más são rejeitadas.
    """
    boa = _oportunidade(
        title="Substituir o freelancer que escreve descrições de produtos "
              "para lojas Shopify — a agência cobra $500/mês por copy",
        rationale="Leitores de lojas Shopify pagam hoje a uma agência; "
                  "o trabalho é escrever copy num workflow com integração à API.",
        niche="ecommerce",
        signal={"created_at": "2026-11-25T10:00:00Z"},
    )

    v = portoes.avaliar(boa)

    assert v.aprovada, f"devia passar, ficou em {v.total}/12: {v.resumo}"
    assert v.total >= portoes.LIMIAR_APROVACAO
    assert not v.reprovados


# ------------------------------------------------------------- portão 1

def test_rejeita_oportunidade_sem_sinal_de_dinheiro():
    """Popularidade não é pagamento — o erro que estes portões corrigem."""
    v = portoes.avaliar(_oportunidade(
        title="An attempt at running GTA VI on PC",
        rationale="14668 estrelas e 2713 forks em poucos dias indicam dor real",
        demand_score=100.0,
    ))

    assert not v.aprovada
    portao_1 = next(p for p in v.portoes if p.numero == 1)
    assert portao_1.pontuacao == 0
    assert "estrelas" in portao_1.motivo


def test_uma_pontuacao_de_popularidade_maxima_nao_chega():
    """O caso concreto: 100/100 de popularidade, zero de mercado."""
    v = portoes.avaliar(_oportunidade(demand_score=100.0, title="Coisa viral"))

    assert not v.aprovada
    assert v.total < portoes.LIMIAR_APROVACAO


# ------------------------------------------------------------- portão 2

def test_rejeita_trabalho_fisico():
    v = portoes.avaliar(_oportunidade(
        title="Serviço de repair de eletrodomésticos ao domicílio, pago por mês",
        rationale="Já há subscription e agência a cobrar",
    ))

    assert not v.aprovada
    portao_2 = next(p for p in v.portoes if p.numero == 2)
    assert portao_2.pontuacao == 0


def test_reconhece_tarefa_de_linguagem():
    v = portoes.avaliar(_oportunidade(
        title="Escrever e resumir relatórios para escritórios de advogados, "
              "que hoje pagam uma agência por mês",
    ))

    portao_2 = next(p for p in v.portoes if p.numero == 2)
    assert portao_2.pontuacao == 2


# ------------------------------------------------------------- portão 6

def test_rejeita_wrapper_de_prompt():
    v = portoes.avaliar(_oportunidade(
        title="Um prompt de ChatGPT para dentistas, por $19/mês",
        rationale="É só um wrapper simples e one-click sobre o modelo",
    ))

    assert not v.aprovada
    portao_6 = next(p for p in v.portoes if p.numero == 6)
    assert portao_6.pontuacao == 0


# ------------------------------------------------------------- portão 3

def test_dono_identificado_vale_dois():
    v = portoes.avaliar(_oportunidade(
        title="Automatizar a resposta a mensagens para clínicas",
    ))

    portao_3 = next(p for p in v.portoes if p.numero == 3)
    assert portao_3.pontuacao == 2
    assert "clínicas" in portao_3.motivo


def test_sem_dono_nao_vale_dois():
    v = portoes.avaliar(_oportunidade(title="Uma app para toda a gente"))

    portao_3 = next(p for p in v.portoes if p.numero == 3)
    assert portao_3.pontuacao == 1
    assert "toda a gente" in portao_3.motivo


# ------------------------------------------------------------- honestidade

def test_sinal_antigo_reduz_a_urgencia():
    recente = portoes.avaliar(_oportunidade(
        title="Escrever copy para lojas Shopify que pagam agência",
        signal={"created_at": "2026-11-29T10:00:00Z"},
    ))
    antigo = portoes.avaliar(_oportunidade(
        title="Escrever copy para lojas Shopify que pagam agência",
        signal={"created_at": "2026-06-01T10:00:00Z"},
    ))

    p4_recente = next(p for p in recente.portoes if p.numero == 4)
    p4_antigo = next(p for p in antigo.portoes if p.numero == 4)
    assert p4_antigo.pontuacao < p4_recente.pontuacao


def test_sem_data_assume_antigo_e_nao_inflaciona():
    """Na dúvida, reduzir — nunca inflacionar."""
    v = portoes.avaliar(_oportunidade(
        title="Escrever copy para lojas Shopify que pagam agência",
        signal={},
    ))

    p4 = next(p for p in v.portoes if p.numero == 4)
    assert "antigo" in p4.motivo


def test_portao_5_nunca_vale_dois():
    """O scout não declara integrações; afirmar 2/2 seria inventar."""
    for titulo in (
        "Escrever copy para lojas Shopify que pagam agência",
        "Repair de eletrodomésticos com subscription",
        "Uma ferramenta qualquer",
    ):
        v = portoes.avaliar(_oportunidade(title=titulo))
        p5 = next(p for p in v.portoes if p.numero == 5)
        assert p5.pontuacao <= 1, f"portão 5 inflacionado em «{titulo}»"


# -------------------------------------------------------------- robustez

def test_oportunidade_vazia_nao_rebenta():
    v = portoes.avaliar({})
    assert not v.aprovada
    assert len(v.portoes) == 6


def test_campos_estranhos_nao_rebentam():
    v = portoes.avaliar({"title": None, "signal": "não é um dict", "rationale": 42})
    assert not v.aprovada


def test_pontuar_lote_marca_todas_e_devolve_apenas_aprovadas():
    lote = [
        _oportunidade(title="GTA VI num PC", demand_score=100.0),
        _oportunidade(
            id="boa",
            title="Escrever copy para lojas Shopify que pagam a uma agência $500/mês",
            rationale="já pagam; workflow com integração à API",
            signal={"created_at": "2026-11-28T10:00:00Z"},
        ),
    ]

    aprovadas = portoes.pontuar_lote(lote)

    assert len(aprovadas) == 1
    assert aprovadas[0]["id"] == "boa"
    # Todas ficam com veredicto, mesmo as rejeitadas: uma rejeição sem
    # motivo escrito não ensina nada a quem lê o relatório.
    assert all("veredicto" in item for item in lote)


def test_resumo_conta_por_portao():
    lote = [
        _oportunidade(title="GTA VI num PC", demand_score=100.0),
        _oportunidade(id="b", title="Outra coisa viral", demand_score=90.0),
    ]
    portoes.pontuar_lote(lote)

    resumo = portoes.resumo_do_lote(lote)

    assert resumo["avaliadas"] == 2
    assert resumo["aprovadas"] == 0
    assert resumo["eliminadas_por_portao"]["1 — dor / gasto existente"] == 2


# ------------------------------------------------------------- integração

def test_o_scout_aplica_os_portoes():
    """O `scan_sources` não pode devolver como viável o que os portões cortam."""
    from backend.squads.scout_hunter import ScoutHunter

    scan = ScoutHunter()._score_demand  # existe
    assert callable(scan)

    # E a lista `viable` vem dos portões, não do cemitério:
    # verificado no código por inspecção — aqui garante-se que a chave
    # existe no resultado para o relatório poder mostrá-la.
    from backend.squads.scout_hunter import ScoutHunter as SH

    resultado = SH().scan_sources(["fonte_que_nao_existe"])
    assert "portoes" in resultado
    assert resultado["viable_count"] == len(resultado["viable"])
