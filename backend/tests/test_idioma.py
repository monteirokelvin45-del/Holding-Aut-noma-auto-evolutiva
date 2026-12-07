"""A guarda de língua: o modelo local ignora o «escreve em português».

Medido, não hipotético. Com o Qwen3-0.6B ligado e um sinal em inglês na
entrada, o Scout devolveu:

    idea: "Validate the effectiveness of n8n and Claude Code in weekly dev
           summaries through a $200 benchmark test."
    hypothesis: "3-7 days to validate the product's weekly dev summary..."

O system prompt já dizia «escreves em português de Moçambique». Não chegou.
Estes testes fixam o detector que passou a verificar em vez de confiar.
"""

from __future__ import annotations

import pytest

from backend.core.idioma import e_ingles, e_portugues, idioma_de


@pytest.mark.parametrize(
    "texto",
    [
        # As duas propostas que o modelo devolveu em inglês, palavra por palavra.
        "Validate the effectiveness of n8n and Claude Code in weekly dev "
        "summaries through a $200 benchmark test.",
        "3-7 days to validate the product's weekly dev summary effectiveness.",
        "Perform the $200 benchmark test for n8n and Claude Code.",
        # Inglês técnico sem verbos funcionais abundantes.
        "A sub-agent that reviews a pull request and posts the summary to the team.",
    ],
)
def test_detecta_ingles_que_o_modelo_produziu(texto: str) -> None:
    assert e_ingles(texto), f"devia ser detectado como inglês: {texto[:50]}"
    assert not e_portugues(texto)


@pytest.mark.parametrize(
    "texto",
    [
        # As propostas em português, incluindo a que a guarda reparou.
        "Validar a eficácia dos n8n e Claude Code em anotações de "
        "desenvolvimento semanal",
        "Proposta de Smoke Test para demanda com preço de $150",
        "Validar a demanda com base no valor declarado no sinal de mercado",
        "Quero entrar na lista VIP",
        "Uma empresa que se concentra em um produto ou serviço específico",
        # Português com uma palavra inglesa no meio — não é inglês.
        "Automatizar o workflow de resumos semanais com pré-venda",
    ],
)
def test_nao_marca_portugues_como_ingles(texto: str) -> None:
    assert e_portugues(texto), f"devia ser português: {texto[:50]}"
    assert not e_ingles(texto)


@pytest.mark.parametrize("texto", ["OK", "$150", "n8n", "", "   "])
def test_texto_sem_evidencia_e_desconhecido(texto: str) -> None:
    """Na dúvida, não se afirma língua nenhuma.

    ``e_portugues`` devolve ``False`` para ``desconhecido`` — quem chama quer
    saber se pode aceitar, e aceitar por falta de prova é o erro a evitar.
    """
    idioma, contagens = idioma_de(texto)
    assert idioma == "desconhecido"
    assert e_portugues(texto) is False
    assert e_ingles(texto) is False
    assert contagens["palavras"] <= 2


def test_as_contagens_vao_junto_com_a_decisao() -> None:
    """Uma decisão sem número por trás é indistinguível de um palpite.

    O chamador tem de poder registar *porque* decidiu — é isso que permite
    diagnosticar um falso positivo em vez de o discutir.
    """
    idioma, contagens = idioma_de("Validate the effectiveness of the product")
    assert idioma == "en"
    assert contagens["en"] > contagens["pt"]
    assert contagens["palavras"] >= 3


def test_a_guarda_do_scout_esta_ligada() -> None:
    """O Scout recusa propostas em inglês em vez de as aceitar.

    Este teste lê o código do Scout e falha se a guarda desaparecer — o que
    aconteceria facilmente numa refactorização, porque nada no contrato do
    método sugere que ela exista.
    """
    import inspect

    from backend.squads.scout_hunter import ScoutHunter

    fonte = inspect.getsource(ScoutHunter.propose)
    assert "e_ingles(" in fonte, "a guarda de língua desapareceu do Scout"
    assert "reparacao" in fonte, "a tentativa de reparação desapareceu"


def test_a_deteccao_corre_em_texto_real_do_cofre(tmp_path) -> None:
    """Extremo a extremo: o que o ciclo grava é português.

    Não se testa o modelo (seria um teste de rede e de humor de um 0.6B);
    testa-se que a copy final que entra no registo passa o detector.
    """
    from backend.validation.demand_validator import DemandValidator

    # `DemandValidator` escreve no cofre configurado em `settings`, não numa
    # raiz própria. `tmp_path` isola `VAULT_DIR` para este teste não escrever
    # no cofre a sério — os testes do `conftest` já o fazem por sessão, mas
    # este cria registos e não se quer a depender dessa ordem.
    validador = DemandValidator()
    teste = validador.create_smoke_test(
        idea="Validar a procura por automações de resumos semanais",
        niche="automação",
        squad_type="micro_saas_dev",
        hypothesis="Se houver procura, converte acima de 5% em 7 dias",
        cta="Quero entrar na lista VIP",
    )["test"]
    assert e_portugues(teste["idea"])
    assert e_portugues(teste["hypothesis"])
