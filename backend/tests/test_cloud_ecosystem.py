"""Testes do ecossistema expandido da Automaton Cloud (ideias da pesquisa GitHub).

Cobertura por módulo:
* health_monitor  - upptime/Uptime Kuma: incidentes automáticos, uptime %, status page;
* cost_guard      - guardião do US$ 0.00/mês: bloqueio de despacho fora do tier grátis;
* notifier        - ntfy: entrega multi-canal com spool offline garantido;
* workflow_engine - n8n/Coolify: DAG com templates de output e detecção de ciclos;
* proxy_config    - Caddy/Traefik: auto-HTTPS com headers de segurança;
* API integrada   - /monitor, /costs, /workflows/run ponta a ponta.

100% determinístico e offline-first (nenhum teste depende de rede).
"""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path
from typing import Any, Dict, List

from fastapi.testclient import TestClient

from backend.api.main import create_app
from backend.cloud.compute_grid import (
    CloudComputeGrid,
    JobType,
    ResourceMonitor,
    ResourceSnapshot,
)
from backend.cloud.cost_guard import Budget, CostGuard
from backend.cloud.health_monitor import HealthMonitor, MonitorTarget, ProbeResult
from backend.cloud.notifier import ConsoleChannel, FileSpoolChannel, Notifier, WebhookChannel
from backend.cloud.proxy_config import (
    ProxyConfigError,
    ProxyConfigManager,
    generate_caddyfile,
    generate_traefik_config,
)
from backend.cloud.runtime import CloudRuntime
from backend.cloud.workflow_engine import (
    WorkflowDefinition,
    WorkflowEngine,
    WorkflowError,
    WorkflowStep,
    render_payload,
    revenue_pipeline,
    topological_order,
)
from backend.core.governance import GovernanceState


# ----------------------------------------------------------------------
# Dobradiças determinísticas
# ----------------------------------------------------------------------
class ScriptedProber:
    """Prober com roteiro fixo de sucessos/falhas para testes determinísticos."""

    def __init__(self, script: List[bool]) -> None:
        self._script = list(script)
        self.calls = 0

    def __call__(self, target: MonitorTarget) -> ProbeResult:
        index = min(self.calls, len(self._script) - 1)
        ok = self._script[index]
        self.calls += 1
        return ProbeResult(
            target_id=target.id,
            ok=ok,
            latency_ms=12.5 if ok else 0.0,
            error=None if ok else "timeout simulado",
        )


class OfflineDispatcher:
    """Dispatcher configurado que registra chamadas (nuvem simulada)."""

    def __init__(self) -> None:
        self.calls: List[str] = []

    def is_configured(self) -> bool:
        return True

    def dispatch(self, job) -> str:
        self.calls.append(job.id)
        return f"mem://cloud/{job.id}"


class FailingOpener:
    """Opener urllib que sempre falha (sem internet) para testar o spool offline."""

    def __call__(self, request, timeout=None):
        raise urllib.error.URLError("rede simulada indisponível")


def fake_monitor(ram_percent: float = 40.0) -> ResourceMonitor:
    total = 3900.0
    used = total * ram_percent / 100.0

    def sample() -> ResourceSnapshot:
        return ResourceSnapshot(
            ram_total_mb=total,
            ram_available_mb=total - used,
            ram_used_mb=used,
            ram_usage_percent=ram_percent,
            cpu_percent=10.0,
        )

    return ResourceMonitor(sampler=sample)


def install_pipeline_handlers(grid: CloudComputeGrid) -> None:
    """Handlers locais determinísticos para as etapas do revenue_pipeline."""
    grid.local_queue.register_handler(
        JobType.MARKET_SCRAPE,
        lambda job: {"live": 1, "offline": 2, "market": job.payload.get("market", "Maputo")},
    )
    grid.local_queue.register_handler(
        JobType.SEO_SITE_BUILD,
        lambda job: {
            "pipeline": "seo_deploy_pipeline",
            "sections": len(job.payload.get("sections", [])),
        },
    )
    grid.local_queue.register_handler(
        JobType.LLM_BATCH,
        lambda job: {"count": len(job.payload.get("items", [])), "digest": "d3term1n1st1c"},
    )


# ----------------------------------------------------------------------
# Health Monitor (upptime / Uptime Kuma)
# ----------------------------------------------------------------------
def test_health_monitor_incident_lifecycle_and_uptime(tmp_path: Path) -> None:
    """Falhas consecutivas abrem incidente; recuperação fecha (estilo upptime)."""
    monitor = HealthMonitor(
        history_path=tmp_path / "state" / "health" / "history.json",
        targets=[MonitorTarget(id="api", kind="http", address="https://alvo.teste")],
        prober=ScriptedProber([True, False, False, True]),
        failure_threshold=2,
    )

    monitor.probe_target("api")  # ok
    monitor.probe_target("api")  # falha 1 (ainda sem incidente)
    assert monitor.incidents(include_closed=False) == []

    monitor.probe_target("api")  # falha 2 => incidente ABERTO
    open_now = monitor.incidents(include_closed=False)
    assert len(open_now) == 1
    assert open_now[0]["reason"] == "timeout simulado"

    monitor.probe_target("api")  # recuperação => incidente FECHADO
    all_incidents = monitor.incidents(include_closed=True)
    assert len(all_incidents) == 1
    assert all_incidents[0]["closed_at"] is not None

    assert monitor.uptime_percent("api") == 50.0  # 2 de 4 probes OK
    page = monitor.status_page()
    assert page["all_up"] is True
    assert page["summary"] == "🟩 All systems operational"
    assert page["targets"][0]["uptime_percent"] == 50.0


def test_health_monitor_history_is_persisted_and_reloaded(tmp_path: Path) -> None:
    """Histórico git-native persiste em disco e recarrega em nova instância."""
    history_path = tmp_path / "state" / "health" / "history.json"
    monitor = HealthMonitor(
        history_path=history_path,
        targets=[MonitorTarget(id="lan", kind="local_port", address="127.0.0.1:9")],
        prober=ScriptedProber([True, True]),
    )
    monitor.check_all()
    monitor.check_all()
    assert history_path.exists()

    reloaded = HealthMonitor(
        history_path=history_path,
        targets=[MonitorTarget(id="lan", kind="local_port", address="127.0.0.1:9")],
        prober=ScriptedProber([True]),
    )
    stats = reloaded.response_time_stats("lan")
    assert stats["samples"] == 2  # 2 rodadas x 1 alvo
    assert stats["avg_ms"] == 12.5


# ----------------------------------------------------------------------
# Cost Guard (US$ 0.00/mês)
# ----------------------------------------------------------------------
def test_cost_guard_blocks_dispatch_beyond_free_tier(tmp_path: Path) -> None:
    """Minutos de Actions esgotados => despacho BLOQUEADO, custo projetado US$ 0.00."""
    guard = CostGuard(state_path=tmp_path / "cost_state.json")
    guard.record("github_actions_minutes", 1995.0)

    blocked = guard.check_dispatch("VIDEO_RENDER", heavy=True)
    assert blocked.allowed is False
    assert "esgotado" in blocked.reason
    assert blocked.fallback == "Local Safe Queue"

    ok = guard.check_dispatch("MARKET_SCRAPE", heavy=False)
    assert ok.allowed is True  # 1995 + 4 <= 2000

    assert guard.projected_cost_usd() == 0.00
    status = guard.status()
    assert status["projected_cost_usd"] == 0.00
    assert status["mission"].startswith("US$ 0.00")
    actions = next(b for b in status["budgets"] if b["name"] == "GitHub Actions")
    assert actions["used"] == 1995.0


def test_cost_guard_state_survives_restart(tmp_path: Path) -> None:
    """O consumo registrado persiste entre reinícios do container (anti-reset)."""
    state_path = tmp_path / "cost_state.json"
    first = CostGuard(state_path=state_path)
    first.record("github_actions_minutes", 123.0)
    first.record("r2_storage_gb", 2.5)

    second = CostGuard(state_path=state_path)
    budgets = {b["name"]: b for b in second.status()["budgets"]}
    assert budgets["GitHub Actions"]["used"] == 123.0
    assert budgets["Cloudflare R2"]["used"] == 2.5


def test_cost_guard_blocks_grid_dispatch_with_local_fallback() -> None:
    """Integração: o CloudComputeGrid cai na fila local quando o guardião bloqueia."""
    guard = CostGuard(state_path=None)
    guard.record("github_actions_minutes", 2000.0)
    dispatcher = OfflineDispatcher()
    grid = CloudComputeGrid(
        monitor=fake_monitor(85.0),
        dispatcher=dispatcher,
        governance=GovernanceState(),
        cost_guard=guard,
    )

    job = grid.route_task(
        job_type=JobType.VIDEO_RENDER,
        payload={"scenes": [{"text": "lote pesado"}]},
        heavy=True,
    )
    assert dispatcher.calls == []  # nada foi para a nuvem
    assert job.error is not None and "Cost Guard" in job.error
    assert grid.wait_for_local_jobs(timeout=5.0) is True
    assert job.status.value == "COMPLETED"


# ----------------------------------------------------------------------
# Notifier (ntfy)
# ----------------------------------------------------------------------
def test_notifier_spools_notifications_when_all_channels_fail(tmp_path: Path) -> None:
    """Sem internet, todas as entregas falham mas o spool offline preserva o evento."""
    spool = FileSpoolChannel(tmp_path / "storage" / "notifications")
    notifier = Notifier(
        channels=[WebhookChannel(url="https://ntfy.sh/automaton", opener=FailingOpener())],
        spool=spool,
    )

    report = notifier.notify(
        title="Ledger sincronizado",
        message="Backup HMAC-SHA256 concluído.",
        priority="warning",
        source="storage-vault",
    )
    assert report.results == {"webhook": False}
    assert report.spooled is True

    pending = notifier.pending_spool()
    assert len(pending) == 1
    assert pending[0]["title"] == "Ledger sincronizado"
    assert pending[0]["priority"] == "warning"

    assert spool.mark_sent(pending[0]["id"]) is True
    assert notifier.pending_spool() == []


def test_notifier_history_records_successful_console_delivery(tmp_path: Path) -> None:
    """Console é sempre entregue; o histórico guarda o evento com delivery report."""
    notifier = Notifier(
        channels=[ConsoleChannel()],
        spool=FileSpoolChannel(tmp_path / "spool"),
    )
    report = notifier.notify("Job concluído", "video_render COMPLETED", priority="info")
    assert report.results == {"console": True}
    assert report.spooled is False
    history = notifier.history()
    assert history[0]["delivery"]["delivered_anywhere"] is True


# ----------------------------------------------------------------------
# Workflow Engine (n8n / Coolify)
# ----------------------------------------------------------------------
def test_workflow_engine_runs_dag_with_output_substitution() -> None:
    """Etapas encadeadas: outputs da etapa 1 alimentam o payload da etapa 2."""
    grid = CloudComputeGrid(
        monitor=fake_monitor(30.0),
        dispatcher=OfflineDispatcher(),
        governance=GovernanceState(),
    )
    install_pipeline_handlers(grid)

    definition = WorkflowDefinition(
        name="pipeline_teste",
        steps=[
            WorkflowStep(id="coleta", job_type="MARKET_SCRAPE", payload={"market": "Maputo"}),
            WorkflowStep(
                id="site",
                job_type="SEO_SITE_BUILD",
                depends_on=["coleta"],
                payload={
                    "business": "AI Automaton Corp",
                    "sections": [
                        {
                            "heading": "Dados",
                            "body": "Ao vivo: {{steps.coleta.output.live}}; offline: {{steps.coleta.output.offline}}.",
                        }
                    ],
                },
            ),
        ],
    )
    run = WorkflowEngine(grid).run(definition)

    assert run["status"] == "COMPLETED"
    assert run["steps"]["coleta"]["status"] == "COMPLETED"
    assert run["steps"]["site"]["status"] == "COMPLETED"

    site_jobs = [j for j in grid.list_jobs() if j["job_type"] == "SEO_SITE_BUILD"]
    body = site_jobs[0]["payload"]["sections"][0]["body"]
    assert body == "Ao vivo: 1; offline: 2."  # substituição de template exata


def test_workflow_engine_detects_cycles_and_missing_deps() -> None:
    """Ciclos e dependências fantasmas levantam WorkflowError (falha rápida)."""
    cyclic = [
        WorkflowStep(id="a", job_type="LLM_BATCH", depends_on=["b"]),
        WorkflowStep(id="b", job_type="LLM_BATCH", depends_on=["a"]),
    ]
    try:
        topological_order(cyclic)
        raise AssertionError("ciclo não foi detectado")
    except WorkflowError as exc:
        assert "Ciclo" in str(exc)

    missing = [WorkflowStep(id="a", job_type="LLM_BATCH", depends_on=["fantasma"])]
    try:
        topological_order(missing)
        raise AssertionError("dependência fantasma não foi detectada")
    except WorkflowError as exc:
        assert "fantasma" in str(exc)


def test_render_payload_supports_full_and_partial_tokens() -> None:
    """Templates {{steps.x.output.y}} funcionam em strings cheias e parciais."""
    context = {"scrape": {"output": {"live": 3, "market": "Maputo"}}}
    assert render_payload("{{steps.scrape.output.live}}", context) == 3
    assert (
        render_payload("Mercado {{steps.scrape.output.market}}: {{steps.scrape.output.live}}",
                       context)
        == "Mercado Maputo: 3"
    )
    assert render_payload({"nested": ["{{steps.scrape.output.live}}", 7]}, context) == {
        "nested": [3, 7]
    }


def test_revenue_pipeline_definition_is_a_valid_dag() -> None:
    """O pipeline embutido da holding é um DAG válido e usa os 4 tipos de job."""
    definition = revenue_pipeline()
    ordered = topological_order(definition.steps)
    assert [step.id for step in ordered] == ["scrape", "site", "summary"]
    assert {step.job_type for step in definition.steps} == {
        "MARKET_SCRAPE",
        "SEO_SITE_BUILD",
        "LLM_BATCH",
    }


# ----------------------------------------------------------------------
# Proxy Config (Caddy / Traefik)
# ----------------------------------------------------------------------
def test_proxy_configs_have_https_and_security_headers() -> None:
    """Caddyfile e Traefik gerados trazem auto-HTTPS, health check e headers."""
    url = "https://automaton-xyz.trycloudflare.com"
    caddyfile = generate_caddyfile(url, upstream="127.0.0.1:8000")
    assert "automaton-xyz.trycloudflare.com" in caddyfile
    assert "reverse_proxy 127.0.0.1:8000" in caddyfile
    assert "Strict-Transport-Security" in caddyfile
    assert "healthz /healthz" in caddyfile
    assert "-Server" in caddyfile  # fingerprinting removido

    traefik = generate_traefik_config(url)
    router = traefik["http"]["routers"]["automaton-api"]
    assert router["rule"] == "Host(`automaton-xyz.trycloudflare.com`)"
    assert router["entryPoints"] == ["websecure"]
    service = traefik["http"]["services"]["automaton-api"]["loadBalancer"]
    assert service["servers"][0]["url"] == "http://127.0.0.1:8000"
    assert service["healthCheck"]["path"] == "/healthz"


def test_proxy_config_manager_writes_files_and_reads_registry(tmp_path: Path) -> None:
    """Manager escreve os configs em disco e lê o manifesto assinado do túnel."""
    manager = ProxyConfigManager(output_dir=tmp_path / "storage" / "proxy")
    result = manager.generate_all("https://xyz.trycloudflare.com")
    assert Path(result["caddyfile"]).exists()
    assert Path(result["traefik_dynamic"]).exists()

    registry_path = tmp_path / "tunnel_registry.json"
    registry_path.write_text(
        json.dumps({"endpoint": {"url": "https://abc.trycloudflare.com"}, "signature": "x" * 64}),
        encoding="utf-8",
    )
    from_registry = manager.generate_from_registry(registry_path)
    assert from_registry["host"] == "abc.trycloudflare.com"

    try:
        manager.generate_all("ftp://inválido")
        raise AssertionError("esquema inválido não foi rejeitado")
    except ProxyConfigError as exc:
        assert "esquema inválido" in str(exc)


# ----------------------------------------------------------------------
# API integrada (módulos 1-5 + ecossistema)
# ----------------------------------------------------------------------
def test_api_monitor_costs_and_notifications_endpoints(tmp_path: Path) -> None:
    """Endpoints do ecossistema respondem com telemetria coerente."""
    runtime = CloudRuntime.build(root_dir=tmp_path)
    client = TestClient(create_app(runtime=runtime))

    monitor = client.get("/api/v1/cloud/monitor")
    assert monitor.status_code == 200
    assert monitor.json()["all_up"] is True

    costs = client.get("/api/v1/cloud/costs")
    assert costs.status_code == 200
    assert costs.json()["projected_cost_usd"] == 0.0

    notes = client.get("/api/v1/cloud/notifications")
    assert notes.status_code == 200
    assert notes.json()["history"] == []

    proxy = client.get("/api/v1/cloud/proxy-config")
    assert proxy.status_code == 200
    assert proxy.json()["upstream"] == "127.0.0.1:8000"


def test_api_runs_revenue_pipeline_end_to_end(tmp_path: Path) -> None:
    """POST /workflows/run executa o revenue_pipeline completo com outputs."""
    runtime = CloudRuntime.build(root_dir=tmp_path)
    install_pipeline_handlers(runtime.grid)
    client = TestClient(create_app(runtime=runtime))

    response = client.post("/api/v1/cloud/workflows/run", json={"workflow": "revenue_pipeline"})
    assert response.status_code == 200
    run = response.json()["run"]
    assert run["status"] == "COMPLETED"
    assert set(run["steps"].keys()) == {"scrape", "site", "summary"}
    assert run["steps"]["scrape"]["output"]["market"] == "Maputo"

    listing = client.get("/api/v1/cloud/workflows")
    assert listing.status_code == 200
    assert listing.json()["runs"][0]["workflow_name"] == "revenue_pipeline"
