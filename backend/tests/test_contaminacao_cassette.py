"""Smoke tests criados a partir de fixtures de teste não são sinal de mercado.

O que aconteceu, medido no ramo `state/vault` a 2026-12-07: o ciclo autónomo
em produção criou dois smoke tests cujas ideias vieram de respostas gravadas
em `backend/tests/cassettes/`. A produção estava a ler o directório de
fixtures porque `llm_cassettes.DIR_PADRAO` o assumia por omissão e o modo por
omissão era `auto`.

A causa está corrigida em `llm_cassettes.py` e `settings.py`. Estes testes
cobrem a limpeza dos testes já criados: reconhecer por prova documental e
cancelar, sem apagar nada.
"""

from __future__ import annotations

import pytest

from backend.validation.demand_validator import DemandValidator


@pytest.fixture()
def cofre():
    """Escreve dois testes no cofre isolado do `conftest` e limpa no fim.

    O `conftest` já aponta `VAULT_DIR` para um temporário de sessão; aqui só
    se garante que este teste deixa o ficheiro como o encontrou, para não
    contaminar os outros (a lição dos dois defeitos de isolamento que o
    `pytest-randomly` expôs).
    """
    from backend.core import vault_store as vs

    anterior = vs.vault.read(vs.SQUAD_METRICS)
    vs.vault.write(
        vs.SQUAD_METRICS,
        {
            "schema_version": 1,
            "smoke_tests": [
                {
                    "id": "smk_contaminado",
                    "idea": "Proposta de Smoke Test para demanda com preço de $150",
                    "niche": "geral",
                    "squad_type": "micro_saas_dev",
                    "hypothesis": "h",
                    "cta": "Quero entrar",
                    "price_anchor_usd": 150.0,
                    "status": "running",
                    "created_at": "2026-12-07T11:50:47+00:00",
                    "deadline_at": "2026-12-10T11:50:47+00:00",
                    "min_clicks": 25,
                    "min_conversion_rate": 0.04,
                },
                {
                    "id": "smk_legitimo",
                    "idea": "Automatizar a conciliação bancária de uma loja pequena",
                    "niche": "financas",
                    "squad_type": "micro_saas_dev",
                    "hypothesis": "h",
                    "cta": "Quero entrar",
                    "price_anchor_usd": 40.0,
                    "status": "running",
                    "created_at": "2026-12-07T11:50:47+00:00",
                    "deadline_at": "2026-12-10T11:50:47+00:00",
                    "min_clicks": 25,
                    "min_conversion_rate": 0.04,
                },
            ],
        },
    )
    try:
        yield vs.SQUAD_METRICS
    finally:
        vs.vault.write(vs.SQUAD_METRICS, anterior)


def test_reconhece_e_cancela_o_contaminado(cofre):
    validador = DemandValidator()
    cancelados = validador.arquivar_contaminados_por_cassette()

    assert [c["id"] for c in cancelados] == ["smk_contaminado"]
    assert cancelados[0]["status"] == "cancelled"
    assert cancelados[0]["metadata"]["contaminado_por_cassette"] is True
    assert "fixture" in cancelados[0]["decision_reason"]


def test_nao_toca_no_legitimo(cofre):
    validador = DemandValidator()
    validador.arquivar_contaminados_por_cassette()
    estados = {t["id"]: t["status"] for t in validador.list_tests()}
    assert estados == {"smk_contaminado": "cancelled", "smk_legitimo": "running"}


def test_nada_e_apagado(cofre):
    """Cancelar não é apagar: o registo fica, com motivo — é auditoria."""
    from backend.core import vault_store as vs

    validador = DemandValidator()
    validador.arquivar_contaminados_por_cassette()
    dados = vs.vault.read(vs.SQUAD_METRICS)
    assert len(dados["smoke_tests"]) == 2


def test_e_idempotente(cofre):
    """Correr duas vezes não cancela duas vezes nem rebenta."""
    validador = DemandValidator()
    primeira = validador.arquivar_contaminados_por_cassette()
    segunda = validador.arquivar_contaminados_por_cassette()
    assert len(primeira) == 1
    assert segunda == []


def test_reconhece_as_ideias_que_estao_gravadas():
    """Prova documental: as ideias vêm das cassettes que existem no repo."""
    ideias = DemandValidator._ideias_gravadas_em_cassettes()
    assert ideias, "esperava pelo menos uma ideia nas cassettes de teste"
    assert "proposta de smoke test para demanda com preço de $150" in ideias


def test_sem_cassettes_nao_mexe_em_nada(cofre, monkeypatch):
    """Sem prova, não se mexe. É a regra, não uma limitação."""
    monkeypatch.setattr(
        DemandValidator, "_ideias_gravadas_em_cassettes", staticmethod(lambda: set())
    )
    validador = DemandValidator()
    assert validador.arquivar_contaminados_por_cassette() == []
