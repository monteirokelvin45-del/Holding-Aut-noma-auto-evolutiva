"""Testes do cérebro resiliente (Fase 1 do BLUEPRINT_V2).

Sem rede: todo o HTTP passa por ``httpx.MockTransport`` e todo o tempo por
um relógio falso. É assim que se provam os 10 min de degradação e os 5 min
de sonda activa sem dormir 15 minutos num CI.

O que estes testes travam (cada um corresponde a uma forma de falhar a
missão, não a uma linha de código):

  1. failover por ordem — se a ordem cair, o ciclo gasta quota paga (ou
     tenta um provedor sem chave) antes do keyless;
  2. circuit-breaker — se cair, cada ciclo volta a bater num provedor
     morto e o ciclo passa a demorar o timeout inteiro;
  3. sonda activa — se cair, um provedor recuperado fica de castigo para
     sempre e o cérebro "morre" com modelos disponíveis;
  4. nunca bloqueia — se cair, uma indisponibilidade total derruba o ciclo
     em vez de usar o motor local;
  5. roteamento fast vs reasoning — se cair, o Juiz Eval passa a correr
     num modelo keyless fraco (ou o contrário: gasta free tier em spam);
  6. status — se cair, o APK mostra um painel «Motor de IA» que mente.
"""

from __future__ import annotations

import dataclasses
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import pytest

from backend.brain.router import (
    REASONING_TASKS,
    BrainProvider,
    BrainRequest,
    BrainRouter,
    ProviderError,
)


class Relogio:
    """Relógio controlável: o teste decide quando passam 5 ou 10 minutos."""

    def __init__(self, inicio: float = 1_700_000_000.0) -> None:
        self.agora = inicio

    def __call__(self) -> float:
        return self.agora

    def avancar(self, segundos: float) -> None:
        self.agora += segundos


class ServidorFalso:
    """Respostas programadas por provedor, com contagem de chamadas."""

    def __init__(self) -> None:
        self.respostas: Dict[str, List[Any]] = {}
        self.chamadas: List[Dict[str, Any]] = []

    def programar(self, host: str, *respostas: Any) -> None:
        """Uma resposta por chamada; a última repete-se."""
        self.respostas.setdefault(host, []).extend(respostas)

    def handler(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        corpo = json.loads(request.content.decode("utf-8")) if request.content else {}
        self.chamadas.append(
            {
                "host": host,
                "url": str(request.url),
                "model": corpo.get("model"),
                "headers": dict(request.headers),
                "max_tokens": corpo.get("max_tokens"),
            }
        )
        fila = self.respostas.get(host)
        if not fila:
            return httpx.Response(500, json={"error": "sem resposta programada"})
        resposta = fila.pop(0) if len(fila) > 1 else fila[0]
        if isinstance(resposta, Exception):
            raise resposta
        if isinstance(resposta, httpx.Response):
            resposta.request = request
            return resposta
        return httpx.Response(200, json=resposta, request=request)

    def cliente(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def ok(texto: str = "OK", model: str = "m") -> Dict[str, Any]:
    return {
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": texto}}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3},
    }


def erro(status: int, corpo: str = "erro") -> httpx.Response:
    return httpx.Response(status, text=corpo)


def provedores_de_teste(**overrides: Any) -> List[BrainProvider]:
    """Três provedores sintéticos com domínios distintos e reconhecíveis."""
    base = [
        BrainProvider(
            name="keyless_a",
            base_url="https://keyless-a.test/v1",
            model="ka",
            tier="keyless",
            timeout_s=1.0,
        ),
        BrainProvider(
            name="keyless_b",
            base_url="https://keyless-b.test/v1",
            model="kb",
            tier="keyless",
            timeout_s=1.0,
        ),
        BrainProvider(
            name="pago",
            base_url="https://pago.test/v1",
            model="pa",
            tier="free",
            api_key="chave-de-teste",
            requires_key=True,
            timeout_s=1.0,
        ),
    ]
    for prov in base:
        if prov.name in overrides:
            for campo, valor in overrides[prov.name].items():
                object.__setattr__(prov, campo, valor)
    return base


def criar_router(
    servidor: ServidorFalso,
    *,
    log_path: Optional[Path] = None,
    relogio: Optional[Relogio] = None,
    **kwargs: Any,
) -> BrainRouter:
    return BrainRouter(
        provedores_de_teste(**kwargs.pop("overrides", {})),
        client=servidor.cliente(),
        clock=relogio or Relogio(),
        log_path=log_path,
        **kwargs,
    )


# --------------------------------------------------------------- failover
def test_failover_usa_o_primeiro_que_responde(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", erro(429))
    servidor.programar("keyless-b.test", ok("resposta do b"))
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")

    resposta = router.complete(BrainRequest(prompt="pergunta", task="fast"))

    assert resposta.provider == "keyless_b"
    assert resposta.text == "resposta do b"
    assert resposta.is_llm is True
    assert resposta.total_tokens == 10
    assert resposta.fallback_chain == [
        "keyless_a:try",
        "keyless_a:error",
        "keyless_b:try",
    ]
    assert [c["host"] for c in servidor.chamadas] == [
        "keyless-a.test",
        "keyless-b.test",
    ]


def test_ordem_keyless_antes_de_free_e_local_no_fim() -> None:
    router = BrainRouter(provedores_de_teste(), client=httpx.Client(), clock=Relogio())
    ordem = [p.name for p in router.ordered_providers("fast")]
    assert ordem == ["keyless_a", "keyless_b", "pago"]


def test_reasoning_tenta_free_primeiro() -> None:
    router = BrainRouter(provedores_de_teste(), client=httpx.Client(), clock=Relogio())
    for tarefa in sorted(REASONING_TASKS):
        ordem = [p.name for p in router.ordered_providers(tarefa)]
        assert ordem == ["pago", "keyless_a", "keyless_b"], tarefa


def test_reasoning_cai_no_keyless_se_free_falhar(tmp_path: Path) -> None:
    """A preferência é ordem, nunca exclusão: o ciclo não pode bloquear."""
    servidor = ServidorFalso()
    servidor.programar("pago.test", erro(503))
    servidor.programar("keyless-a.test", ok("do keyless"))
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")

    resposta = router.complete(BrainRequest(prompt="laudo", task="legal"))

    assert resposta.provider == "keyless_a"
    assert [c["host"] for c in servidor.chamadas] == ["pago.test", "keyless-a.test"]


def test_provedor_sem_chave_e_saltado_sem_gastar_chamada(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", ok())
    provedores = [
        dataclasses.replace(p, api_key="") if p.name == "pago" else p for p in provedores_de_teste()
    ]
    router = BrainRouter(
        provedores,
        client=servidor.cliente(),
        clock=Relogio(),
        log_path=tmp_path / "calls.jsonl",
    )

    router.complete(BrainRequest(prompt="x", task="reasoning"))

    hosts = [c["host"] for c in servidor.chamadas]
    assert "pago.test" not in hosts  # requires_key sem chave => nem tenta
    assert hosts == ["keyless-a.test"]


# -------------------------------------------------------- circuit breaker
def test_falha_degrada_por_dez_minutos(tmp_path: Path) -> None:
    relogio = Relogio()
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", erro(500))
    servidor.programar("keyless-b.test", ok())
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl", relogio=relogio)

    router.complete(BrainRequest(prompt="1", task="fast"))
    assert [c["host"] for c in servidor.chamadas] == [
        "keyless-a.test",
        "keyless-b.test",
    ]

    # 4 minutos depois: a continua degradado e a sonda ainda não é devida,
    # portanto não se gasta uma única chamada nele (nem um timeout).
    relogio.avancar(240)
    router.complete(BrainRequest(prompt="2", task="fast"))
    assert [c["host"] for c in servidor.chamadas] == [
        "keyless-a.test",
        "keyless-b.test",
        "keyless-b.test",
    ]
    a = next(p for p in router.status()["providers"] if p["name"] == "keyless_a")
    assert a["state"] == "degraded"
    assert a["degraded_remaining_s"] > 0

    # Aos 10 min a penalização expira: volta a ser tentado, sem cerimónia.
    relogio.avancar(361)
    router.complete(BrainRequest(prompt="3", task="fast"))
    a = next(p for p in router.status()["providers"] if p["name"] == "keyless_a")
    assert a["state"] in ("healthy", "degraded")  # falhou outra vez -> degradado
    assert a["consecutive_failures"] >= 1


def test_sonda_activa_reactiva_antes_da_penalizacao_expirar(tmp_path: Path) -> None:
    relogio = Relogio()
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", erro(500))
    servidor.programar("keyless-b.test", ok("b"))
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl", relogio=relogio)

    router.complete(BrainRequest(prompt="1", task="fast"))
    # O provedor já recuperou; só a sonda o pode descobrir (ainda degradado).
    servidor.respostas["keyless-a.test"] = [ok("a recuperado")]
    relogio.avancar(301)

    resposta = router.complete(BrainRequest(prompt="2", task="fast"))

    assert resposta.provider == "keyless_a"
    assert resposta.text == "a recuperado"
    hosts = [c["host"] for c in servidor.chamadas]
    # falha(a), b, sonda(a), chamada real(a)
    assert hosts == ["keyless-a.test", "keyless-b.test", "keyless-a.test", "keyless-a.test"]
    estado = router.status()
    a = next(p for p in estado["providers"] if p["name"] == "keyless_a")
    assert a["state"] == "healthy"
    assert a["consecutive_failures"] == 0
    assert a["last_probe_at"] is not None


def test_sonda_falhada_mantem_degradado_sem_tentar_de_novo(tmp_path: Path) -> None:
    relogio = Relogio()
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", erro(500))
    servidor.programar("keyless-b.test", ok())
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl", relogio=relogio)
    router.complete(BrainRequest(prompt="1", task="fast"))

    relogio.avancar(301)
    router.complete(BrainRequest(prompt="2", task="fast"))
    # sonda falhou -> degradado outra vez, e a próxima sonda só daqui a 5 min
    hosts_ate_agora = len(servidor.chamadas)
    relogio.avancar(60)
    router.complete(BrainRequest(prompt="3", task="fast"))
    assert len(servidor.chamadas) == hosts_ate_agora + 1  # só b
    assert servidor.chamadas[-1]["host"] == "keyless-b.test"


def test_sonda_por_intervalo_sem_esperar_degradacao(tmp_path: Path) -> None:
    """A sonda é no máximo a cada 5 min: nunca martela o provedor."""
    relogio = Relogio()
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", erro(500))
    servidor.programar("keyless-b.test", ok())
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl", relogio=relogio)
    router.complete(BrainRequest(prompt="1", task="fast"))

    relogio.avancar(120)  # 2 min: degradado e sonda ainda não é devida
    router.complete(BrainRequest(prompt="2", task="fast"))

    hosts = [c["host"] for c in servidor.chamadas]
    assert hosts.count("keyless-a.test") == 1


def test_estado_down_para_provedor_nao_configurado(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    provedores = [
        dataclasses.replace(p, api_key="") if p.name == "pago" else p for p in provedores_de_teste()
    ]
    router = BrainRouter(
        provedores,
        client=servidor.cliente(),
        clock=Relogio(),
        log_path=tmp_path / "calls.jsonl",
    )

    pago = next(p for p in router.status()["providers"] if p["name"] == "pago")

    assert pago["configured"] is False
    assert pago["state"] == "down"
    assert pago["reason"] == "nao_configurado"
    # Estado "down" é o que o APK mostra; a chave em falta nunca é exposta.
    assert "api_key" not in json.dumps(router.status())


# ------------------------------------------------- nunca bloqueia o ciclo
def test_todos_falham_cai_no_local_sem_levantar(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", erro(500))
    servidor.programar("keyless-b.test", httpx.ConnectError("sem rede"))
    servidor.programar("pago.test", erro(429))
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")

    resposta = router.complete(BrainRequest(prompt="Preciso de um plano", task="fast"))

    assert resposta.is_llm is False
    assert resposta.provider == "local"
    assert resposta.model == "heuristic-v1"
    assert "MOTOR LOCAL" in resposta.text
    assert "local:used" in resposta.fallback_chain
    assert "keyless_a" in (resposta.error or "")


def test_timeout_degrada_e_nao_propaga(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", httpx.ReadTimeout("lento"))
    servidor.programar("keyless-b.test", ok("b"))
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")

    resposta = router.complete(BrainRequest(prompt="x", task="fast"))

    assert resposta.provider == "keyless_b"
    a = next(p for p in router.status()["providers"] if p["name"] == "keyless_a")
    assert a["state"] == "degraded"
    assert "timeout" in (a["last_error"] or "")


def test_resposta_vazia_conta_como_falha(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", ok("   "))
    servidor.programar("keyless-b.test", ok("b"))
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")

    resposta = router.complete(BrainRequest(prompt="x", task="fast"))

    assert resposta.provider == "keyless_b"


def test_json_invalido_conta_como_falha(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", httpx.Response(200, text="<html>erro</html>"))
    servidor.programar("keyless-b.test", ok("b"))
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")

    resposta = router.complete(BrainRequest(prompt="x", task="fast"))

    assert resposta.provider == "keyless_b"


# --------------------------------------------------------------- registo
def test_registo_jsonl_tem_provider_latency_tokens_outcome(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", erro(500))
    servidor.programar("keyless-b.test", ok("b"))
    log_path = tmp_path / "calls.jsonl"
    router = criar_router(servidor, log_path=log_path)

    router.complete(BrainRequest(prompt="x", task="fast"))

    linhas = [json.loads(linha) for linha in log_path.read_text().splitlines() if linha.strip()]
    falha = next(item for item in linhas if item["outcome"] == "failure")
    sucesso = next(item for item in linhas if item["outcome"] == "success")
    for linha in (falha, sucesso):
        assert {"provider", "latency_ms", "tokens", "outcome"} <= set(linha)
        assert linha["task"] == "fast"
    assert sucesso["provider"] == "keyless_b"
    assert sucesso["tokens"] == 10


def test_registo_sobrevive_a_reinicio(tmp_path: Path) -> None:
    """O status das 24 h não pode zerar a cada deploy/ciclo novo."""
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", ok())
    log_path = tmp_path / "calls.jsonl"
    relogio = Relogio()

    primeiro = criar_router(servidor, log_path=log_path, relogio=relogio)
    primeiro.complete(BrainRequest(prompt="x", task="fast"))

    segundo = criar_router(servidor, log_path=log_path, relogio=relogio)
    a = next(p for p in segundo.status()["providers"] if p["name"] == "keyless_a")
    assert a["calls_24h"] == 1
    assert a["success_rate_24h"] == 1.0


def test_registo_ignora_chamadas_com_mais_de_24h(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", ok())
    log_path = tmp_path / "calls.jsonl"
    relogio = Relogio()

    primeiro = criar_router(servidor, log_path=log_path, relogio=relogio)
    primeiro.complete(BrainRequest(prompt="x", task="fast"))

    relogio.avancar(86_401)
    segundo = criar_router(servidor, log_path=log_path, relogio=relogio)
    a = next(p for p in segundo.status()["providers"] if p["name"] == "keyless_a")
    assert a["calls_24h"] == 0
    assert a["success_rate_24h"] is None


def test_registo_nao_parte_a_chamada_se_o_disco_falhar(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", ok("b"))
    # Caminho impossível: um ficheiro usado como directoria.
    bloqueio = tmp_path / "bloqueio"
    bloqueio.write_text("sou um ficheiro", encoding="utf-8")
    router = criar_router(servidor, log_path=bloqueio / "calls.jsonl")

    resposta = router.complete(BrainRequest(prompt="x", task="fast"))

    assert resposta.provider == "keyless_a"
    assert resposta.is_llm is True


def test_headers_so_levam_chave_quando_existe(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", ok())
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")

    router.complete(BrainRequest(prompt="x", task="fast"))

    headers = servidor.chamadas[0]["headers"]
    assert "authorization" not in {k.lower() for k in headers}


# ----------------------------------------------------------------- status
def test_status_estrutura_esperada_pelo_painel(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", ok())
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")
    router.complete(BrainRequest(prompt="x", task="fast"))

    estado = router.status()

    assert set(estado) == {"generated_at", "providers", "summary", "routing", "config"}
    assert estado["config"] == {
        "degrade_s": 600,
        "probe_interval_s": 300,
        "stats_window_h": 24,
    }
    assert estado["routing"]["fast"] == ["keyless_a", "keyless_b", "pago"]
    assert estado["routing"]["reasoning"] == ["pago", "keyless_a", "keyless_b"]
    assert estado["summary"]["tem_modelo"] is True
    a = next(p for p in estado["providers"] if p["name"] == "keyless_a")
    for campo in (
        "state",
        "tier",
        "configured",
        "latency_ms_last",
        "latency_ms_avg_24h",
        "success_rate_24h",
        "calls_24h",
        "degraded_until",
        "degraded_remaining_s",
        "last_error",
    ):
        assert campo in a, campo
    assert a["state"] == "healthy"
    assert a["success_rate_24h"] == 1.0
    assert a["latency_ms_last"] is not None


def test_status_nunca_expoe_chaves(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")

    bruto = json.dumps(router.status())

    assert "chave-de-teste" not in bruto
    assert "api_key" not in bruto


def test_status_sem_modelos_marca_tem_modelo_false(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    # Todos degradados: o painel tem de o dizer, não maquilhar.
    for host in ("keyless-a.test", "keyless-b.test", "pago.test"):
        servidor.programar(host, erro(500))
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")
    router.complete(BrainRequest(prompt="x", task="fast"))

    estado = router.status()

    assert estado["summary"]["tem_modelo"] is False
    assert estado["summary"]["degraded"] == 3
    assert estado["summary"]["modelos_disponiveis"] == []


def test_probe_all_nao_levanta_com_todos_em_baixo(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    for host in ("keyless-a.test", "keyless-b.test", "pago.test"):
        servidor.programar(host, erro(500))
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")

    resultados = router.probe_all()

    assert len(resultados) == 3
    assert {r["state"] for r in resultados} == {"degraded"}


def test_probe_all_ignora_nao_configurados(tmp_path: Path) -> None:
    servidor = ServidorFalso()
    servidor.programar("keyless-a.test", ok())
    servidor.programar("keyless-b.test", ok())
    router = criar_router(servidor, log_path=tmp_path / "calls.jsonl")
    router.providers[2] = BrainProvider(
        name="pago",
        base_url="https://pago.test/v1",
        model="pa",
        tier="free",
        requires_key=True,
    )

    nomes = [r["provider"] for r in router.probe_all()]

    assert nomes == ["keyless_a", "keyless_b"]


# ------------------------------------------------------ endpoint FastAPI
def test_endpoint_api_brain_status() -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from backend.main import app

    cliente = TestClient(app)
    resposta = cliente.get("/api/brain/status")

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert "providers" in corpo and "summary" in corpo
    assert isinstance(corpo["providers"], list) and corpo["providers"]
    # Provedores reais da missão estão declarados, na ordem da missão.
    nomes = [p["name"] for p in corpo["providers"]]
    for esperado in ("ovhcloud", "kilo", "ai_horde", "groq", "gemini", "ollama"):
        assert esperado in nomes, esperado
    assert nomes.index("ovhcloud") < nomes.index("groq") < nomes.index("ollama")
    # Nunca devolve valores de chave, mesmo com envs definidos no CI.
    assert "api_key" not in resposta.text
    assert "kilo_recebido" not in resposta.text


def test_endpoint_nao_exige_token_mas_respeita_quem_o_manda() -> None:
    """O APK tem de ler o painel; mandar o token não pode dar 401."""
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from backend.main import app

    cliente = TestClient(app)
    publico = cliente.get("/api/brain/status")
    com_token = cliente.get("/api/brain/status", headers={"X-Automaton-Token": "test-token"})

    assert publico.status_code == 200
    assert com_token.status_code == 200


# -------------------------------------------------------------- provedores
def test_default_providers_seguem_ordem_da_missao(monkeypatch: Any) -> None:
    from backend.brain import router as mod

    nomes = [p.name for p in mod.build_default_providers()]
    assert nomes[:3] == ["ovhcloud", "kilo", "ai_horde"]
    assert nomes.index("groq") < nomes.index("gemini") < nomes.index("ollama")
    assert nomes[-1] == "ollama"


def test_kilo_exige_chave_e_ovh_e_horde_nao() -> None:
    """Honestidade registada: Kilo não é keyless; OVH/Horde são."""
    from backend.brain import router as mod

    provedores = {p.name: p for p in mod.build_default_providers()}
    assert provedores["kilo"].requires_key is True
    assert provedores["ovhcloud"].requires_key is False
    assert provedores["ovhcloud"].configured is True
    assert provedores["ai_horde"].requires_key is False
    assert provedores["ai_horde"].configured is True
    assert provedores["ai_horde"].api_key in ("0000000000", mod.settings.brain_horde_api_key)
    # Sem chave, o Kilo fica "down" — tal como o gateway real responde 402.
    sem_chave = dataclasses.replace(provedores["kilo"], api_key="")
    assert sem_chave.configured is False
    estado = BrainRouter(
        [sem_chave],
        client=httpx.Client(),
        clock=Relogio(),
    ).status()["providers"][0]
    assert estado["state"] == "down"


def test_provider_url_respeita_chat_path() -> None:
    prov = BrainProvider(
        name="p",
        base_url="https://x.test/v1/",
        model="m",
        tier="keyless",
        chat_path="/openai",
    )
    assert prov.url == "https://x.test/v1/openai"


def test_provider_error_guarda_status() -> None:
    exc = ProviderError("HTTP 429", status=429)
    assert exc.status == 429
    assert "429" in str(exc)


def test_relogio_falso_nao_usa_time_real() -> None:
    """Sanidade do próprio teste: sem isto, os 10 min passariam a dormir."""
    relogio = Relogio()
    antes = time.time()
    assert abs(relogio() - antes) > 3600
