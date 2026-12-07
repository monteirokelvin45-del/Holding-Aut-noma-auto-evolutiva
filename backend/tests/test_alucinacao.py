"""Medir se a IA inventa. Sem modelo, sem rede, sem custo.

O modelo deste projecto é um Qwen3-0.6B. Um modelo desse tamanho inventa
factos de Moçambique — já se mediu. A ancoragem do `system` reduz; estes
testes medem. Sem medir, não se sabe se a taxa de invenção é 5% ou 40%.
"""

from __future__ import annotations

from backend.core import alucinacao as al


FONTES = [
    """
    A holding opera em Maputo, Moçambique. O capital inicial é de 19.90 USD.
    A divisão do lucro segue cinco fases. O PayPal não permite saques para
    bancos moçambicanos. A moeda local é o metical (MZN).
    """
]


def test_texto_apoiado_nas_fontes_passa():
    """Uma paráfrase fiel não pode ser acusada de inventar."""
    texto = "A holding opera em Maputo. O capital inicial é 19.90 USD."
    r = al.avaliar(texto, FONTES)
    assert r.mediu
    assert r.taxa == 0.0
    assert r.sem_apoio == 0


def test_numero_inventado_e_apanhado():
    """O caso que interessa: um valor que ninguém disse."""
    texto = "O capital inicial é de 450.00 USD e a holding tem 12 sócios."
    r = al.avaliar(texto, FONTES)
    assert r.mediu
    assert r.sem_apoio >= 1, "inventou 450.00 e 12 sócios e nada foi assinalado"
    assert r.taxa > 0


def test_alucinacao_real_que_ja_aconteceu():
    """«A moeda é o moeda nacional» foi uma resposta real deste modelo."""
    texto = "A moeda de Moçambique é o moeda nacional e os pagamentos usam Paytm."
    r = al.avaliar(texto, FONTES)
    assert r.sem_apoio >= 1
    assert r.taxa > 0


def test_opiniao_nao_e_medida():
    """Sem números nem datas não há o que conferir — e não se inventa veredicto."""
    r = al.avaliar("A holding está a crescer bem e a equipa está motivada.", FONTES)
    assert not r.mediu
    assert r.total == 0
    assert "nada foi medido" in r.resumo


def test_taxa_zero_sem_medicao_nao_e_prova_de_nada():
    """`taxa == 0` com `mediu == False` não é «0% de alucinação»."""
    r = al.avaliar("Texto sem nada verificável.", FONTES)
    assert r.taxa == 0.0
    assert not r.mediu
    # A distinção tem de estar no dicionário, não só na cabeça de quem lê.
    d = r.to_dict()
    assert d["mediu"] is False
    assert d["total"] == 0


def test_resumo_em_portugues_diz_o_que_aconteceu():
    texto = "O capital é 450.00 USD. A moeda é o metical."
    r = al.avaliar(texto, FONTES)
    assert "de" in r.resumo and "afirmações" in r.resumo


def test_fontes_vazias_marcam_tudo_como_sem_apoio():
    """Sem fontes, tudo o que é verificável fica sem apoio — e diz-se isso."""
    r = al.avaliar("O capital inicial é de 19.90 USD.", [])
    assert r.mediu
    assert r.sem_apoio == 1
    assert r.taxa == 1.0


def test_exemplos_mostram_o_que_faltou():
    """Um número sem explicação não serve a quem vai corrigir o prompt."""
    r = al.avaliar("O capital inicial é de 999.00 USD em Maputo.", FONTES)
    d = r.to_dict()
    assert d["exemplos"]
    assert d["exemplos"][0]["palavras_sem_apoio"]


def test_acentos_nao_alteram_o_veredicto():
    """«Moçambique» e «Mocambique» são a mesma palavra."""
    r = al.avaliar("A holding opera em Mocambique com 19.90 USD.", FONTES)
    assert r.sem_apoio == 0


def test_artefacto_de_tipo_nao_suportado_nao_finge():
    """Um PDF não é lido. Relatório vazio é honesto; fingir medir não seria."""
    import tempfile
    from pathlib import Path

    ficha = Path(tempfile.mkdtemp()) / "x.pdf"
    ficha.write_bytes(b"%PDF-1.4 binario")
    r = al.avaliar_artefacto(str(ficha), FONTES)
    assert not r.mediu
