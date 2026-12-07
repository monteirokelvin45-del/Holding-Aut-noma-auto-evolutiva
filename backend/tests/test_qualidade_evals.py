"""Banco de evals e DSPy local.

O teste central deste ficheiro não é "o DSPy funciona". É que o projecto
**não se engane a si próprio** a olhar para duas médias.

Os números usados aqui foram medidos a sério nesta sessão, com o motor
local: duas rondas do mesmo prompt deram 64.7 e 80.2 de média. Qualquer
"melhoria" menor do que isso é sorte de amostragem, e o código tem de o
dizer — não de a celebrar.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from backend.validation.eval_bench import (
    BancoEvals,
    Caso,
    bootstrap_ic,
    comparar,
    desvio_padrao,
    erro_padrao,
    estado,
    media,
)


# ==========================================================================
# 1. Estatística
# ==========================================================================
def test_media_e_desvio_basicos():
    assert media([1, 2, 3]) == 2
    assert media([]) == 0.0
    assert desvio_padrao([5, 5, 5]) == 0
    # n=1 não tem desvio: devolver 0 fingiria precisão que não existe.
    assert desvio_padrao([7]) == 0.0


def test_erro_padrao_com_um_caso_e_infinito():
    """Uma medição não é uma medida. `inf` obriga quem consome a lidar com isso."""
    assert erro_padrao([80]) == float("inf")
    assert erro_padrao([70, 80, 90, 100]) < desvio_padrao([70, 80, 90, 100])


def test_bootstrap_e_deterministico():
    """Duas execuções do mesmo relatório têm de dar o mesmo intervalo."""
    notas = [70.0, 75.0, 80.0, 85.0, 90.0]
    assert bootstrap_ic(notas) == bootstrap_ic(notas)


def test_bootstrap_contem_a_media():
    notas = [60.0, 70.0, 80.0, 90.0, 100.0]
    baixo, alto = bootstrap_ic(notas)
    assert baixo <= media(notas) <= alto


# ==========================================================================
# 2. A regra que impede a vitória falsa
# ==========================================================================
def test_ruido_medido_nao_e_uma_melhoria():
    """Estes são os números reais de duas rondas do MESMO prompt.

    Se este teste falhar, o projecto voltou a poder anunciar melhorias que
    são ruído.
    """
    ronda_1 = [71.9, 78.4, 31.6, 76.8]   # média 64.7
    ronda_2 = [75.8, 81.1, 83.2, 80.7]   # média 80.2
    resultado = comparar(ronda_1, ronda_2)
    assert resultado["decisao"] == "sem_diferenca_detectavel"
    assert "sobrep" in resultado["motivo"] or "intervalos" in resultado["motivo"]


def test_ganho_real_e_detectado():
    """Com n=8 por versão e 20 pontos de diferença, decide-se."""
    a = [55, 58, 60, 57, 62, 59, 56, 61]
    b = [76, 79, 80, 77, 82, 78, 75, 81]
    assert comparar(a, b)["decisao"] == "b_melhor"


def test_amostra_pequena_nunca_decide():
    """n=3 com 15 pontos de diferença: mesmo assim, não se decide."""
    resultado = comparar([80, 82, 79], [95, 96, 94])
    assert resultado["decisao"] == "amostra_insuficiente"


def test_versao_pior_e_identificada():
    resultado = comparar([85, 88, 84, 86, 87], [60, 62, 58, 61, 59])
    assert resultado["decisao"] == "a_melhor"
    assert resultado["diferenca"] < 0


def test_diferenca_pequena_e_estavel_nao_decide():
    """Duas versões estáveis mas a 3 pontos: abaixo do mínimo útil."""
    a = [80, 81, 79, 80, 81, 79, 80, 80]
    b = [83, 84, 82, 83, 84, 82, 83, 83]
    assert comparar(a, b)["decisao"] == "sem_diferenca_detectavel"


# ==========================================================================
# 3. Banco de casos (ficheiro real, em directório temporário)
# ==========================================================================
def test_banco_guarda_e_le_notas():
    caminho = Path(tempfile.mkdtemp()) / "bench.json"
    banco = BancoEvals(caminho)
    banco.adicionar(Caso(id="c1", content_type="copy", entrada={"tema": "x"}))
    banco.adicionar(Caso(id="c2", content_type="video_short", entrada={"tema": "y"}))
    assert len(banco.casos()) == 2

    banco.registar_nota("c1", "v1", 80.0)
    banco.registar_nota("c1", "v1", 82.0)
    banco.registar_nota("c2", "v1", 78.0)

    resumo = banco.resumo("v1")
    assert resumo["n"] == 3
    assert resumo["media"] == pytest.approx(80.0)
    assert resumo["minimo"] == 78.0


def test_registar_nota_em_caso_inexistente_falha_alto():
    """Silêncio aqui perderia medições sem ninguém notar."""
    banco = BancoEvals(Path(tempfile.mkdtemp()) / "b.json")
    with pytest.raises(KeyError):
        banco.registar_nota("nao_existe", "v1", 50.0)


def test_resumo_de_versao_sem_dados_diz_isso():
    banco = BancoEvals(Path(tempfile.mkdtemp()) / "b.json")
    resumo = banco.resumo("nunca_medida")
    assert resumo["n"] == 0
    assert resumo["nota"] == "sem medições"


def test_estado_lista_versoes_e_avisa():
    caminho = Path(tempfile.mkdtemp()) / "bench.json"
    BancoEvals(caminho).adicionar(Caso(id="c", content_type="copy", entrada={}))
    resultado = estado(caminho)
    assert resultado["casos"] == 1
    assert resultado["diferenca_minima_util"] > 0
    assert "ruído" in resultado["aviso"] or "sorte" in resultado["aviso"]


def test_avaliar_versao_com_repeticao_mede_variância():
    caminho = Path(tempfile.mkdtemp()) / "bench.json"
    banco = BancoEvals(caminho)
    for i in range(2):
        banco.adicionar(Caso(id=f"c{i}", content_type="copy", entrada={"n": i}))
    chamadas = {"n": 0}

    def gerar(caso):
        chamadas["n"] += 1
        return f"texto para {caso.id}"

    def avaliar(saida, tipo):
        return 70.0 if "c0" in saida else 90.0

    resumo = banco.avaliar_versao("v1", gerar, avaliar, repeticoes=2)
    assert chamadas["n"] == 4
    assert resumo["n"] == 4


# ==========================================================================
# 4. DSPy local (só corre se o DSPy estiver instalado)
# ==========================================================================
def test_dspy_estado_e_honesto():
    from backend.validation import dspy_local

    estado_dspy = dspy_local.disponivel()
    assert "disponivel" in estado_dspy
    # Os optimizadores caros têm de estar declarados como excluídos, com motivo.
    for nome in ("MIPROv2", "GEPA"):
        assert nome in estado_dspy["nao_incluidos"]
        assert estado_dspy["nao_incluidos"][nome]


def test_optimizador_caro_e_recusado_com_explicacao():
    from backend.validation import dspy_local

    if not dspy_local.dspy_disponivel():
        pytest.skip("DSPy indisponível")
    resultado = dspy_local.otimizar("x", ["a"], optimizador="MIPROv2")
    assert resultado["ok"] is False
    assert "centenas de chamadas" in resultado["porque"]


def test_engine_do_dspy_serve_o_router_sem_ollama():
    """O motor é o llm_router — sem Ollama, sem chave."""
    from backend.validation import dspy_local

    if not dspy_local.dspy_disponivel():
        pytest.skip("DSPy indisponível")
    motor = dspy_local.MotorRouter()
    assert hasattr(motor, "complete")
    # Não se chama o modelo aqui: 11 s por chamada tornaria a suíte lenta.
    assert motor.estatisticas.chamadas == 0
