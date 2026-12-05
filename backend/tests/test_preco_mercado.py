"""Testes do preço de mercado.

O teste que mais importa aqui é o `test_sem_amostras_devolve_none`: ele é a
diferença entre este módulo e o que existia antes. A constante `19.0` nunca
falhava um teste — porque não havia nenhum a perguntar «de onde vem este
número». Um preço `None` falha alto e claro.
"""

from __future__ import annotations

import pytest

from backend.squads import preco_mercado as pm


class TestMediana:
    def test_tres_anuncios_a_vinte(self):
        r = pm.mediana_de([20, 20, 20], "teste")
        assert r is not None
        assert r.usd == 20.0
        assert r.amostras == 3

    def test_outlier_de_agencia_nao_arrasta_a_mediana(self):
        """2000 é uma agência, não o mercado. A média diria 515; a mediana 20."""
        r = pm.mediana_de([20, 20, 20, 2000], "teste")
        assert r is not None
        assert r.usd == 20.0

    def test_zero_nao_conta_como_preco(self):
        """«A combinar» chega como 0 e não pode puxar a mediana para baixo."""
        r = pm.mediana_de([0, 20, 20, 20], "teste")
        assert r is not None
        assert r.usd == 20.0
        assert r.amostras == 3

    def test_valores_absurdos_sao_descartados(self):
        r = pm.mediana_de([20, 20, 20, 999999, -5], "teste")
        assert r is not None
        assert r.usd == 20.0
        assert r.amostras == 3

    def test_texto_no_lugar_de_numero_nao_rebenta(self):
        r = pm.mediana_de([20, "vinte", None, 22, 18], "teste")
        assert r is not None
        assert r.amostras == 3

    def test_lista_vazia_devolve_none(self):
        assert pm.mediana_de([], "teste") is None

    def test_so_lixo_devolve_none(self):
        assert pm.mediana_de([0, -1, "x", None, 10_000], "teste") is None


class TestConfianca:
    def test_uma_amostra_e_confianca_baixa(self):
        r = pm.mediana_de([20], "teste")
        assert r is not None and r.confianca == "baixa"

    def test_cinco_amostras_e_confianca_alta(self):
        r = pm.mediana_de([18, 19, 20, 21, 22], "teste")
        assert r is not None and r.confianca == "alta"

    def test_a_nota_admite_amostra_pequena(self):
        r = pm.mediana_de([20, 21], "teste")
        assert r is not None
        assert "amostra pequena" in r.nota


class TestDecidir:
    def test_sem_amostras_devolve_none_e_nao_uma_constante(self):
        """O teste central deste ficheiro.

        Antes: `19.0` ou `9.0`, sempre, sem olhar para nada.
        Agora: `None`, com motivo. Um None obriga quem lê a decidir.
        """
        d = pm.decidir("infoproducts_affiliate")
        assert d["preco_usd"] is None
        assert d["origem"] == "desconhecido"
        assert "inventado" in d["motivo"] or "sem preço" in d["motivo"]

    def test_com_amostras_o_mercado_manda(self):
        d = pm.decidir("infoproducts_affiliate", [18, 20, 22, 25, 19])
        assert d["preco_usd"] == 20.0
        assert d["origem"] == "mercado"
        assert d["detalhe"]["confianca"] == "alta"

    def test_mercado_abaixo_do_piso_nao_produz(self):
        """3 USD por um ebook não paga o esforço de o escrever e publicar."""
        d = pm.decidir("micro_saas", [2, 3, 3, 4])
        assert d["preco_usd"] is None
        assert d["origem"] == "mercado_abaixo_do_piso"
        assert "piso" in d["motivo"]

    def test_sugestao_do_llm_e_marcada_como_nao_verificada(self):
        d = pm.decidir("micro_saas", preco_sugerido_pelo_llm=27.0)
        assert d["preco_usd"] == 27.0
        assert d["origem"] == "llm_sem_mercado"
        assert "NÃO é um preço verificado" in d["motivo"]

    def test_sugestao_absurda_do_llm_e_recusada(self):
        d = pm.decidir("micro_saas", preco_sugerido_pelo_llm=99_999.0)
        assert d["preco_usd"] is None

    def test_sugestao_a_zero_do_llm_e_recusada(self):
        d = pm.decidir("micro_saas", preco_sugerido_pelo_llm=0.0)
        assert d["preco_usd"] is None

    def test_o_mercado_vence_a_sugestao_do_modelo(self):
        """Se há amostras reais, um modelo pequeno não lhes passa à frente."""
        d = pm.decidir(
            "infoproducts_affiliate",
            [18, 20, 22, 25, 19],
            preco_sugerido_pelo_llm=99.0,
        )
        assert d["preco_usd"] == 20.0
        assert d["origem"] == "mercado"


class TestTermos:
    def test_todo_o_tipo_conhecido_tem_termo_de_pesquisa(self):
        for tipo in ("infoproducts_affiliate", "micro_saas", "video_factory"):
            assert tipo in pm.TERMOS_POR_TIPO

    def test_tipo_desconhecido_nao_rebenta(self):
        assert pm.para_o_tipo("tipo_que_nao_existe", None) is None
        assert pm.para_o_tipo("tipo_que_nao_existe", [20, 20, 20]) is not None


class TestIntervalo:
    def test_o_intervalo_e_plausivel(self):
        assert pm.MINIMO_USD < pm.PISO_OPERACIONAL_USD < pm.MAXIMO_USD

    def test_o_piso_esta_dentro_do_intervalo_aceite(self):
        """Se o piso estivesse fora, toda a gente seria rejeitada ou aceite."""
        assert pm._limpar([pm.PISO_OPERACIONAL_USD]) == [pm.PISO_OPERACIONAL_USD]
