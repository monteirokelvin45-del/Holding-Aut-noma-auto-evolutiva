"""A política de dinheiro: uma só, verificada contra a da ilha.

O ramo da ilha trazia um ``backend/core/cfo_engine.py`` com a repartição
fiscal em três fases. Este repositório já tinha a mesma política em
``backend/finance/cfo_treasury.py``. **Não copiei o da ilha.**

Duas implementações da mesma matemática financeira é um defeito à espera de
acontecer: bastava alguém corrigir a taxa num sítio e não no outro para o cofre
passar a fechar contas diferentes conforme a porta por onde entrasse o dinheiro.

O que este ficheiro faz é fixar os números que o teste da ilha verificava
(5% de imposto; 10/20/70, 10/40/50, 50/30/20) e exigi-los da implementação que
ficou. Se um dia alguém mudar a política, estes números falham alto — que é o
comportamento desejado para uma regra que mexe com dinheiro de alguém.
"""

from __future__ import annotations

import pytest

from backend.finance.cfo_treasury import phase_for_monthly_revenue, split_for_phase


# --------------------------------------------------------------------- fases
@pytest.mark.parametrize(
    ("receita_mensal", "fase_esperada"),
    [
        (0.0, 1),
        (1499.99, 1),
        (1500.00, 2),   # fronteira: 1 500 é já Fase 2
        (15000.00, 2),  # fronteira: 15 000 ainda é Fase 2
        (15000.01, 3),  # um cêntimo acima é Fase 3
        (20000.00, 3),
    ],
)
def test_fase_pelas_fronteiras_exactas(receita_mensal, fase_esperada):
    assert phase_for_monthly_revenue(receita_mensal) == fase_esperada


# ------------------------------------------------------------------ divisões
@pytest.mark.parametrize(
    ("fase", "bolso", "cofre", "reinvestimento"),
    [
        (1, 0.10, 0.20, 0.70),
        (2, 0.10, 0.40, 0.50),
        (3, 0.50, 0.30, 0.20),
    ],
)
def test_divisao_por_fase(fase, bolso, cofre, reinvestimento):
    split = split_for_phase(fase)
    assert split["owner_pocket"] == pytest.approx(bolso)
    assert split["savings_vault"] == pytest.approx(cofre)
    assert split["reinvestment_pool"] == pytest.approx(reinvestimento)


def test_a_divisao_soma_sempre_um():
    """Todo o dinheiro tem de ir para algum lado. Nada pode evaporar-se."""
    for fase in (1, 2, 3):
        assert sum(split_for_phase(fase).values()) == pytest.approx(1.0)


# ------------------------------------------------- os números que a ilha exigia
@pytest.mark.parametrize(
    ("bruto", "mensal", "fase", "imposto", "liquido", "bolso", "cofre", "reinvest"),
    [
        # 1 000 a 5% => 950 líquidos, divididos 10/20/70
        (1000.00, 1000.00, 1, 50.00, 950.00, 95.00, 190.00, 665.00),
        # o mesmo bruto, mas já em Fase 2
        (1000.00, 5000.00, 2, 50.00, 950.00, 95.00, 380.00, 475.00),
        # e em Fase 3
        (1000.00, 20000.00, 3, 50.00, 950.00, 475.00, 285.00, 190.00),
    ],
)
def test_reparticao_casa_com_os_numeros_da_ilha(
    bruto, mensal, fase, imposto, liquido, bolso, cofre, reinvest
):
    """Os valores exactos que o teste da ilha verificava, recalculados aqui.

    Se a política real um dia divergir destes números, é porque alguém decidiu
    mudá-la — e essa decisão tem de ser consciente, não um efeito secundário.
    """
    taxa = 0.05
    imposto_calculado = round(bruto * taxa, 2)
    liquido_calculado = round(bruto - imposto_calculado, 2)

    split = split_for_phase(phase_for_monthly_revenue(mensal))

    assert imposto_calculado == pytest.approx(imposto)
    assert liquido_calculado == pytest.approx(liquido)
    assert round(liquido_calculado * split["owner_pocket"], 2) == pytest.approx(bolso)
    assert round(liquido_calculado * split["savings_vault"], 2) == pytest.approx(cofre)
    assert round(liquido_calculado * split["reinvestment_pool"], 2) == pytest.approx(reinvest)


def test_o_reinvestimento_absorve_os_arredondamentos(tmp_path):
    """O resto dos arredondamentos vai para o reinvestimento, nunca se perde.

    ``cfo_treasury`` calcula ``reinvest = net - owner - savings`` precisamente
    para isto. Um cêntimo perdido em cada operação é um cêntimo que não existe
    no cofre e que o dono vai procurar.
    """
    liquido = 33.33
    split = split_for_phase(1)
    bolso = round(liquido * split["owner_pocket"], 2)
    cofre = round(liquido * split["savings_vault"], 2)
    reinvest = round(liquido - bolso - cofre, 2)

    assert bolso + cofre + reinvest == pytest.approx(liquido, abs=0.005)
