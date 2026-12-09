"""A holding não pode vender trabalho de developers a lojas de Maputo.

Medido em produção em 2026-12-08. As duas campanhas de validação em curso
chamavam-se:

  · «Versão paga/prática de: [BOUNTY $200] WORKFLOW: n8n + Claude Code —
     automated weekly dev s…»
  · «Versão paga/prática de: [BOUNTY $150] AGENT: Claude Code sub-agent that
     reviews a PR…»

Isto são pedidos de trabalho publicados em fóruns de programadores. O produto
que a holding sabe fazer — um vídeo curto, um guia, um template — não serve a
quem publica um bounty, e ninguém em Maputo procura um sub-agente de revisão
de PRs.

A origem era o *fallback* do Scout: sem LLM, copiava o título cru do alvo e
dava-lhe o nome de «ideia». Uma campanha com esse nome nunca podia converter,
e como o sistema só produz depois de demanda validada, a holding ficou
paralisada a medir um mercado que não existe.

A lista existe para dizer «não» a este tipo de alvo, e o teste fixa os títulos
reais — se alguém os apagar por parecerem feios, isto falha.
"""

from __future__ import annotations

import pytest

from backend.squads.scout_hunter import ScoutHunter

# Os títulos exactos que a produção gerou. Não são exemplos inventados.
TITULOS_REAIS = [
    "Versão paga/prática de: [BOUNTY $200] WORKFLOW: n8n + Claude Code — automated weekly dev sync",
    "Versão paga/prática de: [BOUNTY $150] AGENT: Claude Code sub-agent that reviews a PR and posts",
]


@pytest.mark.parametrize("titulo", TITULOS_REAIS)
def test_titulos_reais_sao_recusados(titulo):
    assert ScoutHunter.e_alvo_de_programador(titulo) is True


@pytest.mark.parametrize(
    "texto",
    [
        "Kubernetes operator para gerir certificados",
        "Uma CLI tool para converter ficheiros",
        "Pull request automático com revisão de código",
        "Open source alternative to Notion",
        "Sub-agent que revê código",
    ],
)
def test_outros_alvos_de_programador(texto):
    assert ScoutHunter.e_alvo_de_programador(texto) is True


@pytest.mark.parametrize(
    "texto",
    [
        "Guia prático de tesouraria para pequenas lojas de Maputo",
        "Aceitar M-Pesa sem fila: guia para o balcão",
        "Template de controlo de stock para mercearias",
        "Curso de inglês para atendimento ao cliente",
        "Vídeo curto sobre como calcular o preço de venda",
    ],
)
def test_produtos_reais_continuam_a_passar(texto):
    """O filtro não pode ser um martelo: estes são o mercado da holding."""
    assert ScoutHunter.e_alvo_de_programador(texto) is False


def test_texto_vazio_nao_rebenta():
    assert ScoutHunter.e_alvo_de_programador("") is False
    assert ScoutHunter.e_alvo_de_programador(None) is False  # type: ignore[arg-type]


def test_deteccao_ignora_maiusculas():
    assert ScoutHunter.e_alvo_de_programador("[bounty $50] x") is True
    assert ScoutHunter.e_alvo_de_programador("BOUNTY $50") is True
