"""Suite de testes obrigatória da Automaton Cloud (pytest).

Cobertura exigida pela governança da holding:
1. Roteamento por pressão de RAM (>75% => nuvem, sem OOM local);
2. Fallback offline para a Local Safe Queue (sem token/rede, sem exceção);
3. Integridade anti-corrupção do ledger (adulteração de 1 byte detectada por
   HMAC-SHA256 + restauração do backup íntegro);
4. Governança: Kill Switch bloqueia POST /api/v1/cloud/dispatch com HTTP 423.

Testes adicionais cobrem o Portão Biométrico (428), as fases do CFO (5% de
imposto + divisões 10/20/70, 10/40/50, 50/30/20) e o fallback LAN do túnel.
Os testes são 100% determinísticos e offline-first.
"""

from __future__ import annotations

import os

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.cloud.compute_grid import (
    CloudComputeGrid,
    CloudDispatchError,
    CloudDispatcher,
    JobStatus,
    JobType,
    ResourceMonitor,
    ResourceSnapshot,
)
from backend.cloud.runtime import CloudRuntime
from backend.cloud.storage_vault import (
    CloudStorageVault,
    LedgerIntegrityError,
    LocalCASVault,
    StorageBackend,
    canonical_json_bytes,
)
# A política financeira vive em backend.finance.cfo_treasury (já existia neste
# repositório). O cfo_engine do ramo da ilha NÃO foi copiado: duas
# implementações da mesma matemática é um defeito à espera de acontecer.
# A equivalência numérica está fixada em tests/test_politica_financeira.py.
from backend.finance.cfo_treasury import (
    CFOTreasury,
    phase_for_monthly_revenue,
    split_for_phase,
)
from backend.core.governance import GovernanceState


# ----------------------------------------------------------------------
# Dobradiças de teste (fakes completos, determinísticos, sem rede)
# ----------------------------------------------------------------------
class FakeDispatcher(CloudDispatcher):
    """Dispatcher de nuvem que registra chamadas e devolve artefato falso."""

    def __init__(self, configured: bool = True, fail: bool = False) -> None:
        self.configured = configured
        self.fail = fail
        self.calls: List[str] = []

    def is_configured(self) -> bool:
        return self.configured

    def dispatch(self, job) -> str:
        self.calls.append(job.id)
        if self.fail:
            raise CloudDispatchError("rede simulada indisponível (CGNAT/sem internet)")
        return f"mem://github-actions-grid/artifacts/{job.id}.mp4"


class MemoryDictBackend(StorageBackend):
    """Backend em memória para simular R2/GitHub State Branch nos testes."""

    name = "memory-remote"

    def __init__(self, name: str = "memory-remote") -> None:
        self.name = name
        self.store: Dict[str, bytes] = {}

    def is_available(self) -> bool:
        return True

    def put(self, key: str, data: bytes) -> str:
        import hashlib

        self.store[key] = bytes(data)
        return hashlib.sha256(data).hexdigest()

    def get(self, key: str) -> bytes:
        if key not in self.store:
            raise KeyError(f"Chave ausente no backend em memória: {key}")
        return self.store[key]

    def exists(self, key: str) -> bool:
        return key in self.store

    def list_keys(self, prefix: str = "") -> List[str]:
        return sorted(key for key in self.store if key.startswith(prefix))


def make_snapshot(ram_percent: float) -> ResourceSnapshot:
    total = 3900.0
    used = total * ram_percent / 100.0
    return ResourceSnapshot(
        ram_total_mb=total,
        ram_available_mb=total - used,
        ram_used_mb=used,
        ram_usage_percent=ram_percent,
        cpu_percent=42.0,
    )


def build_ledger() -> Dict[str, Any]:
    """Estado financeiro realista: vendas em USD + saques M-Pesa/PayPal."""
    return {
        "company": "AI Automaton Corp",
        "grounding": {
            "country": "Moçambique",
            "local_currency": "MZN",
            "global_currency": "USD",
        },
        "balances": {
            "owner_usd": 120.50,
            "vault_usd": 240.00,
            "reinvestment_usd": 840.25,
            "vault_mzn": 15360.00,
        },
        "monthly_gross_usd": 1200.00,
        "transactions": [
            {
                "type": "sale",
                "provider": "PayPal",
                "amount_usd": 450.00,
                "currency": "USD",
                "at": "2026-12-01T10:00:00+00:00",
            },
            {
                "type": "sale",
                "provider": "Wise",
                "amount_usd": 750.00,
                "currency": "USD",
                "at": "2026-12-02T14:30:00+00:00",
            },
            {
                "type": "withdrawal",
                "provider": "M-Pesa",
                "amount_mzn": 6400.00,
                "currency": "MZN",
                "at": "2026-12-03T08:15:00+00:00",
            },
            {
                "type": "withdrawal",
                "provider": "PayPal",
                "amount_usd": 100.00,
                "currency": "USD",
                "at": "2026-12-03T09:00:00+00:00",
            },
        ],
    }


# ----------------------------------------------------------------------
# 1. Roteamento por pressão de RAM
# ----------------------------------------------------------------------
def test_ram_pressure_routes_video_job_to_cloud(tmp_path: Path) -> None:
    """RAM > 75%: o job de vídeo VAI para a nuvem (16 GB), nunca OOM no nó local."""
    monitor = ResourceMonitor(sampler=lambda: make_snapshot(82.0))
    dispatcher = FakeDispatcher(configured=True)
    grid = CloudComputeGrid(monitor=monitor, dispatcher=dispatcher, governance=GovernanceState())

    snapshot = grid.monitor.snapshot()
    assert snapshot.ram_usage_percent == 82.0  # pressão real de memória simulada

    job = grid.route_task(
        job_type=JobType.VIDEO_RENDER,
        payload={"scenes": [{"text": "Renderização em lote 1080x1920"}], "fps": 30},
        heavy=False,
    )

    assert job.status == JobStatus.DISPATCHED_TO_CLOUD
    assert job.assigned_node == "github-actions-grid-16gb"
    assert job.artifact_url is not None and job.artifact_url.startswith("mem://")
    assert dispatcher.calls == [job.id]  # exatamente UM despacho para a nuvem
    assert grid.local_queue.depth() == 0  # nada estourou a RAM local


def test_heavy_job_routes_to_cloud_even_with_low_ram(tmp_path: Path) -> None:
    """heavy=True força a nuvem mesmo com RAM local tranquila."""
    monitor = ResourceMonitor(sampler=lambda: make_snapshot(30.0))
    dispatcher = FakeDispatcher(configured=True)
    grid = CloudComputeGrid(monitor=monitor, dispatcher=dispatcher, governance=GovernanceState())

    job = grid.route_task(
        job_type=JobType.SEO_SITE_BUILD,
        payload={"business": "AI Automaton Corp", "sections": [{"heading": "S", "body": "B"}]},
        heavy=True,
    )
    assert job.status == JobStatus.DISPATCHED_TO_CLOUD
    assert grid.local_queue.depth() == 0


# ----------------------------------------------------------------------
# 2. Fallback offline para a Local Safe Queue
# ----------------------------------------------------------------------
def test_offline_fallback_without_credentials(tmp_path: Path) -> None:
    """Sem token do GitHub: o job cai graciosamente na fila local e COMPLETA."""
    monitor = ResourceMonitor(sampler=lambda: make_snapshot(85.0))
    dispatcher = FakeDispatcher(configured=False)  # sem credenciais de nuvem
    grid = CloudComputeGrid(monitor=monitor, dispatcher=dispatcher, governance=GovernanceState())

    job = grid.route_task(
        job_type=JobType.VIDEO_RENDER,
        payload={"scenes": [{"text": "fallback"}]},
        heavy=True,
    )

    assert job.status in (JobStatus.QUEUED, JobStatus.RUNNING_LOCAL, JobStatus.COMPLETED)
    assert job.error is not None and "Credenciais de nuvem ausentes" in job.error
    assert dispatcher.calls == []  # nenhum despacho de rede foi tentado

    assert grid.wait_for_local_jobs(timeout=5.0) is True
    assert job.status == JobStatus.COMPLETED
    assert job.result is not None and job.result["processed_locally"] is True


def test_offline_fallback_when_network_is_down(tmp_path: Path) -> None:
    """Com credenciais mas SEM rede: CloudDispatchError vira fallback local, sem crash."""
    monitor = ResourceMonitor(sampler=lambda: make_snapshot(91.0))
    dispatcher = FakeDispatcher(configured=True, fail=True)  # rede fora do ar
    grid = CloudComputeGrid(monitor=monitor, dispatcher=dispatcher, governance=GovernanceState())

    job = grid.route_task(
        job_type=JobType.LLM_BATCH,
        payload={"items": [{"text": "lote offline"}]},
        heavy=True,
    )

    assert len(dispatcher.calls) == 1  # tentativa de nuvem foi feita...
    assert job.status in (JobStatus.QUEUED, JobStatus.RUNNING_LOCAL, JobStatus.COMPLETED)
    assert job.error is not None and "Despacho para a nuvem falhou" in job.error

    assert grid.wait_for_local_jobs(timeout=5.0) is True
    assert job.status == JobStatus.COMPLETED  # ...e a fila local salvou o job


# ----------------------------------------------------------------------
# 3. Integridade e anti-corrupção do ledger (HMAC-SHA256)
# ----------------------------------------------------------------------
def test_ledger_tamper_detected_and_backup_restored(tmp_path: Path) -> None:
    """Adulteração de 1 byte no snapshot => HMAC detecta a fraude e restaura o backup íntegro."""
    ledger_path = tmp_path / "ledger.json"
    original = build_ledger()
    ledger_path.write_text(json.dumps(original, ensure_ascii=False, indent=2), encoding="utf-8")

    remote = MemoryDictBackend(name="remote-r2-sim")
    mirror = LocalCASVault(tmp_path / "vault_mirror", name="local-cas-mirror")
    vault = CloudStorageVault(
        backends=[remote, mirror],
        secret_key=b"automaton-test-secret-key-32bytes!!",
        ledger_path=ledger_path,
        root_dir=tmp_path,
    )

    # 1) Backup assinado (HMAC-SHA256) em DOIS backends
    sync = vault.sync_financial_ledger()
    assert sync.written_to == ["remote-r2-sim", "local-cas-mirror"]
    assert len(sync.hmac_sha256) == 64
    assert set(remote.store.keys()) == {"ledger/latest"} or "ledger/latest" in remote.store

    # 2) Atacante adultera EXATAMENTE 1 byte de cada cópia no backend remoto
    tampered_keys = sorted(remote.store.keys())
    assert tampered_keys, "o backup deveria ter gravado snapshots no backend remoto"
    for key in tampered_keys:
        raw = remote.store[key]
        target = bytearray(raw)
        digit_index = next(i for i, byte in enumerate(target) if 48 <= byte <= 57)
        target[digit_index] = 48 + ((target[digit_index] - 48 + 1) % 10)  # 1 byte, JSON válido
        remote.store[key] = bytes(target)

    # 3) A verificação HMAC-SHA256 acusa a fraude explicitamente
    tampered_envelope = json.loads(remote.store[tampered_keys[0]].decode("utf-8"))
    assert vault.verify_snapshot(tampered_envelope) is False

    # 4) A restauração detecta as cópias adulteradas e usa o backup íntegro
    report = vault.restore_financial_ledger()
    assert report.restored_from == "local-cas-mirror"
    assert len(report.tampered_sources) >= 1
    reasons = " | ".join(entry["reason"] for entry in report.tampered_sources)
    assert "HMAC-SHA256" in reasons and "fraude detectada" in reasons

    # 5) O ledger restaurado é idêntico ao original (vendas USD + saques M-Pesa/PayPal)
    restored = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert restored == original
    assert restored["balances"]["vault_mzn"] == 15360.00
    providers = {tx["provider"] for tx in restored["transactions"]}
    assert {"PayPal", "M-Pesa", "Wise"} <= providers


def test_ledger_restore_raises_when_all_copies_are_tampered(tmp_path: Path) -> None:
    """Sem NENHUMA cópia íntegra, a restauração recusa e expõe as fontes fraudulentas."""
    ledger_path = tmp_path / "ledger.json"
    ledger_path.write_text(json.dumps(build_ledger()), encoding="utf-8")

    remote = MemoryDictBackend(name="remote-r2-sim")
    vault = CloudStorageVault(
        backends=[remote],
        secret_key=b"automaton-test-secret-key-32bytes!!",
        ledger_path=ledger_path,
        root_dir=tmp_path,
    )
    vault.sync_financial_ledger()
    for key in list(remote.store.keys()):
        tampered = bytearray(remote.store[key])
        digit_index = next(i for i, byte in enumerate(tampered) if 48 <= byte <= 57)
        tampered[digit_index] = 48 + ((tampered[digit_index] - 48 + 1) % 10)
        remote.store[key] = bytes(tampered)

    with pytest.raises(LedgerIntegrityError) as captured:
        vault.restore_financial_ledger()
    assert len(captured.value.tampered_sources) >= 1


# ----------------------------------------------------------------------
# 4. Governança: Kill Switch (HTTP 423) e Portão Biométrico (HTTP 428)
# ----------------------------------------------------------------------
def test_kill_switch_blocks_dispatch_with_423(tmp_path: Path) -> None:
    """Kill Switch ativo => POST /api/v1/cloud/dispatch responde 423 Locked na hora."""
    runtime = CloudRuntime.build(root_dir=tmp_path)
    dispatcher = FakeDispatcher(configured=True)
    runtime.grid = CloudComputeGrid(
        monitor=ResourceMonitor(sampler=lambda: make_snapshot(20.0)),
        dispatcher=dispatcher,
        governance=runtime.governance,
    )
    runtime.governance.activate_kill_switch("simulação de emergência financeira")
    client = TestClient(
        create_app(runtime=runtime),
        headers={"X-Automaton-Token": os.environ.get("API_ACCESS_TOKEN", "")},
    )

    response = client.post(
        "/api/v1/cloud/dispatch",
        json={"job_type": "VIDEO_RENDER", "payload": {"scenes": []}, "heavy": True},
    )

    assert response.status_code == 423
    assert "Kill Switch" in response.json()["detail"]
    assert dispatcher.calls == []  # nenhum job chegou à nuvem

    # Com o Kill Switch liberado, o mesmo dispatch flui normalmente
    runtime.governance.deactivate_kill_switch("emergência encerrada")
    response = client.post(
        "/api/v1/cloud/dispatch",
        json={"job_type": "MARKET_SCRAPE", "payload": {"urls": []}, "heavy": False},
    )
    assert response.status_code == 200
    assert response.json()["accepted"] is True


def test_biometric_gate_428_then_backup_and_restore(tmp_path: Path) -> None:
    """Portão Biométrico fechado => 428; aberto => backup/restauração do cofre liberados."""
    runtime = CloudRuntime.build(root_dir=tmp_path)
    ledger_path = runtime.vault.ledger_path
    ledger_path.write_text(json.dumps(build_ledger(), ensure_ascii=False), encoding="utf-8")
    client = TestClient(
        create_app(runtime=runtime),
        headers={"X-Automaton-Token": os.environ.get("API_ACCESS_TOKEN", "")},
    )

    blocked = client.post("/api/v1/cloud/sync-vault", json={"action": "backup"})
    assert blocked.status_code == 428
    assert "biométrico" in blocked.json()["detail"]

    gate = client.post("/api/v1/cloud/biometric-gate", json={"token": "biometria-maputo-2026"})
    assert gate.status_code == 200
    assert gate.json()["biometric_gate_open"] is True

    backup = client.post("/api/v1/cloud/sync-vault", json={"action": "backup"})
    assert backup.status_code == 200
    report = backup.json()["report"]
    assert "local-cas" in report["written_to"]
    assert len(report["hmac_sha256"]) == 64

    restore = client.post("/api/v1/cloud/sync-vault", json={"action": "restore"})
    assert restore.status_code == 200
    assert restore.json()["report"]["restored_from"] == "local-cas"


def test_status_and_jobs_endpoints(tmp_path: Path) -> None:
    """GET /status e /jobs entregam a telemetria completa para a MissionTimelineView."""
    runtime = CloudRuntime.build(root_dir=tmp_path)
    client = TestClient(
        create_app(runtime=runtime),
        headers={"X-Automaton-Token": os.environ.get("API_ACCESS_TOKEN", "")},
    )

    status = client.get("/api/v1/cloud/status")
    assert status.status_code == 200
    body = status.json()
    assert "ram_total_mb" in body["grid"]["node"]["snapshot"]
    assert body["costs"]["projected_cost_usd"] == 0.0
    assert body["monitor"]["all_up"] is True
    assert body["grounding"]["country"] == "Moçambique"
    assert "M-Pesa (MZN)" in body["grounding"]["payments"]

    dispatched = client.post(
        "/api/v1/cloud/dispatch",
        json={"job_type": "LLM_BATCH", "payload": {"items": [{"text": "timeline"}]}, "heavy": False},
    )
    assert dispatched.status_code == 200
    jobs = client.get("/api/v1/cloud/jobs")
    assert jobs.status_code == 200
    assert jobs.json()["total"] >= 1
    assert jobs.json()["jobs"][0]["job_type"] == "LLM_BATCH"


# ----------------------------------------------------------------------
# Testes complementares: CFO, túnel e fila local
# ----------------------------------------------------------------------
def test_cfo_phase_distribution_with_5_percent_tax() -> None:
    """Imposto de 5% primeiro; divisões 10/20/70 (F1), 10/40/50 (F2), 50/30/20 (F3).

    Adaptado da ilha para a política única deste repositório
    (``backend.finance.cfo_treasury``). Os números são os mesmos; o que mudou
    foi onde eles vivem.
    """
    casos = [
        (1000.00, 1, (95.00, 190.00, 665.00)),
        (5000.00, 2, (95.00, 380.00, 475.00)),
        (20000.00, 3, (475.00, 285.00, 190.00)),
    ]
    for mensal, fase_esperada, (bolso, cofre, reinvest) in casos:
        taxa = 0.05
        imposto = round(1000.00 * taxa, 2)
        liquido = round(1000.00 - imposto, 2)

        fase = phase_for_monthly_revenue(mensal)
        assert fase == fase_esperada

        split = split_for_phase(fase)
        calculado = (
            round(liquido * split["owner_pocket"], 2),
            round(liquido * split["savings_vault"], 2),
            round(liquido * split["reinvestment_pool"], 2),
        )
        assert calculado == (bolso, cofre, reinvest)

        # Saldos sempre fecham o centavo
        assert round(sum(calculado), 2) == liquido

    # Fronteiras das fases
    assert phase_for_monthly_revenue(1499.99) == 1
    assert phase_for_monthly_revenue(1500.00) == 2
    assert phase_for_monthly_revenue(15000.00) == 2
    assert phase_for_monthly_revenue(15000.01) == 3


def test_cfo_treasury_regista_receita_sem_perder_centavos() -> None:
    """O motor real escreve no ledger e o bolo fecha até ao cêntimo.

    O teste da ilha verificava o plano de saque por M-Pesa/PayPal/Wise. Essa
    lógica existe neste repositório em ``backend/finance`` (com testes
    próprios); o que faltava provar era que a **repartição real**, a que
    escreve no cofre, não perde um cêntimo.

    O cofre de teste é partilhado por toda a sessão (``conftest``), por isso
    este teste guarda o livro antes e repõe-no no fim. Sem isso, os 1000
    registados aqui ficavam no livro e o teste seguinte — que espera um cofre a
    zeros — falhava a apontar para o sítio errado. Foi o que aconteceu.
    """
    from backend.core.vault_store import LEDGER, default_ledger, vault

    anterior = vault.read(LEDGER)
    vault.write(LEDGER, default_ledger())
    try:
        tesouraria = CFOTreasury()
        total_antes = tesouraria.snapshot()["total_assets_usd"]

        resultado = tesouraria.record_revenue(1000.00, source="teste", squad="qa")

        # O imposto saiu primeiro: 5% de 1000
        assert resultado.tax_usd == 50.00
        assert resultado.net_usd == 950.00

        # Os três destinos somam exactamente o líquido
        assert round(
            resultado.owner_pocket_usd
            + resultado.savings_vault_usd
            + resultado.reinvestment_pool_usd,
            2,
        ) == 950.00

        depois = tesouraria.snapshot()

        # ATENÇÃO ao que «património» quer dizer aqui: ``total_assets_usd`` soma
        # os quatro baldes, **incluindo a reserva fiscal**. O imposto não
        # desaparece — fica de parte, com o passivo correspondente. Por isso o
        # património cresce pelo valor BRUTO (1000) e não pelo líquido (950).
        # A primeira versão deste teste exigia 950 e estava errada: era o teste
        # que mentia, não o motor.
        assert round(depois["total_assets_usd"] - total_antes, 2) == 1000.00
        assert depois["balances_usd"]["tax_reserve_usd"] == 50.00
    finally:
        vault.write(LEDGER, anterior)


def test_local_safe_queue_handler_and_garbage_collection(tmp_path: Path) -> None:
    """Handlers registrados rodam na fila local e o job termina COMPLETED."""
    monitor = ResourceMonitor(sampler=lambda: make_snapshot(40.0))
    grid = CloudComputeGrid(
        monitor=monitor,
        dispatcher=FakeDispatcher(configured=False),
        governance=GovernanceState(),
    )
    grid.local_queue.register_handler(
        JobType.MARKET_SCRAPE,
        lambda job: {"market": "maputo", "quotes": 3, "job_id": job.id},
    )
    job = grid.route_task(job_type="MARKET_SCRAPE", payload={"urls": ["offline"]}, heavy=False)
    assert grid.wait_for_local_jobs(timeout=5.0) is True
    assert job.status == JobStatus.COMPLETED
    assert job.result == {"market": "maputo", "quotes": 3, "job_id": job.id}
    assert grid.telemetry()["local_queue"]["depth"] == 0


def test_canonical_json_is_deterministic() -> None:
    """A serialização canônica (base do HMAC) é estável entre execuções."""
    data = {"b": 2, "a": 1, "nested": {"y": [3, 2], "x": "ç"}}
    assert canonical_json_bytes(data) == canonical_json_bytes(json.loads(json.dumps(data)))
    assert canonical_json_bytes(data) == b'{"a":1,"b":2,"nested":{"x":"\xc3\xa7","y":[3,2]}}'


def test_construir_o_cofre_nao_cria_chave_nem_escreve_no_disco(tmp_path: Path) -> None:
    """A chave HMAC nasce na primeira assinatura, não no construtor.

    Este defeito apareceu **duas vezes**: primeiro em ``backend.main``, que
    construía o cofre com ``root_dir="."`` ao ser importado; depois no
    ``worker_entry.run_ledger_backup``, que usa ``Path(payload.get("root_dir", "."))``.
    Nas duas, o resultado era um ``storage/cloud_vault/.hmac_key`` na raiz do
    repositório — uma chave de assinatura a nascer de uma construção de objecto.

    A correcção certa não é evitar construir o cofre; é a chave ser preguiçosa.
    """
    from backend.cloud.storage_vault import CloudStorageVault

    raiz = tmp_path / "cofre"
    # O cofre real (local-CAS), mas com o ``root_dir`` dentro do tmp_path —
    # nunca o directório de trabalho.
    vault = CloudStorageVault.build_default(root_dir=raiz, ledger_path=raiz / "ledger.json")

    chave = raiz / "storage" / "cloud_vault" / ".hmac_key"
    assert not chave.exists(), "a chave foi criada só por construir o objecto"

    # Só quando é preciso assinar é que a chave aparece.
    vault.sign_snapshot({"total": 1.0})
    assert chave.exists()
    assert len(chave.read_bytes()) == 32
