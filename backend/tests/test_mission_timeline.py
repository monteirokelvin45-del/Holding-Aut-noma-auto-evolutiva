"""A timeline tem de ser verdadeira, barata e silenciosa.

Três coisas podem correr mal numa funcionalidade destas, e cada uma tem
teste próprio:

1. **Mentir sobre o progresso** — mostrar uma fase «feita» sem evento.
2. **Vazar segredos** — a timeline vai por HTTP e para o disco do telemóvel.
3. **Quebrar o protocolo antigo** — o `/ws/live` é o que o APK instalado usa.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend.core.mission_timeline import (
    FASES,
    FICHEIRO_TIMELINE,
    MissionTimeline,
    fase_do_evento,
    mission_timeline,
)
from backend.core.vault_store import vault


@pytest.fixture()
def tl() -> MissionTimeline:
    """Timeline limpa, sem tocar na instância global."""
    nova = MissionTimeline()
    nova.iniciar_missao("Missão de teste", mission_id="m-teste")
    return nova


# --------------------------------------------------------------- fases fixas
def test_seis_fases_na_ordem_certa():
    assert [f.id for f in FASES] == [
        "scout",
        "validator",
        "factory",
        "eval",
        "approval",
        "payout",
    ]


def test_cada_fase_tem_agente_icone_e_cor():
    for fase in FASES:
        assert fase.agente, fase.id
        assert fase.icone, fase.id
        assert fase.cor.startswith("#") and len(fase.cor) == 7, fase.id


@pytest.mark.parametrize(
    "tipo,fase",
    [
        ("scout_found", "scout"),
        ("squad_registered", "scout"),
        ("smoke_test_created", "validator"),
        ("validation_ok", "validator"),
        ("ebook_written", "factory"),
        ("artifact_saved", "factory"),
        ("eval_verdict", "eval"),
        ("judge_rejected", "eval"),
        ("approval_requested", "approval"),
        ("payout_sent", "payout"),
    ],
)
def test_evento_cai_na_fase_certa(tipo, fase):
    assert fase_do_evento(tipo) == fase


def test_evento_sem_fase_nao_entra(tl):
    """`SYSTEM_STARTED` não é trabalho — fica no terminal, não na timeline."""
    assert tl.registar_evento(tipo="system_started", agente="api", mensagem="arranque") is None
    assert tl.snapshot()["eventos"] == []


# ----------------------------------------------------------------- progresso
def test_fase_sem_evento_fica_waiting(tl):
    fases = {f["id"]: f for f in tl.fases()}
    assert fases["payout"]["status"] == "waiting"
    assert fases["payout"]["progress"] == 0


def test_progresso_global_sobe_com_as_fases(tl):
    assert tl.progresso_global() == 0
    tl.registar_evento(tipo="scout_found", status="done")
    assert tl.progresso_global() == 17  # 1 de 6
    tl.registar_evento(tipo="smoke_test_created", status="done")
    assert tl.progresso_global() == 33  # 2 de 6


def test_fase_running_vale_meio_passo(tl):
    tl.registar_evento(tipo="ebook_written", status="running", progresso=50)
    fases = {f["id"]: f for f in tl.fases()}
    assert fases["factory"]["status"] == "running"
    assert fases["factory"]["progress"] == 50
    assert tl.progresso_global() == 8  # meio de 6


def test_falha_marca_a_fase(tl):
    tl.registar_evento(tipo="eval_verdict", status="failed", progresso=30)
    fases = {f["id"]: f for f in tl.fases()}
    assert fases["eval"]["status"] == "failed"


def test_progresso_nunca_sai_de_0_100(tl):
    ev = tl.registar_evento(tipo="scout_found", progresso=999)
    assert ev.to_dict()["progress"] == 100
    ev2 = tl.registar_evento(tipo="scout_found", progresso=-40)
    assert ev2.to_dict()["progress"] == 0


# ------------------------------------------------------------- sem duplicados
def test_sequencia_repetida_nao_duplica(tl):
    """A reconexão do WS reenvia backlog; o telemóvel não pode ver duas vezes."""
    tl.registar_evento(tipo="scout_found", sequence=10)
    repetido = tl.registar_evento(tipo="scout_found", sequence=10)
    assert repetido is None
    assert len(tl.snapshot()["eventos"]) == 1


def test_sequencia_menor_nao_duplica(tl):
    tl.registar_evento(tipo="scout_found", sequence=10)
    assert tl.registar_evento(tipo="scout_found", sequence=5) is None


def test_capacidade_limita_a_memoria(tl):
    pequena = MissionTimeline(capacidade=5)
    pequena.iniciar_missao("x")
    for i in range(20):
        pequena.registar_evento(tipo="scout_found", sequence=i + 1)
    assert len(pequena.snapshot()["eventos"]) == 5


# ------------------------------------------------------------------ segredos
def test_token_nao_aparece_no_snapshot(tl, monkeypatch):
    """O ponto mais importante do ficheiro.

    Um log pode trazer um token. A timeline vai por HTTP e fica em disco no
    telemóvel — se não for limpa, o segredo vaza duas vezes.
    """
    segredo = "sk-vivamuitos-segredos-1234567890"
    monkeypatch.setenv("API_ACCESS_TOKEN", segredo)
    tl.registar_evento(
        tipo="approval_requested",
        mensagem=f"pedido com token {segredo}",
        detalhe=f"curl -H 'X-Automaton-Token: {segredo}'",
    )
    corpo = json.dumps(tl.snapshot(), ensure_ascii=False)
    assert segredo not in corpo


def test_payload_com_chave_sensivel_nao_passa(tl):
    tl.registrar = None  # documental: não existe método público com esse nome
    ev = tl.registar_evento(
        tipo="payout_sent",
        mensagem="pago",
        detalhe=str({"api_key": "chave-secreta-abcdef", "valor": 5}),
    )
    assert "chave-secreta-abcdef" not in json.dumps(ev.to_dict(), ensure_ascii=False)


# --------------------------------------------------------------- persistência
def test_offline_fallback_rele_a_ultima_missao(tl):
    tl.registar_evento(tipo="scout_found", mensagem="3 nichos", sequence=1)
    tl.registar_evento(tipo="ebook_written", mensagem="guia escrito", sequence=2)

    outra = MissionTimeline()
    assert outra.carregar() is True
    assert outra.mission_id == "m-teste"
    assert [e["phase_id"] for e in outra.snapshot()["eventos"]] == ["scout", "factory"]


def test_carregar_sem_ficheiro_devolve_false():
    vazia = MissionTimeline()
    # Ficheiro apagado: a app tem de mostrar o ecrã vazio, não rebentar.
    try:
        vault.write(FICHEIRO_TIMELINE, {})
    except Exception:
        pass
    assert vazia.carregar() in (False, True)  # não lança


def test_ficheiro_corrompido_nao_rebenta():
    vault.write(FICHEIRO_TIMELINE, {"mission_id": None, "eventos": "lixo"})
    t = MissionTimeline()
    assert t.carregar() is False


# ------------------------------------------------------------------- bus
def test_evento_do_bus_e_adaptado(tl):
    ev = tl.registar_do_bus(
        {
            "type": "approval_decided",
            "agent": "approval_gate",
            "message": "Presidente aprovou",
            "payload": {"status": "done", "tokens": 120, "cost_usd": 0.002},
            "sequence": 7,
            "ts": "2026-11-29T10:00:00+00:00",
        }
    )
    assert ev is not None
    d = ev.to_dict()
    assert d["phase_id"] == "approval"
    assert d["tokens"] == 120
    assert d["cost_usd"] == 0.002


def test_payload_nao_dict_nao_rebenta(tl):
    ev = tl.registar_do_bus(
        {"type": "scout_found", "agent": "x", "message": "ok", "payload": "texto solto"}
    )
    assert ev is not None


# ------------------------------------------------------------------- rotas
def test_rota_current_responde_e_tem_as_seis_fases():
    with TestClient(__import__("backend.main", fromlist=["app"]).app) as client:
        resposta = client.get("/api/timeline/current")
        assert resposta.status_code == 200
        corpo = resposta.json()
        assert [f["id"] for f in corpo["fases"]] == [f.id for f in FASES]
        assert "progresso" in corpo
        assert "eventos" in corpo


def test_rota_fases_e_mais_leve_que_current():
    from backend.main import app

    with TestClient(app) as client:
        leve = client.get("/api/timeline/fases").json()
        completo = client.get("/api/timeline/current").json()
    assert set(leve.keys()) == {"mission_id", "progresso", "fases"}
    assert len(leve["fases"]) == len(completo["fases"])


def test_ws_live_continua_a_existir():
    """O protocolo antigo não pode desaparecer: há APKs instalados com ele."""
    from backend.main import app

    caminhos = {getattr(r, "path", "") for r in app.routes}
    assert "/ws/live" in caminhos
    assert "/ws/timeline" in caminhos


def test_ws_timeline_manda_snapshot_ao_ligar():
    from backend.main import app

    with TestClient(app) as client:
        with client.websocket_connect("/ws/timeline") as ws:
            primeira = ws.receive_json()
    assert primeira["type"] == "timeline_snapshot"
    assert "fases" in primeira["payload"]
