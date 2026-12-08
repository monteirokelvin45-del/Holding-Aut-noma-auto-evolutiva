"""Testes da Fase 2 que não precisam de cloud: configuração e smoke test.

Três perguntas, todas respondíveis offline:

1. O `render.yaml` e os workflows são YAML válido com o que o deploy exige?
   (Um erro de indentação num workflow só se descobre 40 minutos depois, no
   Actions, quando já ninguém está a olhar.)
2. O `smoke_host.py` sabe distinguir sucesso de falha? Um smoke que diz "OK"
   com o host em baixo é pior do que não ter smoke.
3. O `.env.example` continua sem valores?

O que **não** se testa aqui: a URL real. Não existe até o Presidente criar as
contas — e é por isso que o smoke é testado com respostas simuladas, não com
uma promessa.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Dict

import httpx
import yaml

RAIZ = Path(__file__).resolve().parents[2]
WORKFLOWS = RAIZ / ".github" / "workflows"


def _gatilho(dados: Dict[str, Any]) -> Any:
    """O YAML 1.1 (PyYAML) lê a chave ``on`` como booleano ``True``.

    O Actions usa YAML 1.2, onde ``on`` é texto. Se o teste exigir ``dados["on"]``
    falha nos dois ficheiros certos — foi o que aconteceu à primeira. Aceitar
    as duas leituras é o correcto: o ficheiro está certo, o parser é que difere.
    """
    return dados.get("on", dados.get(True))


def _carregar_smoke():
    caminho = RAIZ / "scripts" / "smoke_host.py"
    spec = importlib.util.spec_from_file_location("smoke_host_teste", caminho)
    modulo = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules["smoke_host_teste"] = modulo
    spec.loader.exec_module(modulo)
    return modulo


# ---------------------------------------------------------------- YAML
def test_todos_os_workflows_sao_yaml_valido() -> None:
    ficheiros = sorted(WORKFLOWS.glob("*.yml"))
    assert len(ficheiros) >= 10
    for caminho in ficheiros:
        dados = yaml.safe_load(caminho.read_text(encoding="utf-8"))
        assert isinstance(dados, dict), caminho.name
        gatilho = _gatilho(dados)
        assert gatilho, f"{caminho.name} sem gatilho"
        assert "jobs" in dados, f"{caminho.name} sem jobs"


def test_workflow_de_deploy_existe_e_faz_smoke() -> None:
    caminho = WORKFLOWS / "03_deploy_backend.yml"
    texto = caminho.read_text(encoding="utf-8")
    dados = yaml.safe_load(texto)

    gatilho = _gatilho(dados)
    assert "push" in gatilho and "workflow_dispatch" in gatilho
    assert "scripts/smoke_host.py" in texto
    assert "secrets.RENDER_DEPLOY_HOOK" in texto
    assert "secrets.AUTOMATON_BASE_URL" in texto
    # O hook é um segredo: o URL de deploy nunca pode aparecer no ficheiro.
    assert "api.render.com/deploy" not in texto


def test_workflow_keep_alive_tem_cron_de_doze_minutos() -> None:
    dados = yaml.safe_load((WORKFLOWS / "07_manter_host.yml").read_text(encoding="utf-8"))

    cron = _gatilho(dados)["schedule"][0]["cron"]
    assert cron == "*/12 * * * *"
    assert dados["permissions"]["issues"] == "write"


def test_keep_alive_sem_url_nao_alerta_em_ciclo() -> None:
    """Sem host ainda, o keep-alive tem de calar-se.

    A primeira versão falhava quando ``AUTOMATON_BASE_URL`` estava vazio: a
    cada 12 minutos um job vermelho e uma issue nova. Um alerta que dispara
    quando não há nada avariado ensina a ignorar alertas — e depois o alerta
    verdadeiro passa despercebido.
    """
    texto = (WORKFLOWS / "07_manter_host.yml").read_text(encoding="utf-8")

    assert "host_configurado=false" in texto
    assert "keep-alive inactivo" in texto
    assert "steps.smoke.outputs.host_configurado == 'true'" in texto


def test_render_yaml_aponta_para_o_health_e_plano_free() -> None:
    dados = yaml.safe_load((RAIZ / "render.yaml").read_text(encoding="utf-8"))
    servico = dados["services"][0]

    assert servico["plan"] == "free"
    assert servico["healthCheckPath"] == "/health"
    assert "uvicorn backend.main:app" in servico["startCommand"]
    assert "requirements-deploy.txt" in servico["buildCommand"]
    chaves = {v["key"] for v in servico["envVars"]}
    assert {"API_ACCESS_TOKEN", "SUPABASE_URL", "SUPABASE_SERVICE_KEY"} <= chaves
    # Nada de valores de segredo no repo.
    for var in servico["envVars"]:
        if var["key"] in {"API_ACCESS_TOKEN", "SUPABASE_SERVICE_KEY"}:
            assert var.get("value") is None and var.get("sync") is False


def test_env_example_nao_tem_valores_para_segredos() -> None:
    linhas = (RAIZ / ".env.example").read_text(encoding="utf-8").splitlines()
    for chave in ("SUPABASE_URL", "SUPABASE_SERVICE_KEY", "AUTOMATON_BASE_URL"):
        correspondentes = [linha for linha in linhas if linha.startswith(f"{chave}=")]
        assert correspondentes, f"{chave} não documentada"
        for linha in correspondentes:
            assert linha.strip() == f"{chave}=", f"{chave} tem valor no exemplo"


# ---------------------------------------------------------------- smoke
def _cliente(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _servidor_saudavel(token: str = "segredo-do-apk") -> Any:  # noqa: S107 - é um teste
    import hashlib

    impressao = hashlib.sha256(token.encode()).hexdigest()[:12]
    health = {
        "status": "ok",
        "version": "1.0.0",
        "env": "production",
        "websocket_disponivel": True,
        "token_exigido": impressao,
        "vault": {"cloud": {"ativo": True, "espelhados": 3}},
    }
    brain = {
        "providers": [{"name": "ovhcloud", "state": "healthy"}],
        "summary": {"healthy": 1, "degraded": 0, "down": 0, "verificados": []},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        caminho = request.url.path
        if caminho == "/health":
            return httpx.Response(200, json=health, request=request)
        if caminho == "/api/brain/status":
            return httpx.Response(200, json=brain, request=request)
        if caminho == "/auth/verificar":
            if request.headers.get("x-automaton-token") == token:
                return httpx.Response(200, json={"ok": True}, request=request)
            return httpx.Response(401, json={"detail": "sem token"}, request=request)
        return httpx.Response(404, request=request)

    return handler


def test_smoke_passa_com_host_saudavel_e_token_certo() -> None:
    smoke = _carregar_smoke()

    resultado = smoke.verificar_host(
        "https://exemplo.test", "segredo-do-apk", cliente=_cliente(_servidor_saudavel())
    )

    assert resultado.ok is True
    nomes = [c["check"] for c in resultado.checks]
    assert "GET /health" in nomes
    assert "GET /api/brain/status" in nomes
    assert "token do APK coincide com o servidor" in nomes
    assert "GET /auth/verificar com token" in nomes


def test_smoke_falha_com_token_errado() -> None:
    smoke = _carregar_smoke()

    resultado = smoke.verificar_host(
        "https://exemplo.test", "token-errado", cliente=_cliente(_servidor_saudavel())
    )

    assert resultado.ok is False
    falhas = [c["check"] for c in resultado.checks if not c["ok"]]
    assert "token do APK coincide com o servidor" in falhas
    assert "GET /auth/verificar com token" in falhas


def test_smoke_falha_com_host_em_baixo() -> None:
    smoke = _carregar_smoke()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="bad gateway", request=request)

    resultado = smoke.verificar_host("https://exemplo.test", "", cliente=_cliente(handler))

    assert resultado.ok is False
    assert resultado.checks[0]["detalhe"]["http"] == 502


def test_smoke_falha_com_health_sem_ok() -> None:
    smoke = _carregar_smoke()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "degraded"}, request=request)
        return httpx.Response(200, json={"summary": {}}, request=request)

    resultado = smoke.verificar_host("https://exemplo.test", "", cliente=_cliente(handler))

    assert resultado.ok is False


def test_smoke_sem_url_sai_com_erro(capsys: Any) -> None:
    smoke = _carregar_smoke()

    codigo = smoke.main(["--url", ""])

    assert codigo == 2
    assert "sem URL" in capsys.readouterr().out


def test_acordar_supabase_envia_ping() -> None:
    smoke = _carregar_smoke()
    pedidos: list[Dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "corpo": json.loads(request.content) if request.content else None,
            }
        )
        return httpx.Response(201, request=request)

    assert smoke.acordar_supabase(
        "https://abc.supabase.co", "chave-teste", cliente=_cliente(handler)
    )
    assert pedidos[0]["url"].endswith("/rest/v1/pings")
    assert pedidos[0]["headers"]["apikey"] == "chave-teste"
    assert pedidos[0]["corpo"] == {"origem": "github-actions"}


def test_acordar_supabase_sem_chave_e_skip_e_nao_falha() -> None:
    smoke = _carregar_smoke()

    assert smoke.acordar_supabase("", "") is True


def test_acordar_supabase_falha_quando_o_postgres_recusa() -> None:
    smoke = _carregar_smoke()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="invalid key", request=request)

    assert (
        smoke.acordar_supabase("https://abc.supabase.co", "errada", cliente=_cliente(handler))
        is False
    )


# ---------------------------------------------------------------- migração
def test_migracao_dry_run_nao_precisa_de_cloud(tmp_path: Path) -> None:
    from backend.persistence import migracao

    vault = tmp_path / "cofre"
    vault.mkdir()
    (vault / "ledger.json").write_text(json.dumps({"schema_version": 1, "phase": 2}))

    documentos, avisos = migracao.documentos_locais(vault, seed=False)
    sql = migracao.sql_upsert_documentos(documentos)

    assert documentos["ledger.json"]["phase"] == 2
    assert "cofre_documentos" in sql
    assert any("ausente" in a for a in avisos)
