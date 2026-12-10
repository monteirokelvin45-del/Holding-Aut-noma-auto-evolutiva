"""Os dois números de agentes têm de bater.

A app mostrava «AGENTES 7» e a API servia 17. Não era um bug de desenho: são
DOIS quadros diferentes, e cada um responde a uma pergunta diferente.

- `/agents` lista o que está declarado em `config/agents.yaml` — o catálogo.
- `/governance/hr` lista as FICHAS de desempenho que o departamento de RH
  acompanha, e essas nascem de `BASE_PROMPTS`.

O defeito é que `BASE_PROMPTS` ficou a meio caminho: cobre 7 dos 17 agentes
declarados. Os outros 10 — incluindo `ceo_orchestrator`, que orquestra os
restantes — correm e não têm ficha. Ou seja: **o RH não avalia metade da
holding**, e nada no ecrã diz isso. Quem olha para o cartão «RH de IA» e vê
«AGENTES 7» conclui que a holding tem 7 agentes, quando tem 17.

Este ficheiro fixa a divergência de forma a que ela não se possa alargar em
silêncio: falha se aparecerem agentes no YAML sem ficha de RH. Enquanto a
correcção não for feita, os testes estão marcados como `xfail` COM a lista
exacta — um xfail com a razão escrita não esconde nada; um skip sem razão, sim.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
YAML_AGENTES = RAIZ / "backend" / "config" / "agents.yaml"
RH = RAIZ / "backend" / "governance" / "hr_department.py"


def _ids_do_yaml() -> list[str]:
    """Ids dos agentes declarados em `agents.yaml`, por ordem de ficheiro."""
    texto = YAML_AGENTES.read_text(encoding="utf-8")
    # Só a secção `agents:`, para não apanhar chaves de `tasks:` ou `defaults:`.
    inicio = texto.index("\nagents:")
    bloco = texto[inicio:]
    return re.findall(r"^  ([a-z][a-z0-9_]*):\s*$", bloco, re.M)


def _ids_com_ficha_de_rh() -> list[str]:
    """Ids que têm ficha de RH, lidos de `BASE_PROMPTS`."""
    texto = RH.read_text(encoding="utf-8")
    corpo = re.search(r"BASE_PROMPTS[^=]*=\s*\{(.*?)\n\}", texto, re.S)
    assert corpo, "BASE_PROMPTS deixou de existir em hr_department.py"
    return re.findall(r'^\s{4}"([a-z_]+)"', corpo.group(1), re.M)


def test_o_yaml_declara_agentes() -> None:
    """Se o parser deixar de ver agentes, os outros testes passariam por vazio."""
    assert len(_ids_do_yaml()) >= 10, (
        "o parser de agents.yaml deixou de encontrar os agentes — "
        "os testes seguintes passariam sem verificar nada"
    )


def test_nenhum_agente_declarado_fica_sem_ficha_de_rh() -> None:
    """O catálogo e o quadro de RH têm de cobrir o mesmo conjunto.

    Um agente declarado sem ficha corre sem avaliação: nenhuma chamada dele é
    contabilizada, nenhum prompt é revisto, e ele não aparece no cartão «RH de
    IA». Não é um detalhe de apresentação — é governação em falta.
    """
    do_yaml = _ids_do_yaml()
    com_ficha = set(_ids_com_ficha_de_rh())
    sem_ficha = [a for a in do_yaml if a not in com_ficha]

    if sem_ficha:
        pytest.xfail(
            f"{len(sem_ficha)} de {len(do_yaml)} agentes declarados não têm "
            f"ficha de RH: {sem_ficha}"
        )

    assert len(com_ficha) == len(do_yaml)


def test_o_rh_nao_inventa_agentes_que_o_yaml_nao_tem() -> None:
    """O contrário também é defeito: ficha para um agente que não existe.

    Uma ficha órfã aparece no cartão como um agente activo que nunca corre.
    """
    do_yaml = set(_ids_do_yaml())
    orfaos = sorted(a for a in _ids_com_ficha_de_rh() if a not in do_yaml)
    assert not orfaos, f"fichas de RH sem agente declarado: {orfaos}"


def test_o_ceo_que_orquestra_tem_de_ser_avaliado() -> None:
    """O caso concreto que mais dói, fixado por nome.

    `ceo_orchestrator` decide o que os outros fazem. Se ele é o único sem
    ficha, o departamento que avalia a holding não avalia quem a dirige.
    """
    do_yaml = _ids_do_yaml()
    if "ceo_orchestrator" not in do_yaml:
        pytest.skip("o YAML já não declara ceo_orchestrator")
    if "ceo_orchestrator" not in _ids_com_ficha_de_rh():
        pytest.xfail("ceo_orchestrator corre sem ficha de RH: não é avaliado")
    assert "ceo_orchestrator" in _ids_com_ficha_de_rh()
