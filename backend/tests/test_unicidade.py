"""O portfólio não se pode repetir a si próprio.

Regressão do que o Presidente viu na app: sete unidades, três delas a
mesma ideia escrita de três formas. O portão chamava-se
``ensure_not_repeated`` e só olhava para o cemitério.
"""

from __future__ import annotations

import pytest

from backend.core.errors import ValidationBlocked
from backend.core.vault_store import SQUAD_METRICS, vault
from backend.squads.infoproducts_affiliate_squad import infoproducts_squad
from backend.squads.unicidade import (
    LIMIAR_DUPLICADO,
    encontrar_duplicado,
    unidades_activas,
)


BASE = "Guia prático de freelancing para jovens de Maputo"


@pytest.fixture()
def com_unidade_activa():
    """Uma unidade viva no portefólio, limpa no fim."""
    sid = "sq_teste_unicidade"
    infoproducts_squad.ensure_registered(
        squad_id=sid, name=BASE, niche="freelancing em Maputo"
    )
    yield sid
    with vault.transaction(SQUAD_METRICS) as data:
        data.get("squads", {}).pop(sid, None)


def test_unidade_registada_aparece_como_activa(com_unidade_activa):
    nomes = [u.get("name") for u in unidades_activas()]
    assert BASE in nomes


def test_variante_com_erro_de_acento_bloqueada(com_unidade_activa):
    """«practico» vs «prático» — a app mostrou exactamente isto."""
    with pytest.raises(ValidationBlocked) as exc:
        infoproducts_squad.ensure_not_repeated(
            "Guia practico de freelancing para jovens de Maputo", "freelancing_mz"
        )
    # 0,78: alto, mas não 1,0 — a normalização de acentos não é total,
    # e é por isso que o limiar é 0,55 e não 0,95.
    assert exc.value.details["similaridade"] > 0.75


def test_variante_com_preposicao_diferente_bloqueada(com_unidade_activa):
    with pytest.raises(ValidationBlocked) as exc:
        infoproducts_squad.ensure_not_repeated(
            "Guia de freelancing para jovens em Maputo", "freelancing_mz"
        )
    assert "unidade_existente" in exc.value.details


def test_variante_de_pais_bloqueada(com_unidade_activa):
    with pytest.raises(ValidationBlocked):
        infoproducts_squad.ensure_not_repeated(
            "Guia prático de freelancing em Moçambique", "freelancing"
        )


def test_ideia_genuinamente_nova_passa(com_unidade_activa):
    """O portão não pode virar bloqueio total: isto é outro negócio."""
    resultado = infoproducts_squad.ensure_not_repeated(
        "Curso de electrónica básica para reparar telemóveis", "reparacao de telemoveis"
    )
    assert resultado.get("allowed") is True


def test_ignorar_id_deixa_a_unidade_colidir_consigo_propria(com_unidade_activa):
    """Re-executar a mesma unidade não é duplicar."""
    assert encontrar_duplicado(BASE, "freelancing em Maputo") is not None
    assert (
        encontrar_duplicado(
            BASE, "freelancing em Maputo", ignorar_id=com_unidade_activa
        )
        is None
    )


def test_unidade_desactivada_nao_conta(com_unidade_activa):
    with vault.transaction(SQUAD_METRICS) as data:
        data["squads"][com_unidade_activa]["status"] = "killed"
    assert encontrar_duplicado(BASE, "freelancing em Maputo") is None


def test_cemit_e_portfolio_sao_portoes_distintos(com_unidade_activa):
    """Uma unidade viva não vai para o cemitério só por ser duplicada."""
    with pytest.raises(ValidationBlocked) as exc:
        infoproducts_squad.ensure_not_repeated(BASE, "freelancing em Maputo")
    detalhes = exc.value.details
    assert "unidade_existente" in detalhes
    assert detalhes["limiar"] == LIMIAR_DUPLICADO
