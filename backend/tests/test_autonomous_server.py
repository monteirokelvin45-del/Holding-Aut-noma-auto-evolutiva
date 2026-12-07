"""Testes do servidor dedicado: fila, assinatura, cura no arranque e rotas.

O que estes testes provam e o que não provam:

  PROVAM: a fila persiste e sobrevive a reinício; um trabalho que falha cinco
  vezes acaba na dead-letter e não desaparece; o backoff cresce; um snapshot
  adulterado é recusado; o ``auto_heal_on_boot`` restaura o que falta e não toca
  no que está bom; o webhook é idempotente e recusa assinatura errada; o 423
  dispara com o Kill Switch; ``/health`` devolve «desconhecido» em vez de zeros.

  NÃO PROVAM: que exista um servidor 24/7. Um teste corre num portátil durante
  segundos. Isso está declarado em ``docs/servidor_dedicado.md`` e o
  ``/health`` di-lo em cada resposta.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from backend.server.autonomous_server import (
    ESTADO_ADIADO,
    ESTADO_CONCLUIDO,
    ESTADO_MORTO,
    ESTADO_PENDENTE,
    LitestreamGitSync,
    ServerHeartbeatDaemon,
    SQLiteTaskQueue,
    assinar,
    assinatura_valida,
    memoria_disponivel,
)

CHAVE = b"chave-de-teste-nao-e-segredo"


# ---------------------------------------------------------------------------
# Fila
# ---------------------------------------------------------------------------
def test_fila_persiste_entre_instancias(tmp_path: Path) -> None:
    """O ponto da fila é sobreviver a um reinício. Se não sobrevive, é uma lista."""
    caminho = tmp_path / "estado.db"
    primeira = SQLiteTaskQueue(caminho)
    tarefa_id = primeira.enfileirar("replicar", {"a": 1}, prioridade=7)
    primeira.fechar()

    segunda = SQLiteTaskQueue(caminho)
    trabalho = segunda.trabalho(tarefa_id)
    assert trabalho is not None
    assert trabalho["nome"] == "replicar"
    assert trabalho["payload"] == {"a": 1}
    assert trabalho["prioridade"] == 7
    assert trabalho["estado"] == ESTADO_PENDENTE
    segunda.fechar()


def test_prioridade_menor_sai_primeiro(tmp_path: Path) -> None:
    fila = SQLiteTaskQueue(tmp_path / "estado.db")
    fila.enfileirar("baixa", prioridade=100)
    fila.enfileirar("urgente", prioridade=1)
    fila.enfileirar("media", prioridade=50)

    ordem = [fila.reservar()["nome"] for _ in range(3)]
    assert ordem == ["urgente", "media", "baixa"]
    fila.fechar()


def test_adiaso_nao_gasta_tentativa(tmp_path: Path) -> None:
    """Um LLM em baixo não pode queimar os retries de tudo o que passa na fila."""
    fila = SQLiteTaskQueue(tmp_path / "estado.db")
    tarefa_id = fila.enfileirar("llm", max_tentativas=2)
    trabalho = fila.reservar()

    fila.adiar(tarefa_id, "sem provedor de LLM", atraso_s=60)
    linha = fila.trabalho(tarefa_id)
    assert linha["estado"] == ESTADO_ADIADO
    assert linha["tentativas"] == 0
    # Ainda não é elegível: o atraso é real.
    assert fila.reservar() is None
    assert trabalho["id"] == tarefa_id
    fila.fechar()


def test_backoff_cresce_e_vai_para_dead_letter(tmp_path: Path) -> None:
    """Cinco falhas: as esperas crescem, e à quinta o trabalho não desaparece."""
    fila = SQLiteTaskQueue(tmp_path / "estado.db")
    tarefa_id = fila.enfileirar("rebentar", max_tentativas=5)

    esperas = []
    for _ in range(5):
        fila.reservar()
        resultado = fila.falhar(tarefa_id, "erro simulado")
        esperas.append(resultado["espera_s"])
        # Anular a espera para o próximo ciclo o poder tirar outra vez.
        fila._conn.execute("UPDATE tarefas SET proxima_em = 0 WHERE id = ?", (tarefa_id,))
        fila._conn.commit()

    assert resultado["estado"] == ESTADO_MORTO
    # 2**1=2, 2**2=4, 2**3=8, 2**4=16 (±20% de jitter). A primeira espera não
    # conta para a asserção porque o 5.º falhar já é dead-letter.
    assert 1.6 <= esperas[0] <= 2.4
    assert esperas[3] > esperas[1], "o backoff tem de crescer, não ser fixo"

    mortos = fila.mortos()
    assert len(mortos) == 1
    assert mortos[0]["nome"] == "rebentar"
    assert mortos[0]["tentativas"] == 5
    assert fila.estatisticas()["mortos"] == 1
    fila.fechar()


def test_recuperar_em_curso_devolve_trabalho_a_fila(tmp_path: Path) -> None:
    """Um crash a meio deixa o trabalho 'em_curso'. Isso é trabalho perdido."""
    fila = SQLiteTaskQueue(tmp_path / "estado.db")
    fila.enfileirar("longo")
    trabalho = fila.reservar()
    assert trabalho["estado"] == "em_curso"

    # Simula reinício: nova instância sobre o mesmo ficheiro.
    fila.fechar()
    fila2 = SQLiteTaskQueue(tmp_path / "estado.db")
    assert fila2.recuperar_em_curso() == 1
    assert fila2.reservar()["nome"] == "longo"
    fila2.fechar()


def test_nome_vazio_recusado(tmp_path: Path) -> None:
    fila = SQLiteTaskQueue(tmp_path / "estado.db")
    with pytest.raises(ValueError):
        fila.enfileirar("   ")
    fila.fechar()


# ---------------------------------------------------------------------------
# HMAC
# ---------------------------------------------------------------------------
def test_assinatura_hmac_detecta_um_byte_de_diferenca() -> None:
    original = b'{"ledger": {"gross_revenue_usd": 100.0}}'
    adulterado = b'{"ledger": {"gross_revenue_usd": 900.0}}'
    marca = assinar(original, CHAVE)
    assert assinatura_valida(original, CHAVE, marca)
    assert not assinatura_valida(adulterado, CHAVE, marca)
    assert not assinatura_valida(original, b"outra-chave", marca)


def test_envelope_recusa_conteudo_adulterado(tmp_path: Path) -> None:
    """Trocar o conteúdo sem recomputar o HMAC tem de ser detectado."""
    sync = LitestreamGitSync(
        banco=tmp_path / "estado.db", ledger=tmp_path / "ledger.json", chave=CHAVE
    )
    envelope = sync.empacotar("estado.db", b"conteudo verdadeiro")
    assert sync.desempacotar(envelope) == b"conteudo verdadeiro"

    # Adulteração do conteúdo, com o sha256 antigo.
    import base64

    envelope["conteudo_b64"] = base64.b64encode(b"conteudo falso").decode()
    with pytest.raises(ValueError, match="corrompido"):
        sync.desempacotar(envelope)


def test_envelope_recusa_hash_correcto_com_hmac_de_outra_chave(tmp_path: Path) -> None:
    """Recomputar o sha256 não chega: o HMAC é que prova quem escreveu."""
    escritor = LitestreamGitSync(
        banco=tmp_path / "e.db", ledger=tmp_path / "l.json", chave=b"chave-do-atacante"
    )
    leitor = LitestreamGitSync(
        banco=tmp_path / "e.db", ledger=tmp_path / "l.json", chave=CHAVE
    )
    envelope = escritor.empacotar("estado.db", b"dados injectados")
    with pytest.raises(ValueError, match="assinatura inválida"):
        leitor.desempacotar(envelope)


def test_replicar_sem_destino_falha_alto_e_nao_mente(tmp_path: Path) -> None:
    """Sem repo/token: reporta a falha, não finge que replicou."""
    (tmp_path / "estado.db").write_bytes(b"x")
    sync = LitestreamGitSync(
        banco=tmp_path / "estado.db", ledger=tmp_path / "ledger.json", chave=CHAVE
    )
    relatorio = sync.replicar()
    # O banco é obrigatório: falhou. O livro, ausente por não haver receita,
    # vai na lista de enviados como aviso — não finge ter replicado.
    assert not any(e.endswith("estado.db.assinado.json") for e in relatorio["enviados"])
    assert any("estado.db" in f for f in relatorio["falhas"])
    assert sync.ultima_replicacao is None


# ---------------------------------------------------------------------------
# Cura no arranque
# ---------------------------------------------------------------------------
def test_auto_heal_nao_toca_no_que_esta_bom(tmp_path: Path) -> None:
    """Restaurar por cima de dados vivos pode apagar receita registada depois."""
    banco = tmp_path / "estado.db"
    banco.write_bytes(b"banco vivo")
    sync = LitestreamGitSync(banco=banco, ledger=tmp_path / "ledger.json", chave=CHAVE)

    resultado = sync.auto_heal_on_boot()
    assert banco.read_bytes() == b"banco vivo"
    assert any("intacto" in a for a in resultado["acoes"])


def test_auto_heal_repoe_ledger_ilegivel(tmp_path: Path, monkeypatch) -> None:
    """Um ledger presente mas inválido é o mesmo que ausente — só pior disfarçado."""
    ledger = tmp_path / "ledger.json"
    ledger.write_text("{ isto não é json", encoding="utf-8")
    sync = LitestreamGitSync(
        banco=tmp_path / "estado.db", ledger=lambda: ledger, chave=CHAVE
    )

    def restaurar_falso(para, apenas=None):
        # Respeita ``apenas``: o duplo não pode escrever o ledger quando lhe
        # pedem só o banco — isso mascararia o defeito que o teste procura.
        if apenas in (None, "ledger.json"):
            Path(para, "ledger.json").write_text('{"ok": 1}')
        return True

    monkeypatch.setattr(sync, "restaurar", restaurar_falso)
    resultado = sync.auto_heal_on_boot()
    assert any("ledger.json: restaurado" in a for a in resultado["acoes"])


# ---------------------------------------------------------------------------
# Batimento
# ---------------------------------------------------------------------------
def test_batimento_declara_o_que_nao_sabe(tmp_path: Path) -> None:
    """«Desconhecido» é uma resposta. Zero não é."""
    fila = SQLiteTaskQueue(tmp_path / "estado.db")
    batimento = ServerHeartbeatDaemon(fila=fila, intervalo_s=3600)
    estado = batimento.instantaneo()

    assert isinstance(estado["uptime_s"], float)
    ram = estado["ram"]
    # Linux neste ambiente: medido. Fora dele: declarado indisponível.
    assert ram["disponivel"] is True
    assert 0.0 <= ram["usada_fracao"] <= 1.0
    assert estado["tunel"] is None, "sem túnel é None, não string vazia a fingir URL"
    assert estado["fila"]["total"] == 0
    fila.fechar()


def test_memoria_fora_do_linux_declara_indisponivel() -> None:
    """Não se inventa RAM num sistema que não a expõe."""
    dados = memoria_disponivel()
    assert "disponivel" in dados
    if not dados["disponivel"]:
        assert "motivo" in dados
    else:
        assert dados["total_mb"] > 0


def test_batimento_nao_cai_quando_um_provedor_rebenta(tmp_path: Path) -> None:
    def rebentar() -> dict:
        raise RuntimeError("o registo de agentes desapareceu")

    batimento = ServerHeartbeatDaemon(
        fila=SQLiteTaskQueue(tmp_path / "estado.db"),
        estados_de_agentes=rebentar,
        intervalo_s=3600,
    )
    estado = batimento.instantaneo()
    assert "erro" in estado["agentes"]
    assert "registo de agentes desapareceu" in estado["agentes"]["erro"]
    batimento.fila.fechar()


# ---------------------------------------------------------------------------
# Rotas
# ---------------------------------------------------------------------------
def _cliente(tmp_path: Path):
    """App mínima com o router montado e um runtime real sobre tmp_path.

    O cliente leva o token de teste: as escritas do servidor dedicado exigem
    autenticação desde a auditoria de segurança (antes, um POST sem token
    devolvia 202). Os testes verificam o comportamento do handler, não a
    autenticação — essa tem testes próprios em `test_autenticacao_routers.py`.
    """
    import os

    from fastapi import FastAPI

    from backend.api.server_routes import servidor_router
    from backend.server.runtime import ServidorRuntime

    app = FastAPI()
    app.include_router(servidor_router)
    runtime = ServidorRuntime(tmp_path / "servidor")
    app.state.servidor = runtime
    from fastapi.testclient import TestClient

    headers = {"X-Automaton-Token": os.environ.get("API_ACCESS_TOKEN", "")}
    return TestClient(app, headers=headers), runtime


def test_health_responde_e_explica_que_e_local(tmp_path: Path) -> None:
    cliente, runtime = _cliente(tmp_path)
    resposta = cliente.get("/api/v1/server/health")
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["ok"] is True
    assert corpo["semaforo"] in {"verde", "amarelo", "vermelho"}
    assert "alguém o correr" in corpo["aviso"]
    runtime.fila.fechar()


def test_health_sem_runtime_devolve_503_nao_500(tmp_path: Path) -> None:
    """503 = «não está montado». 500 diria que rebentou, e não rebentou."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.server_routes import servidor_router

    app = FastAPI()
    app.include_router(servidor_router)
    resposta = TestClient(app).get("/api/v1/server/health")
    assert resposta.status_code == 503


def test_enqueue_recusa_tipo_desconhecido(tmp_path: Path) -> None:
    cliente, runtime = _cliente(tmp_path)
    resposta = cliente.post("/api/v1/server/tasks/enqueue", json={"nome": "inventado"})
    assert resposta.status_code == 422
    assert "Aceites" in resposta.json()["detail"]
    runtime.fila.fechar()


def test_enqueue_aceita_e_persiste(tmp_path: Path) -> None:
    cliente, runtime = _cliente(tmp_path)
    resposta = cliente.post(
        "/api/v1/server/tasks/enqueue",
        json={"nome": "replicar", "prioridade": 3},
    )
    assert resposta.status_code == 202
    corpo = resposta.json()
    assert corpo["aceite"] is True
    assert runtime.fila.trabalho(corpo["tarefa_id"])["estado"] == ESTADO_PENDENTE
    runtime.fila.fechar()


def test_enqueue_devolve_423_com_kill_switch(tmp_path: Path) -> None:
    """O botão vermelho tem de travar a fila, não só os agentes."""
    from backend.core import security_guard

    cliente, runtime = _cliente(tmp_path)
    try:
        security_guard.kill_switch.engage("teste automático", actor="pytest")
        resposta = cliente.post("/api/v1/server/tasks/enqueue", json={"nome": "replicar"})
        assert resposta.status_code == 423
        assert runtime.fila.estatisticas()["total"] == 0, "nada entrou na fila"
    finally:
        security_guard.kill_switch.release(actor="pytest")
        runtime.fila.fechar()


def test_restore_exige_confirmacao(tmp_path: Path) -> None:
    """Um POST acidental não pode apagar o livro."""
    cliente, runtime = _cliente(tmp_path)
    resposta = cliente.post("/api/v1/server/state/restore", json={"confirmar": False})
    assert resposta.status_code == 400
    assert "confirmar=true" in resposta.json()["detail"]
    runtime.fila.fechar()


def test_backup_sem_destino_devolve_502(tmp_path: Path) -> None:
    """Sem réplica configurada, o backup falha visivelmente. Não é um 200 vazio."""
    cliente, runtime = _cliente(tmp_path)
    resposta = cliente.post("/api/v1/server/state/backup", json={"motivo": "teste"})
    assert resposta.status_code == 502
    assert "não configurada" in resposta.json()["detail"]
    runtime.fila.fechar()


def test_webhook_fornecedor_desconhecido(tmp_path: Path) -> None:
    cliente, runtime = _cliente(tmp_path)
    resposta = cliente.post(
        "/api/v1/server/webhooks/payment",
        json={"provider": "bitcoin", "amount": 10, "currency": "USD"},
    )
    assert resposta.status_code == 422
    runtime.fila.fechar()


def test_webhook_moeda_desconhecida(tmp_path: Path) -> None:
    """1 GBP não vale 1 USD. Recusar é melhor do que converter por engano."""
    cliente, runtime = _cliente(tmp_path)
    resposta = cliente.post(
        "/api/v1/server/webhooks/payment",
        json={"provider": "paypal", "amount": 10, "currency": "GBP"},
    )
    assert resposta.status_code == 422
    assert "GBP" in resposta.json()["detail"]
    runtime.fila.fechar()


def test_webhook_e_idempotente(tmp_path: Path, monkeypatch) -> None:
    """Reenvio do fornecedor não pode duplicar receita — a divisão por fases mentiria."""
    from backend.finance import cfo_treasury

    registos: list[float] = []

    class FalsoCfo:
        def convert_usd_to_mzn(self, valor: float) -> dict:
            return {"rate": 63.5, "mzn": valor * 63.5}

        def record_revenue(self, amount_usd: float, **kwargs) -> dict:
            registos.append(amount_usd)
            return {"gross_usd": amount_usd}

    monkeypatch.setattr(cfo_treasury, "cfo", FalsoCfo())

    cliente, runtime = _cliente(tmp_path)
    corpo = {
        "provider": "mpesa",
        "event_id": "evt-001",
        "amount": 6350.0,
        "currency": "MZN",
        "source": "cliente-1",
    }
    primeira = cliente.post("/api/v1/server/webhooks/payment", json=corpo)
    segunda = cliente.post("/api/v1/server/webhooks/payment", json=corpo)

    assert primeira.status_code == 200
    assert primeira.json()["duplicado"] is False
    assert primeira.json()["conversao"]["usd"] == pytest.approx(100.0)
    assert segunda.json()["duplicado"] is True
    assert registos == [100.0], f"receita duplicada: {registos}"
    runtime.fila.fechar()


def test_webhook_exige_assinatura_quando_ha_segredo(tmp_path: Path, monkeypatch) -> None:
    """Com segredo configurado, um pedido sem assinatura é recusado com 401."""
    from backend.api import server_routes
    from backend.finance import cfo_treasury

    # ``settings`` é uma dataclass congelada: monkeypatch.setattr rebenta. O
    # router lê o segredo de ``server_routes.settings``, por isso troca-se o
    # objecto inteiro por um duplo mínimo — sem tocar no processo.
    monkeypatch.setattr(
        server_routes,
        "settings",
        type("S", (), {"payment_webhook_secret": "segredo-real"})(),
    )

    class FalsoCfo:
        def convert_usd_to_mzn(self, valor: float) -> dict:
            return {"rate": 63.5, "mzn": valor * 63.5}

        def record_revenue(self, amount_usd: float, **kwargs) -> dict:
            return {"gross_usd": amount_usd}

    monkeypatch.setattr(cfo_treasury, "cfo", FalsoCfo())

    cliente, runtime = _cliente(tmp_path)
    corpo = {"provider": "paypal", "event_id": "e1", "amount": 5, "currency": "USD"}
    sem_assinatura = cliente.post("/api/v1/server/webhooks/payment", json=corpo)
    assert sem_assinatura.status_code == 401

    runtime.fila.fechar()


def test_scanner_de_assinatura_usa_o_corpo_cru(tmp_path: Path, monkeypatch) -> None:
    """A assinatura calcula-se sobre os bytes que chegaram, não sobre JSON re-serializado."""
    import hashlib
    import hmac as hmac_lib

    from backend.api import server_routes
    from backend.finance import cfo_treasury

    # ``settings`` é uma dataclass congelada: monkeypatch.setattr rebenta. O
    # router lê o segredo de ``server_routes.settings``, por isso troca-se o
    # objecto inteiro por um duplo mínimo — sem tocar no processo.
    monkeypatch.setattr(
        server_routes,
        "settings",
        type("S", (), {"payment_webhook_secret": "segredo-real"})(),
    )

    class FalsoCfo:
        def convert_usd_to_mzn(self, valor: float) -> dict:
            return {"rate": 63.5, "mzn": valor * 63.5}

        def record_revenue(self, amount_usd: float, **kwargs) -> dict:
            return {"gross_usd": amount_usd}

    monkeypatch.setattr(cfo_treasury, "cfo", FalsoCfo())

    cliente, runtime = _cliente(tmp_path)
    corpo = '{"provider":"wise","event_id":"w1","amount":20,"currency":"USD"}'
    marca = hmac_lib.new(b"segredo-real", corpo.encode(), hashlib.sha256).hexdigest()
    resposta = cliente.post(
        "/api/v1/server/webhooks/payment",
        content=corpo,
        headers={"Content-Type": "application/json", "X-Webhook-Signature": marca},
    )
    assert resposta.status_code == 200, resposta.text
    assert resposta.json()["assinatura_verificada"] is True
    runtime.fila.fechar()


# ---------------------------------------------------------------------------
# Worker
# ---------------------------------------------------------------------------
def test_worker_processa_e_regista_falhas(tmp_path: Path) -> None:
    """Um handler que rebenta não pode matar o worker: o trabalho falha e a fila vive."""
    from backend.server.autonomous_server import TaskWorker

    fila = SQLiteTaskQueue(tmp_path / "estado.db")
    bom = fila.enfileirar("bom", prioridade=1)
    mau = fila.enfileirar("mau", prioridade=2)

    def ok(payload: dict) -> dict:
        return {"feito": True}

    def rebenta(payload: dict) -> dict:
        raise RuntimeError("falha propositada")

    worker = TaskWorker(fila, {"bom": ok, "mau": rebenta}, intervalo_s=0.01)
    worker.arrancar()
    try:
        limite = time.time() + 5
        # Esperar por «a fila estar vazia» não serve: um trabalho que falhou e
        # foi reagendado continua a contar como pendente. Espera-se pelo
        # resultado concreto: o bom concluído e o mau com uma tentativa.
        while time.time() < limite and (
            fila.trabalho(bom)["estado"] != ESTADO_CONCLUIDO
            or fila.trabalho(mau)["tentativas"] < 1
        ):
            time.sleep(0.02)
    finally:
        worker.parar()

    assert fila.trabalho(bom)["estado"] == ESTADO_CONCLUIDO
    assert fila.trabalho(mau)["tentativas"] == 1
    assert fila.trabalho(mau)["estado"] == ESTADO_PENDENTE, "1 falha de 5 → reagenda"
    assert worker.resultado.processados >= 1
    fila.fechar()


def test_worker_nao_retenta_tipo_sem_handler(tmp_path: Path) -> None:
    """Um handler que não existe não aparece por retentar."""
    from backend.server.autonomous_server import TaskWorker

    fila = SQLiteTaskQueue(tmp_path / "estado.db")
    tarefa_id = fila.enfileirar("sem-handler")
    worker = TaskWorker(fila, {}, intervalo_s=0.01)
    worker.arrancar()
    try:
        limite = time.time() + 5
        while time.time() < limite and fila.trabalho(tarefa_id)["estado"] != ESTADO_MORTO:
            time.sleep(0.02)
    finally:
        worker.parar()

    assert fila.trabalho(tarefa_id)["estado"] == ESTADO_MORTO
    assert "sem handler" in fila.mortos()[0]["ultimo_erro"]
    fila.fechar()


def test_livro_de_eventos_sobrevive_a_reinicio(tmp_path: Path) -> None:
    """A idempotência tem de durar mais do que o processo, senão não serve de nada."""
    from backend.api.server_routes import _LivroDeEventos

    caminho = tmp_path / "eventos.jsonl"
    primeiro = _LivroDeEventos(caminho)
    primeiro.marcar("evt-9", {"usd": 10})
    assert primeiro.ja_visto("evt-9")

    segundo = _LivroDeEventos(caminho)
    assert segundo.ja_visto("evt-9")
    assert json.loads(caminho.read_text().strip())["event_id"] == "evt-9"


def test_health_mostra_trabalho_enfileirado_agora(tmp_path: Path) -> None:
    """`/health` tem de reflectir o instante, não a fotografia de há 10 s.

    Defeito medido no servidor a correr: `POST /tasks/enqueue` devolvia
    `tarefa_id: 1` (e a linha estava no SQLite) enquanto `GET /health` dizia
    `fila.total: 0`. O `/health` lia `batimento.instantaneo()`, que é a
    medição do último ciclo do batimento — 10 segundos de desfasamento.

    Na prática: o APK mostrava uma fila vazia com trabalho dentro, e trabalho
    concluído como se ainda estivesse à espera. Um painel que mente sobre o
    trabalho é pior do que não ter painel.
    """
    cliente, runtime = _cliente(tmp_path)

    antes = cliente.get("/api/v1/server/health").json()["estado"]["fila"]
    assert antes["total"] == 0

    resposta = cliente.post(
        "/api/v1/server/tasks/enqueue",
        json={"nome": "verificar_ledger"},
    )
    assert resposta.status_code == 202, resposta.text
    assert resposta.json()["tarefa_id"] >= 1

    # Sem qualquer espera: se isto falhar, o health está a ler a cache.
    depois = cliente.get("/api/v1/server/health").json()["estado"]["fila"]
    assert depois["total"] == 1, (
        "o /health não viu o trabalho enfileirado — está a ler o instantâneo "
        "do batimento em vez de medir agora"
    )
    assert depois["por_fazer"] == 1
    runtime.fila.fechar()
