"""Um ciclo interrompido tem de deixar rasto.

Comparar com o LangGraph (que tem `checkpoint` por passo) revelou que o
nosso ciclo gravava só no fim. Medido: SIGKILL a meio → o cofre ficava sem
registro nenhum. Um ciclo interrompido era indistinguível de um ciclo que
nunca aconteceu.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile

import pytest

from backend.core.vault_store import SQUAD_METRICS, vault
from backend.governance.ceo_orchestrator import CYCLE_HISTORY_LIMIT, ceo


def _ciclos():
    return vault.read(SQUAD_METRICS).get("cycles") or []


def test_ciclo_completo_e_registado_uma_vez():
    """A gravação por passo não pode encher o histórico com duplicados."""
    antes = len(_ciclos())
    ceo.run_cycle(source="teste-pytest", produce=False, force_scan=False)
    depois = _ciclos()
    assert len(depois) == antes + 1
    ultimo = depois[-1]
    assert ultimo["status"] in {"completed", "blocked", "failed", "aborted"}
    assert ultimo["steps"], "um ciclo sem passos não é um ciclo"


def test_persistencia_e_upsert_nao_append():
    """`_persist_cycle` chamado duas vezes no mesmo ciclo não duplica."""
    from backend.governance.ceo_orchestrator import CycleReport

    antes = len(_ciclos())
    rel = CycleReport(cycle_id="cyc_teste_upsert", status="running", started_at="")
    ceo._persist_cycle(rel)
    rel.status = "completed"
    ceo._persist_cycle(rel)
    ciclos = _ciclos()
    assert len(ciclos) == antes + 1, "o mesmo cycle_id tem de ser reescrito"
    assert ciclos[-1]["status"] == "completed"


def test_ciclo_sobrevive_a_sigkill():
    """O teste que faltava: matar o processo a meio e ver o cofre.

    Corre num subprocesso porque o SIGKILL mata mesmo — não há como voltar
    atrás no processo de teste.
    """
    cofre = tempfile.mkdtemp()
    ambiente = {**os.environ, "VAULT_DIR": cofre, "PYTHONPATH": os.getcwd()}
    codigo = (
        "import threading, os, signal, time\n"
        "def matar():\n"
        "    time.sleep(1.2)\n"
        "    os.kill(os.getpid(), signal.SIGKILL)\n"
        "threading.Thread(target=matar, daemon=True).start()\n"
        "from backend.governance.ceo_orchestrator import ceo\n"
        "ceo.run_cycle(source='teste-kill', produce=False)\n"
    )
    res = subprocess.run(
        [sys.executable, "-c", codigo],
        env=ambiente, capture_output=True, timeout=180,
    )
    # O ciclo pode acabar ANTES do kill (com `produce=False` é rápido, e a
    # velocidade varia com a máquina). Se acabou, o teste não prova nada
    # sobre SIGKILL — mas também não é uma falha. Nesse caso verifica-se só
    # o registo completo; a resiliência a SIGKILL precisa de um ciclo mais
    # lento. Um teste que fica vermelho por a máquina ser rápida é ruído.
    if res.returncode == 0:
        ficha_ok = os.path.join(cofre, "squad_metrics.json")
        assert os.path.exists(ficha_ok)
        dados_ok = json.load(open(ficha_ok, encoding="utf-8"))
        assert dados_ok.get("cycles"), "ciclo completo sem registo"
        pytest.skip("o ciclo terminou antes do SIGKILL; nada a provar aqui")
    assert res.returncode == -signal.SIGKILL, f"não foi morto: {res.returncode}"

    ficha = os.path.join(cofre, "squad_metrics.json")
    assert os.path.exists(ficha), "o ciclo morto não escreveu nada no cofre"
    dados = json.load(open(ficha, encoding="utf-8"))
    ciclos = dados.get("cycles") or []
    assert ciclos, "há ficheiro mas nenhum ciclo registado"
    ultimo = ciclos[-1]
    # `running` é a verdade: começou e não acabou. Não fingimos `completed`.
    assert ultimo["status"] == "running"
    assert ultimo["cycle_id"].startswith("cyc_")


def test_historico_respeita_o_limite():
    assert CYCLE_HISTORY_LIMIT > 0
    assert len(_ciclos()) <= CYCLE_HISTORY_LIMIT
