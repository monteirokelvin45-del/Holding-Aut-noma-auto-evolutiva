"""Testes do registo de afiliados.

O que se está a proteger: que o sistema não apresente um programa como pronto
sem aprovação real, e que a comissão mostrada seja a líquida e não a
anunciada — «30%» com taxas fica em ~24%, e é essa a diferença entre uma
expectativa e uma conta.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.squads.afiliados import (
    CATALOGO,
    GestorDeAfiliados,
    Programa,
)


def test_programa_sem_aprovacao_nao_esta_pronto():
    p = Programa(chave="x", nome="X", comissao_pct=10.0, id_afiliado="abc123")
    # Um id sem aprovação é um id que ainda não paga nada.
    assert p.pronto is False
    assert any("aprovação" in f for f in p.falta(True))


def test_programa_so_com_aprovacao_tambem_nao():
    p = Programa(chave="x", nome="X", comissao_pct=10.0, aprovado_em="2026-01-01")
    assert p.pronto is False
    assert any("id de afiliado" in f for f in p.falta(True))


def test_programa_com_id_e_aprovacao_esta_pronto():
    p = Programa(
        chave="x", nome="X", comissao_pct=10.0,
        id_afiliado="abc123", aprovado_em="2026-01-01",
    )
    assert p.pronto is True


def test_falta_lista_recebimento_quando_nao_paga_em_mocambique():
    p = Programa(chave="x", nome="X", comissao_pct=10.0, paga_em_mocambique=False)
    faltas = p.falta(True)
    assert any("Moçambique" in f for f in faltas)


def test_liquido_desconta_todas_as_taxas():
    # 30% de 100 = 30; menos 10% de plataforma = 27; menos 4,4% = 25,81;
    # menos 0,30 fixos = 25,51.
    p = Programa(
        chave="g", nome="G", comissao_pct=30.0,
        taxa_plataforma_pct=10.0, taxa_recebimento_pct=4.4,
        taxa_recebimento_fixa_usd=0.30,
    )
    conta = p.liquido(100.0)
    assert conta["comissao_usd"] == 30.0
    assert conta["liquido_usd"] == pytest.approx(25.51, abs=0.02)
    assert conta["efectiva_pct"] == pytest.approx(25.5, abs=0.2)


def test_liquido_nunca_e_negativo():
    # Uma comissão de 0,50 USD com 0,30 de taxa fixa não pode dar -0,30.
    p = Programa(chave="g", nome="G", comissao_pct=5.0, taxa_recebimento_fixa_usd=0.30)
    assert p.liquido(1.0)["liquido_usd"] == 0.0


def test_liquido_com_venda_zero_nao_divide_por_zero():
    p = Programa(chave="g", nome="G", comissao_pct=30.0)
    assert p.liquido(0.0)["efectiva_pct"] == 0.0


def test_relatorio_marca_tudo_como_nao_integrado(tmp_path: Path):
    relatorio = GestorDeAfiliados(tmp_path / "af.json").relatorio()
    assert relatorio["prontos"] == []
    assert relatorio["total"] == len(CATALOGO)
    assert "não está integrado" in relatorio["aviso"] or "Nenhum" in relatorio["aviso"]


def test_relatorio_ordena_pela_comissao_anunciada(tmp_path: Path):
    programas = GestorDeAfiliados(tmp_path / "af.json").relatorio()["programas"]
    comissoes = [p["comissao_pct"] for p in programas]
    assert comissoes == sorted(comissoes, reverse=True)


def test_registar_aprovacao_recusa_id_vazio(tmp_path: Path):
    gestor = GestorDeAfiliados(tmp_path / "af.json")
    with pytest.raises(ValueError, match="id de afiliado vazio"):
        gestor.registar_aprovacao("gumroad", "   ")


def test_registar_aprovacao_recusa_programa_inexistente(tmp_path: Path):
    gestor = GestorDeAfiliados(tmp_path / "af.json")
    with pytest.raises(ValueError, match="desconhecido"):
        gestor.registar_aprovacao("nao-existe", "abc")


def test_registar_aprovacao_persiste_e_o_programa_fica_pronto(tmp_path: Path):
    caminho = tmp_path / "af.json"
    gestor = GestorDeAfiliados(caminho)
    resultado = gestor.registar_aprovacao("gumroad", "gum-abc-123", quando="2026-11-27")
    assert resultado["pronto"] is True

    # Reler do disco: o que não sobrevive a um restart não é estado.
    outro = GestorDeAfiliados(caminho)
    relatorio = outro.relatorio()
    assert "gumroad" in relatorio["prontos"]


def test_estado_corrompido_nao_rebenta(tmp_path: Path):
    caminho = tmp_path / "af.json"
    caminho.write_text("{nao e json", encoding="utf-8")
    gestor = GestorDeAfiliados(caminho)
    assert gestor.relatorio()["prontos"] == []


def test_falta_credenciais_aparece_no_relatorio(tmp_path: Path):
    gestor = GestorDeAfiliados(tmp_path / "af.json")
    # O settings tem `listar_chaves`/`gumroad_access_token`; aqui simula-se o
    # mapa de configurados que o backend passa.
    relatorio = gestor.relatorio({"gumroad": True})
    gum = next(p for p in relatorio["programas"] if p["chave"] == "gumroad")
    assert not any("credenciais" in f for f in gum["falta"])
    assert any("aprovação" in f for f in gum["falta"])


def test_declaracao_de_afiliacao_existe_e_avisa():
    from backend.squads.afiliados import DECLARACAO

    # Exigência legal em quase todas as jurisdições: o leitor tem de saber que
    # a ligação é paga antes de carregar. Uma declaração escondida no rodapé
    # não conta.
    assert "afiliação" in DECLARACAO.lower()
    assert "comissão" in DECLARACAO.lower()
