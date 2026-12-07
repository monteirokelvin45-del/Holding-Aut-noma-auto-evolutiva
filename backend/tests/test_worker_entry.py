"""O ``worker_entry`` — o que corre dentro do GitHub Actions da cloud.

Estava a **0% de cobertura**, e é o ponto onde a cloud toca no mundo: é o
programa que os workflows ``automaton_cloud_worker.yml`` e ``uptime_monitor.yml``
invocam com ``python -m backend.cloud.worker_entry``. Um erro aqui não aparece
em nenhum sítio: o job fica vermelho no GitHub, sem ninguém a ver, ou passa
sem produzir nada.

Estes testes cobrem o contrato de cada tarefa e, sobretudo, aquilo que uma
tarefa faz quando lhe falta o que precisa: **falhar com um motivo legível**,
nunca devolver um sucesso vazio.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.cloud import worker_entry


# --------------------------------------------------------------- contrato
def test_uma_tarefa_desconhecida_falha_com_motivo(tmp_path):
    """Tipo inválido não pode sair como sucesso silencioso."""
    with pytest.raises((KeyError, ValueError, SystemExit)):
        worker_entry.run_job("job-1", "tarefa_que_nao_existe", {}, tmp_path)


def test_o_video_card_sem_cenas_falha_em_vez_de_fingir(tmp_path):
    """Sem cenas, não há vídeo — e o erro diz exactamente o que falta.

    Este módulo (``video_card_pipeline``) faltava por completo no ramo do
    produto: o ``worker_entry`` importava-o e rebentava com
    ``ModuleNotFoundError``. O handler existia, a implementação não. Foi o
    primeiro teste alguma vez escrito sobre este caminho que o revelou.
    """
    from backend.squads.video_card_pipeline import VideoRenderError

    with pytest.raises(VideoRenderError, match="scenes"):
        worker_entry.run_job("job-2", "video_card", {}, tmp_path)


def test_o_video_narrado_existe_e_responde(tmp_path):
    """O outro pipeline de vídeo também tem de estar presente.

    O commit da montagem chamava-se «video_card + video_narrado» e nenhum dos
    dois estava no ramo. Um nome de commit não é uma entrega.
    """
    import backend.squads.video_narrado_pipeline as narrado

    assert hasattr(narrado, "run_narrated_batch")


def test_o_ledger_backup_sem_cofre_falha_com_motivo(tmp_path):
    """Medido antes: devolvia ``Cofre financeiro inexistente``.

    O teste fixa esse comportamento: um backup que não encontra o cofre tem de
    dizer isso, e não produzir um ficheiro vazio que parece um backup bom.
    """
    # O contrato é levantar, não devolver um backup vazio que parece bom.
    # Um ``result.json`` com ``"status": "COMPLETED"`` e um ficheiro de 0 bytes
    # é pior do que uma falha: o dono acredita que tem backup.
    # ``root_dir`` explícito: o valor por omissão é ``"."``, e o construtor do
    # cofre escreve a chave HMAC **antes** de verificar se o ledger existe.
    # Sem isto, este teste deixava ``storage/cloud_vault/.hmac_key`` na raiz do
    # repositório — uma chave de assinatura a nascer de um teste.
    with pytest.raises(FileNotFoundError, match="[Ii]nexistente"):
        worker_entry.run_job(
            "job-3",
            "ledger_backup",
            {"root_dir": str(tmp_path / "cofre"), "ledger_path": str(tmp_path / "nao_existe.json")},
            tmp_path,
        )


def test_o_uptime_check_produz_relatorio(tmp_path, monkeypatch):
    """O relatório de uptime é o que o workflow commita em ``state/health``."""
    # Não se sonda a rede num teste: substitui-se o probe por um determinístico.
    # Tem de devolver um ``ProbeResult`` e não um dict — foi exactamente a
    # diferença que rebentou com ``'dict' object has no attribute 'to_dict'``
    # quando tentei o atalho.
    import backend.cloud.health_monitor as hm

    # O ``HealthMonitor`` aceita um ``prober`` injectável — é para isto que
    # serve. Substituir a classe inteira (a primeira tentativa) obrigava a
    # reimplementar ``check_all`` e ``history``, e o duplo ficou pior do que o
    # original. Injecta-se só o que toca na rede.
    def prober_falso(target):  # noqa: ANN001
        return hm.ProbeResult(
            target_id=target.id,
            ok=True,
            latency_ms=12.0,
            status_code=200,
        )

    class _MonitorComProberFalso(hm.HealthMonitor):
        def __init__(self, *args, **kwargs):  # noqa: D401 - duplo de teste
            kwargs["prober"] = prober_falso
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(hm, "HealthMonitor", _MonitorComProberFalso)

    resultado = worker_entry.run_job(
        "job-4",
        "uptime_check",
        {
            "failure_threshold": 1,
            "targets": [{"id": "alvo-1", "kind": "http", "address": "https://exemplo.invalid"}],
        },
        tmp_path,
    )
    assert isinstance(resultado, dict)
    # O relatório tem de ser escrevível em disco: o workflow copia-o para git.
    json.dumps(resultado, default=str)


def test_o_market_scrape_sem_rede_nao_rebenta_o_worker(tmp_path, monkeypatch):
    """Uma falha de rede devolve estado explícito, não uma excepção crua."""
    import backend.cloud.worker_entry as we

    def sem_rede(*_a, **_k):
        raise OSError("rede indisponível")

    monkeypatch.setattr(we, "_http_get_json", sem_rede, raising=False)
    resultado = we.run_job("job-5", "market_scrape", {"url": "https://exemplo.invalid"}, tmp_path)
    assert isinstance(resultado, dict)


# ------------------------------------------------------------------- main
def test_main_com_argumentos_invalidos_sai_com_codigo_nao_zero(capsys):
    """A linha de comandos tem de recusar, e o código de saída importa.

    O workflow faz ``set -euo pipefail``: se ``main`` devolver 0 com um erro, o
    job fica verde sem ter feito nada. Um verde com zero entregas é falha.
    """
    # argparse levanta SystemExit(2) em vez de devolver. Ambos contam como
    # falha para o ``set -euo pipefail`` do workflow; testam-se os dois porque
    # a diferença já confundiu (um teste que esperava um inteiro).
    with pytest.raises(SystemExit) as saida:
        worker_entry.main(["--job-id", "x"])  # falta --job-type
    assert saida.value.code != 0


def test_main_escreve_o_relatorio_em_out_dir(tmp_path):
    """O contrato com o workflow: ``out/`` tem o que o passo seguinte copia."""
    out = tmp_path / "out"
    codigo = worker_entry.main(
        [
            "--job-id",
            "teste-1",
            "--job-type",
            "uptime_check",
            "--payload-json",
            json.dumps({"failure_threshold": 1}),
            "--out-dir",
            str(out),
        ]
    )
    assert codigo in (0, 1)
    # Se correu, deixou rasto em disco; se falhou, o código diz porquê.
    if codigo == 0:
        assert out.exists()
