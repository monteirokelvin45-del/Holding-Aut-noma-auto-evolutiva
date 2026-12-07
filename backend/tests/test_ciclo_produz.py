"""Testes do ciclo ponta a ponta: da varredura à criação de smoke tests.

Estes testes existem por causa de uma medição desconfortável. A holding tinha
276 commits, 625 testes a passar e um ciclo que **nunca produzia nada**:

    8 oportunidades encontradas, 0 viáveis, 0 smoke tests, 2 erros

Cada peça funcionava. A cadeia, não. O que faltava não era código novo — era o
código existente a discordar de si próprio em quatro pontos:

1. o Scout devolvia um relatório de scan como se fosse uma entrega, e o harness
   exigia-lhe `idea`/`cta`/`risks` — que um relatório não tem nem deve ter;
2. o Scout declarava `completed` com 0 propostas, e o motivo do bloqueio
   apontava para «campos em falta» em vez de dizer que nenhum sinal servia;
3. o portão 3 reconhecia um pagador declarado mas o portão 4 não, e o mesmo
   bounty levava 1 onde a regra escrita prevê 2;
4. `price_anchor_usd=None` (o valor honesto quando não há âncora de preço)
   rebentava em três sítios diferentes com `TypeError`.

O que estes testes provam: a cadeia fecha. O que **não** provam: que o resultado
é bom. Um smoke test criado não é receita; é uma pergunta posta a estranhos.
"""

from __future__ import annotations

from typing import Any, Dict

import pytest

from backend.core.harness import CAMPOS_OBRIGATORIOS_SCOUT, _e_diagnostico, verificar
from backend.squads.fonte_bounties import (
    VALOR_MAXIMO_USD,
    VALOR_MINIMO_USD,
    extrair_valor_usd,
)
from backend.squads.portoes import avaliar


# ---------------------------------------------------------------------------
# 1. O harness: relatório de scan não é entrega
# ---------------------------------------------------------------------------
def test_relatorio_de_scan_nao_e_reprovado_por_campos() -> None:
    """O defeito exacto: um `{"type": "scan"}` ao lado de propostas completas.

    Antes da correcção, este resultado era reprovado com «faltam campos: cta,
    hypothesis, idea, risks» — apontando para o relatório e escondendo que a
    proposta estava perfeita.
    """
    resultado = {
        "status": "completed",
        "artifacts": [
            {"type": "scan", "found": 14, "viable": 2, "sources": ["github_bounties"]},
            {
                "type": "proposal",
                "idea": "Relatórios automáticos para clínicas",
                "hypothesis": "se doer, converte",
                "cta": "Quero entrar",
                "risks": ["ToS da fonte"],
            },
        ],
    }
    veredicto = verificar(
        status="completed",
        artefactos=resultado["artifacts"],
        campos_obrigatorios=CAMPOS_OBRIGATORIOS_SCOUT,
    )
    assert veredicto.aprovado is True, [a.detalhe for a in veredicto.achados]


def test_proposta_incompleta_continua_a_ser_reprovada() -> None:
    """A correcção anterior não pode abrir a porta a propostas vazias."""
    veredicto = verificar(
        status="completed",
        artefactos=[{"type": "proposal", "idea": "algo"}],
        campos_obrigatorios=CAMPOS_OBRIGATORIOS_SCOUT,
    )
    assert veredicto.aprovado is False
    assert any(a.regra == "campos_em_falta" for a in veredicto.achados)


@pytest.mark.parametrize("tipo", ["scan", "scout_report", "relatorio", "diagnostico"])
def test_tipos_de_diagnostico_reconhecidos(tipo: str) -> None:
    assert _e_diagnostico({"type": tipo}) is True


@pytest.mark.parametrize("tipo", ["proposal", "copy", "landing", ""])
def test_tipos_de_entrega_nao_sao_diagnostico(tipo: str) -> None:
    assert _e_diagnostico({"type": tipo}) is False


# ---------------------------------------------------------------------------
# 2. A fonte de bounties: pagamento declarado, não inferido
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "texto,esperado",
    [
        ("Bounty: $500 for this fix", 500.0),
        ("Reward 1,500 USD", 1500.0),
        ("prize of $20,000 USD", 20000.0),
        ("US$ 250", 250.0),
        ("issue #1234 worth $80", 80.0),
        ("$34,568", 34568.0),
    ],
)
def test_valores_reais_sao_lidos(texto: str, esperado: float) -> None:
    valor, origem = extrair_valor_usd(texto)
    assert valor == pytest.approx(esperado)
    assert origem == "corpo_da_issue"


@pytest.mark.parametrize(
    "texto",
    [
        "[299$] [0.034568 BTC]",   # preço em cripto, não em dólares
        "pays $5",                 # abaixo do mínimo: não paga o trabalho
        "salary $900000 per year", # salário anual, não prémio
        "version v1.2.34",         # número de versão
        "no money here",           # nada
        "",                        # vazio
    ],
)
def test_ruido_e_recusado(texto: str) -> None:
    """Um parser que aceita tudo transforma lixo em «facto» — e o portão 1 mentiria."""
    valor, origem = extrair_valor_usd(texto)
    assert valor is None
    assert origem == ""


def test_valor_fora_dos_limites_e_recusado() -> None:
    assert extrair_valor_usd(f"${VALOR_MINIMO_USD - 1:.0f}")[0] is None
    assert extrair_valor_usd(f"${VALOR_MAXIMO_USD + 1:.0f}")[0] is None


def test_estrutura_da_fonte_quando_a_rede_falha(monkeypatch) -> None:
    """A fonte nunca levanta: uma falha de rede é um resultado, não uma queda."""
    from backend.squads import fonte_bounties as fb

    monkeypatch.setattr(
        fb, "pagar_por_trabalho", lambda limite=10: {"ok": False, "itens": [], "motivo": "sem rede"}
    )
    from backend.squads.scout_hunter import scout_hunter

    assert scout_hunter._fetch_github_bounties(limit=5) == []


# ---------------------------------------------------------------------------
# 3. Portões: um pagador declarado é um dono
# ---------------------------------------------------------------------------
def _oportunidade(**extra: Any) -> Dict[str, Any]:
    base: Dict[str, Any] = {
        "id": "t1",
        "source": "github_bounties",
        "title": "Bounty $400: write and summarize weekly reports for clinics",
        "rationale": "$400 declarados em acme/relatorios",
        "raw_excerpt": "write summar workflow for clinic",
        "niche": "saúde",
        "signal": {
            "repo": "acme/relatorios",
            "created_at": "2026-12-05T00:00:00Z",
            "valor_declarado_usd": 400.0,
        },
    }
    base.update(extra)
    return base


def test_bounty_forte_passa_todos_os_portoes() -> None:
    """O caminho que antes era impossível: 6 portões, 0 vetos."""
    v = avaliar(_oportunidade())
    assert v.aprovada is True, [(p.numero, p.pontuacao, p.motivo) for p in v.portoes]
    assert v.total >= 8
    assert all(p.pontuacao > 0 for p in v.portoes)


def test_portao_3_reconhece_o_repositorio_que_paga() -> None:
    v = avaliar(_oportunidade())
    p3 = next(p for p in v.portoes if p.numero == 3)
    assert p3.pontuacao == 2
    assert "pagador declarado" in p3.motivo


def test_portao_4_concorda_com_o_portao_3_sobre_o_dono() -> None:
    """O defeito: 3 dizia «tem dono», 4 dizia «sem confirmação» — no mesmo sinal."""
    v = avaliar(_oportunidade())
    p3 = next(p for p in v.portoes if p.numero == 3)
    p4 = next(p for p in v.portoes if p.numero == 4)
    assert p3.pontuacao == 2
    assert p4.pontuacao >= 1, p4.motivo


def test_sinal_antigo_continua_a_perder_pontos_no_portao_4() -> None:
    """Não se afrouxou o portão: um bounty de há 8 meses continua a ser urgência duvidosa."""
    velho = _oportunidade()
    velho["signal"]["created_at"] = "2026-03-27T00:00:00Z"
    v = avaliar(velho)
    p4 = next(p for p in v.portoes if p.numero == 4)
    assert p4.pontuacao <= 1
    assert "antigo" in p4.motivo or "sem confirmação" in p4.motivo


def test_estrelas_sem_dinheiro_continuam_eliminadas() -> None:
    """A regra central do projecto não foi tocada: popularidade não é pagamento."""
    v = avaliar(
        {
            "id": "x",
            "source": "github_trending",
            "title": "wrong-nebula/forma: a Rust rewrite of Blender",
            "niche": "inteligência artificial",
            "signal": {"stars": 10899, "forks": 866},
        }
    )
    assert v.aprovada is False
    p1 = next(p for p in v.portoes if p.numero == 1)
    assert p1.pontuacao == 0
    assert "estrelas e upvotes não são pagamento" in p1.motivo


# ---------------------------------------------------------------------------
# 4. Preço ausente: nunca é 0, e nunca rebenta
# ---------------------------------------------------------------------------
def test_criar_smoke_test_sem_ancora_de_preco(monkeypatch, tmp_path) -> None:
    """`None` é o valor honesto quando não há âncora. Tem de ser aceite."""
    # `backend/validation/__init__.py` reexporta a INSTÂNCIA `demand_validator`,
    # que sombreia o módulo. O módulo real obtém-se por `sys.modules` — foi
    # assim que descobri que `from backend.validation import demand_validator`
    # devolvia um `DemandValidator`, não um módulo.
    import sys

    modulo = sys.modules["backend.validation.demand_validator"]
    monkeypatch.setattr(modulo, "SMOKE_DIR", tmp_path / "smoke")
    from backend.validation.demand_validator import DemandValidator

    validador = DemandValidator()
    resultado = validador.create_smoke_test(
        idea="Versão paga de relatórios de clínicas",
        niche="saúde",
        squad_type="micro_saas_dev",
        hypothesis="converte se doer",
        cta="Quero entrar",
        price_anchor_usd=None,
    )
    teste = resultado["test"]
    assert teste["price_anchor_usd"] == 0.0
    # O campo que distingue «preço zero» de «preço nunca decidido».
    assert teste["price_anchored"] is False


def test_criar_smoke_test_com_preco_marca_ancoragem(monkeypatch, tmp_path) -> None:
    # `backend/validation/__init__.py` reexporta a INSTÂNCIA `demand_validator`,
    # que sombreia o módulo. O módulo real obtém-se por `sys.modules` — foi
    # assim que descobri que `from backend.validation import demand_validator`
    # devolvia um `DemandValidator`, não um módulo.
    import sys

    modulo = sys.modules["backend.validation.demand_validator"]
    monkeypatch.setattr(modulo, "SMOKE_DIR", tmp_path / "smoke")
    from backend.validation.demand_validator import DemandValidator

    resultado = DemandValidator().create_smoke_test(
        idea="Versão paga de relatórios de clínicas",
        niche="saúde",
        squad_type="micro_saas_dev",
        hypothesis="converte",
        cta="Quero entrar",
        price_anchor_usd=49.0,
    )
    assert resultado["test"]["price_anchor_usd"] == pytest.approx(49.0)
    assert resultado["test"]["price_anchored"] is True
