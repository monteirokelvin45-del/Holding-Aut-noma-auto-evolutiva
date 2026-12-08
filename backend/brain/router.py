"""Cérebro resiliente: failover OpenAI-compatível com circuit-breaker.

Ordem de failover (Fase 1 do BLUEPRINT_V2):

    keyless (OVHcloud, Kilo Gateway, AI Horde, llm7, pollinations)
    -> free tiers com chave via env (Groq, Gemini, GitHub Models)
    -> Ollama local
    -> motor heurístico local (is_llm=False, nunca finge ser LLM)

Regras que este módulo cumpre — e como se provam:

* **Nunca bloqueia o ciclo.** ``complete()`` nunca levanta por falha de
  provedor: se todos falharem ou estiverem degradados, devolve a resposta
  do motor local marcada ``is_llm=False``. Testado em
  ``test_todos_falham_cai_no_local_sem_levantar``.
* **Health-check passivo.** Timeout, RateLimit (429), 5xx, erro de rede —
  e, por decisão documentada, qualquer outra falha do provedor — degrada-o
  por ``BRAIN_DEGRADE_SECONDS`` (10 min por omissão). Provedor degradado
  é saltado sem gastar uma chamada. Testado com ``httpx.MockTransport``.
* **Sonda activa a cada 5 min.** Um provedor degradado cuja última sonda
  tem >= ``BRAIN_PROBE_INTERVAL_SECONDS`` é sondado com um pedido mínimo
  (8 tokens) antes de ser saltado; se responder, volta a ``healthy``.
  ``probe_all()`` existe para o cron da Fase 4 chamar periodicamente.
  Nenhuma thread é arrancada no import: sonda só corre quando alguém
  chama ``complete()``/``probe_all()`` — importar nunca toca na rede.
* **Roteamento por tarefa.** ``fast`` (e tarefas gerais) tentam keyless
  primeiro; ``reasoning`` (Juiz Eval, Jurídico, estratégia, código,
  análise, contabilidade) tentam free tiers primeiro. Se o tier preferido
  falhar tudo, o outro tier é tentado antes do local — a preferência é
  ordem, não exclusão, para nunca bloquear o ciclo.
* **Registo por chamada.** Cada tentativa grava
  ``{provider, latency_ms, tokens, outcome}`` em memória (para o
  ``/api/brain/status``) e em JSONL no cofre
  (``vault_data/runtime/brain_calls.jsonl``). Falhar a gravar nunca
  parte a chamada.
* **Sem segredos.** Chaves só via env (``settings``). O status nunca
  devolve valores de chave — só ``configured: true/false``.

Honestidade sobre os provedores (medido na pesquisa de 2026-12-08):

* OVHcloud é anónimo de verdade: 2 RPM/IP/modelo sem chave.
* AI Horde é anónimo (chave pública ``0000000000``), mas lento e
  voluntário: pode expirar sem workers. É o caso de uso do breaker.
* Kilo Gateway **não** é keyless: exige ``KILO_API_KEY`` e créditos
  (sem saldo: 402). Fica na ordem keyless por pedido da missão, mas com
  ``requires_key=True`` — sem chave fica ``down``, nunca ``healthy``.
* llm7/pollinations são os keyless já provados no router legado
  (pollinations 3/3 em 2026-12-02); ficam como rede de segurança.

Este módulo não extrai código de nenhum repositório externo: é código
original desta holding. Ver ``NOTICE.md``.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

import httpx

from ..config.settings import settings
from ..core.logger import get_logger

log = get_logger("brain.router")

#: Tarefas que exigem raciocínio: tentam free tiers primeiro.
REASONING_TASKS = frozenset(
    {"reasoning", "judge", "legal", "eval", "strategy", "code", "analysis", "accounting", "finance"}
)

#: Janela de estatísticas do /api/brain/status: últimas 24 h.
STATS_WINDOW_SECONDS = 86_400

#: Pedido mínimo da sonda activa (barato e rápido).
PROBE_PROMPT = "Responde apenas com a palavra: OK"
PROBE_MAX_TOKENS = 8


def _estimate_tokens(text: str) -> int:
    """Estimativa conservadora: ~4 caracteres por token, mínimo 1."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def _iso_from_epoch(epoch: float) -> str:
    """Epoch -> ISO-8601 UTC (para o status e o registo)."""
    return datetime.fromtimestamp(epoch, tz=UTC).isoformat()


@dataclass(frozen=True)
class BrainProvider:
    """Um provedor OpenAI-compatível (ou o Ollama local)."""

    name: str
    base_url: str
    model: str
    tier: str  # "keyless" | "free" | "local"
    api_key: str = ""
    requires_key: bool = False
    enabled: bool = True
    chat_path: str = "/chat/completions"
    timeout_s: float = 30.0

    @property
    def configured(self) -> bool:
        """True se este provedor pode ser tentado agora (sem rede)."""
        if not self.enabled or not self.base_url or not self.model:
            return False
        # requires_key=True e sem chave => não configurado (ex.: Kilo).
        return not (self.requires_key and not self.api_key)

    @property
    def url(self) -> str:
        """URL completo de chat completions."""
        return self.base_url.rstrip("/") + self.chat_path


@dataclass
class BrainRequest:
    """Pedido ao cérebro. ``task`` decide o roteamento."""

    prompt: str
    system: str = ""
    task: str = "fast"
    max_tokens: int = 512
    temperature: float = 0.4
    agent_id: str = "system"


@dataclass
class BrainResponse:
    """Resposta do cérebro. ``is_llm=False`` = motor local, não modelo."""

    text: str
    provider: str
    model: str
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    is_llm: bool = True
    outcome: str = "success"
    fallback_chain: List[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "latency_ms": self.latency_ms,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "is_llm": self.is_llm,
            "outcome": self.outcome,
            "fallback_chain": list(self.fallback_chain),
            "error": self.error,
        }


@dataclass
class CallRecord:
    """Uma tentativa registada: {provider, latency_ms, tokens, outcome}."""

    ts_epoch: float
    provider: str
    task: str
    latency_ms: int
    tokens: int
    outcome: str  # success | failure | skipped_degraded | skipped_unconfigured
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ts": _iso_from_epoch(self.ts_epoch),
            "provider": self.provider,
            "task": self.task,
            "latency_ms": self.latency_ms,
            "tokens": self.tokens,
            "outcome": self.outcome,
            "detail": self.detail,
        }


@dataclass
class ProviderHealth:
    """Estado vivo de um provedor (circuit-breaker)."""

    name: str
    tier: str
    degraded_until: float = 0.0
    last_probe: float = 0.0
    last_success: float = 0.0
    last_failure: float = 0.0
    last_error: str = ""
    consecutive_failures: int = 0


class ProviderError(Exception):
    """Falha de um provedor, com o status HTTP quando existe."""

    def __init__(self, message: str, *, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def build_default_providers() -> List[BrainProvider]:
    """Provedores por omissão, lidos de ``settings`` (env). Ordem = missão.

    Keyless primeiro (OVH, Kilo, Horde + llm7/pollinations legados),
    depois free com chave (Groq, Gemini, GitHub Models), depois Ollama.
    """
    groq_model = settings.groq_model_fast
    return [
        BrainProvider(
            name="ovhcloud",
            base_url="https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
            model=settings.brain_ovh_model,
            tier="keyless",
            api_key=settings.brain_ovh_api_key,
            requires_key=False,
            timeout_s=30.0,
        ),
        BrainProvider(
            name="kilo",
            base_url="https://ai-gateway.kilo.ai/api/v1",
            model=settings.brain_kilo_model,
            tier="keyless",
            api_key=settings.kilo_api_key,
            # Honestidade: Kilo exige chave + créditos. Sem chave = down.
            requires_key=True,
            timeout_s=30.0,
        ),
        BrainProvider(
            name="ai_horde",
            base_url="https://oai.aihorde.net/v1",
            model=settings.brain_horde_model,
            tier="keyless",
            # Chave pública anónima quando não há chave registada.
            api_key=settings.brain_horde_api_key or "0000000000",
            requires_key=False,
            timeout_s=60.0,
        ),
        BrainProvider(
            name="llm7",
            base_url="https://api.llm7.io/v1",
            model="gpt-4o-mini",
            tier="keyless",
            requires_key=False,
            timeout_s=30.0,
        ),
        BrainProvider(
            name="pollinations",
            base_url="https://text.pollinations.ai",
            model="openai",
            tier="keyless",
            requires_key=False,
            # O endpoint legado é POST /openai (sem /chat/completions).
            chat_path="/openai",
            timeout_s=60.0,
        ),
        BrainProvider(
            name="groq",
            base_url="https://api.groq.com/openai/v1",
            model=groq_model,
            tier="free",
            api_key=settings.groq_api_key,
            requires_key=True,
            timeout_s=30.0,
        ),
        BrainProvider(
            name="gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            model=settings.gemini_model,
            tier="free",
            api_key=settings.gemini_api_key,
            requires_key=True,
            timeout_s=30.0,
        ),
        BrainProvider(
            name="github_models",
            base_url="https://models.github.ai/inference",
            model=settings.github_models_model,
            tier="free",
            api_key=settings.github_models_token,
            requires_key=True,
            timeout_s=30.0,
        ),
        BrainProvider(
            name="ollama",
            base_url=settings.ollama_base_url.rstrip("/"),
            model=settings.ollama_model,
            tier="local",
            requires_key=False,
            enabled=bool(settings.ollama_enabled),
            chat_path="/v1/chat/completions",
            timeout_s=120.0,
        ),
    ]


class BrainRouter:
    """Failover com circuit-breaker, roteamento e registo auditável.

    Args:
        providers: lista explícita (testes). ``None`` = omissão de settings.
        client: ``httpx.Client`` injectado (testes usam ``MockTransport``).
            ``None`` = cliente real criado sob demanda.
        clock: callable -> epoch (float). Testes injectam relógio falso
            para provar os 10 min/5 min sem dormir.
        log_path: JSONL de chamadas. ``None`` = cofre por omissão.
        degrade_s: segundos de penalização após falha (10 min).
        probe_interval_s: segundos entre sondas activas (5 min).
    """

    def __init__(
        self,
        providers: Optional[List[BrainProvider]] = None,
        *,
        client: Optional[httpx.Client] = None,
        clock: Optional[Callable[[], float]] = None,
        log_path: Optional[Path] = None,
        degrade_s: int = 600,
        probe_interval_s: int = 300,
    ) -> None:
        self.providers: List[BrainProvider] = (
            list(providers) if providers is not None else build_default_providers()
        )
        self._client = client
        self._clock = clock or time.time
        self._log_path = log_path or (Path(settings.vault_path) / "runtime" / "brain_calls.jsonl")
        self.degrade_s = int(degrade_s)
        self.probe_interval_s = int(probe_interval_s)
        self._lock = threading.RLock()
        self._health: Dict[str, ProviderHealth] = {
            p.name: ProviderHealth(name=p.name, tier=p.tier) for p in self.providers
        }
        self._records: Deque[CallRecord] = deque(maxlen=5000)
        self._load_records()

    # ------------------------------------------------------------- utilidades
    def _now(self) -> float:
        return float(self._clock())

    def _get_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=30.0)
        return self._client

    def _provider(self, name: str) -> Optional[BrainProvider]:
        return next((p for p in self.providers if p.name == name), None)

    def ordered_providers(self, task: str) -> List[BrainProvider]:
        """Ordem de tentativa para a tarefa (fast vs reasoning)."""
        keyless = [p for p in self.providers if p.tier == "keyless"]
        free = [p for p in self.providers if p.tier == "free"]
        local = [p for p in self.providers if p.tier == "local"]
        if task in REASONING_TASKS:
            return free + keyless + local
        return keyless + free + local

    def _is_degraded(self, name: str, now: float) -> bool:
        with self._lock:
            return self._health[name].degraded_until > now

    def _probe_due(self, name: str, now: float) -> bool:
        with self._lock:
            last = self._health[name].last_probe
        return (now - last) >= self.probe_interval_s

    # ------------------------------------------------------------- registo
    def _load_records(self) -> None:
        """Recupera as chamadas das últimas 24 h do JSONL (se existir)."""
        try:
            if not self._log_path.is_file():
                return
            now = self._now()
            lines = self._log_path.read_text(encoding="utf-8").splitlines()
            for bruta in lines[-5000:]:
                linha = bruta.strip()
                if not linha:
                    continue
                try:
                    data = json.loads(linha)
                    epoch = float(data.get("ts_epoch", 0.0))
                except (ValueError, TypeError):
                    continue
                if now - epoch > STATS_WINDOW_SECONDS:
                    continue
                self._records.append(
                    CallRecord(
                        ts_epoch=epoch,
                        provider=str(data.get("provider", "")),
                        task=str(data.get("task", "")),
                        latency_ms=int(data.get("latency_ms", 0)),
                        tokens=int(data.get("tokens", 0)),
                        outcome=str(data.get("outcome", "")),
                        detail=str(data.get("detail", "")),
                    )
                )
        except OSError as exc:
            log.debug("brain: sem histórico de chamadas (%s)", exc)

    def _record(self, record: CallRecord) -> None:
        with self._lock:
            self._records.append(record)
        try:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            payload = record.to_dict()
            payload["ts_epoch"] = record.ts_epoch
            with self._log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except OSError as exc:
            # Registo é auditoria, não requisito: nunca parte a chamada.
            log.debug("brain: não consegui registar a chamada (%s)", exc)

    # ------------------------------------------------- circuit-breaker
    def _mark_failure(self, name: str, error: str) -> None:
        now = self._now()
        with self._lock:
            health = self._health[name]
            health.last_failure = now
            # A falha conta como sonda falhada: a próxima sonda só é devida
            # 5 min depois, senão cada chamada readquire o provedor morto.
            health.last_probe = now
            health.last_error = error[:300]
            health.consecutive_failures += 1
            health.degraded_until = now + self.degrade_s

    def _mark_success(self, name: str, *, probed: bool = False) -> None:
        now = self._now()
        with self._lock:
            health = self._health[name]
            health.last_success = now
            health.consecutive_failures = 0
            health.degraded_until = 0.0
            health.last_error = ""
            if probed:
                health.last_probe = now

    # ------------------------------------------------------------- chamada
    def _call_provider(self, provider: BrainProvider, request: BrainRequest) -> BrainResponse:
        """Uma chamada OpenAI-compatível. Levanta ProviderError se falhar."""
        model = provider.model
        if provider.name == "groq" and request.task in REASONING_TASKS:
            model = settings.groq_model_reasoning
        messages: List[Dict[str, str]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        messages.append({"role": "user", "content": request.prompt})
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": max(8, request.max_tokens),
            "stream": False,
        }
        headers = {"Content-Type": "application/json"}
        if provider.api_key:
            headers["Authorization"] = f"Bearer {provider.api_key}"
        started = time.monotonic()
        try:
            response = self._get_client().post(
                provider.url,
                json=payload,
                headers=headers,
                timeout=provider.timeout_s,
            )
        except httpx.TimeoutException as exc:
            raise ProviderError(f"timeout: {exc}") from exc
        except httpx.NetworkError as exc:
            raise ProviderError(f"rede: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"http: {exc}") from exc
        latency_ms = int((time.monotonic() - started) * 1000)
        if response.status_code != 200:
            body = (response.text or "")[:200].replace("\n", " ")
            raise ProviderError(
                f"HTTP {response.status_code}: {body}",
                status=response.status_code,
            )
        try:
            data = response.json()
            choice = (data.get("choices") or [{}])[0]
            text = ((choice.get("message") or {}).get("content") or "").strip()
        except (ValueError, AttributeError, IndexError, TypeError) as exc:
            raise ProviderError(f"resposta inesperada: {exc}") from exc
        if not text:
            raise ProviderError("resposta vazia")
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens", _estimate_tokens(request.prompt)))
        completion_tokens = int(usage.get("completion_tokens", _estimate_tokens(text)))
        return BrainResponse(
            text=text,
            provider=provider.name,
            model=model,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
        )

    def probe_provider(self, name: str) -> Dict[str, Any]:
        """Sonda activa de um provedor. Nunca levanta; devolve o estado."""
        provider = self._provider(name)
        now = self._now()
        if provider is None:
            return {"provider": name, "state": "down", "reason": "desconhecido"}
        if not provider.configured:
            return {"provider": name, "state": "down", "reason": "nao_configurado"}
        if self._is_degraded(name, now) and not self._probe_due(name, now):
            return {"provider": name, "state": "degraded", "reason": "sonda_nao_due"}
        with self._lock:
            self._health[name].last_probe = now
        try:
            self._call_provider(
                provider,
                BrainRequest(
                    prompt=PROBE_PROMPT,
                    task="fast",
                    max_tokens=PROBE_MAX_TOKENS,
                    temperature=0.0,
                    agent_id="brain-probe",
                ),
            )
        except ProviderError as exc:
            self._mark_failure(name, exc.message)
            return {"provider": name, "state": "degraded", "reason": exc.message[:200]}
        except Exception as exc:  # nunca derrubar quem sonda
            self._mark_failure(name, f"{type(exc).__name__}: {exc}")
            return {"provider": name, "state": "degraded", "reason": str(exc)[:200]}
        self._mark_success(name, probed=True)
        return {"provider": name, "state": "healthy", "reason": "sonda_ok"}

    def probe_all(self) -> List[Dict[str, Any]]:
        """Sonda todos os provedores configurados (para o cron da Fase 4)."""
        return [self.probe_provider(p.name) for p in self.providers if p.configured]

    def complete(self, request: BrainRequest) -> BrainResponse:
        """Executa o failover. Nunca levanta por falha de provedor."""
        now = self._now()
        chain: List[str] = []
        errors: List[str] = []
        for provider in self.ordered_providers(request.task):
            if not provider.configured:
                chain.append(f"{provider.name}:skip(nao_configurado)")
                self._record(
                    CallRecord(
                        ts_epoch=now,
                        provider=provider.name,
                        task=request.task,
                        latency_ms=0,
                        tokens=0,
                        outcome="skipped_unconfigured",
                    )
                )
                continue
            if self._is_degraded(provider.name, now):
                # Sonda activa: se já passaram 5 min, tenta reactivar antes
                # de saltar. Se a sonda falhar, continua degradado.
                if self._probe_due(provider.name, now):
                    chain.append(f"{provider.name}:sonda")
                    resultado = self.probe_provider(provider.name)
                    if resultado.get("state") != "healthy":
                        chain.append(f"{provider.name}:skip(degradado)")
                        self._record(
                            CallRecord(
                                ts_epoch=self._now(),
                                provider=provider.name,
                                task=request.task,
                                latency_ms=0,
                                tokens=0,
                                outcome="skipped_degraded",
                                detail=str(resultado.get("reason", ""))[:200],
                            )
                        )
                        continue
                    chain.append(f"{provider.name}:sonda_ok")
                else:
                    chain.append(f"{provider.name}:skip(degradado)")
                    self._record(
                        CallRecord(
                            ts_epoch=now,
                            provider=provider.name,
                            task=request.task,
                            latency_ms=0,
                            tokens=0,
                            outcome="skipped_degraded",
                        )
                    )
                    continue
            chain.append(f"{provider.name}:try")
            try:
                response = self._call_provider(provider, request)
            except ProviderError as exc:
                errors.append(f"{provider.name}: {exc.message}")
                chain.append(f"{provider.name}:error")
                self._mark_failure(provider.name, exc.message)
                self._record(
                    CallRecord(
                        ts_epoch=self._now(),
                        provider=provider.name,
                        task=request.task,
                        latency_ms=0,
                        tokens=0,
                        outcome="failure",
                        detail=exc.message[:200],
                    )
                )
                log.warning("brain: %s falhou (%s); failover", provider.name, exc.message)
                continue
            except Exception as exc:  # nunca deixar o ciclo cair
                errors.append(f"{provider.name}: {exc}")
                chain.append(f"{provider.name}:unexpected_error")
                self._mark_failure(provider.name, f"{type(exc).__name__}: {exc}")
                self._record(
                    CallRecord(
                        ts_epoch=self._now(),
                        provider=provider.name,
                        task=request.task,
                        latency_ms=0,
                        tokens=0,
                        outcome="failure",
                        detail=str(exc)[:200],
                    )
                )
                continue
            self._mark_success(provider.name)
            response.fallback_chain = chain
            self._record(
                CallRecord(
                    ts_epoch=self._now(),
                    provider=provider.name,
                    task=request.task,
                    latency_ms=response.latency_ms,
                    tokens=response.total_tokens,
                    outcome="success",
                )
            )
            return response
        # Todos falharam/degradados: motor local honesto, nunca excepção.
        chain.append("local:used")
        text = _local_fallback_text(request.prompt, request.task)
        prompt_tokens = _estimate_tokens(request.prompt)
        completion_tokens = _estimate_tokens(text)
        self._record(
            CallRecord(
                ts_epoch=self._now(),
                provider="local",
                task=request.task,
                latency_ms=0,
                tokens=prompt_tokens + completion_tokens,
                outcome="local_fallback",
                detail="; ".join(errors)[:300] if errors else "sem_provedores",
            )
        )
        return BrainResponse(
            text=text,
            provider="local",
            model="heuristic-v1",
            latency_ms=0,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            is_llm=False,
            outcome="local_fallback",
            fallback_chain=chain,
            error="; ".join(errors) if errors else None,
        )

    # ------------------------------------------------------------- status
    def _stats_24h(self, name: str, now: float) -> Dict[str, Any]:
        with self._lock:
            records = [
                r
                for r in self._records
                if r.provider == name and (now - r.ts_epoch) <= STATS_WINDOW_SECONDS
            ]
        attempts = [r for r in records if r.outcome in ("success", "failure")]
        successes = [r for r in attempts if r.outcome == "success"]
        latencies = [r.latency_ms for r in successes]
        return {
            "calls_24h": len(attempts),
            "successes_24h": len(successes),
            "failures_24h": len(attempts) - len(successes),
            "success_rate_24h": (round(len(successes) / len(attempts), 4) if attempts else None),
            "latency_ms_avg_24h": (
                round(sum(latencies) / len(latencies), 1) if latencies else None
            ),
            "latency_ms_last": successes[-1].latency_ms if successes else None,
        }

    def status(self) -> Dict[str, Any]:
        """Estado de cada provedor: healthy/degraded/down + 24 h."""
        now = self._now()
        providers: List[Dict[str, Any]] = []
        for provider in self.providers:
            with self._lock:
                health = self._health[provider.name]
                degraded_until = health.degraded_until
                last_probe = health.last_probe
                last_success = health.last_success
                last_failure = health.last_failure
                last_error = health.last_error
                consecutive = health.consecutive_failures
            if not provider.configured:
                state, reason = "down", "nao_configurado"
            elif degraded_until > now:
                state, reason = "degraded", "penalizacao_10min"
            elif not last_success and not last_failure:
                # Configurado mas nunca tentado: "healthy" seria uma promessa
                # que ninguém testou. O estado fica, a razão diz a verdade.
                state, reason = "healthy", "nunca_testado"
            else:
                state, reason = "healthy", "pronto"
            stats = self._stats_24h(provider.name, now)
            providers.append(
                {
                    "name": provider.name,
                    "tier": provider.tier,
                    "configured": provider.configured,
                    "state": state,
                    "reason": reason,
                    "model": provider.model,
                    "latency_ms_last": stats["latency_ms_last"],
                    "latency_ms_avg_24h": stats["latency_ms_avg_24h"],
                    "success_rate_24h": stats["success_rate_24h"],
                    "calls_24h": stats["calls_24h"],
                    "successes_24h": stats["successes_24h"],
                    "failures_24h": stats["failures_24h"],
                    "degraded_until": (
                        _iso_from_epoch(degraded_until) if degraded_until > now else None
                    ),
                    "degraded_remaining_s": (
                        int(degraded_until - now) if degraded_until > now else 0
                    ),
                    "last_probe_at": _iso_from_epoch(last_probe) if last_probe else None,
                    "last_success_at": (_iso_from_epoch(last_success) if last_success else None),
                    "last_failure_at": (_iso_from_epoch(last_failure) if last_failure else None),
                    "last_error": last_error or None,
                    "consecutive_failures": consecutive,
                    # True só quando houve um sucesso depois da última falha.
                    "verified": bool(last_success and last_success >= last_failure),
                }
            )
        healthy = [p for p in providers if p["state"] == "healthy"]
        return {
            "generated_at": _iso_from_epoch(now),
            "providers": providers,
            "summary": {
                "healthy": len(healthy),
                "degraded": sum(1 for p in providers if p["state"] == "degraded"),
                "down": sum(1 for p in providers if p["state"] == "down"),
                # "tem_modelo" = há pelo menos um provedor tentável agora,
                # não "provado a responder". A prova está em "verified".
                "tem_modelo": bool(healthy),
                "modelos_disponiveis": [p["name"] for p in healthy],
                "verificados": [p["name"] for p in providers if p["verified"]],
                "nota": (
                    "healthy = sem falha conhecida; verified = já respondeu "
                    "depois da última falha. Nunca testado ≠ testado."
                ),
            },
            "routing": {
                "fast": [p.name for p in self.ordered_providers("fast")],
                "reasoning": [p.name for p in self.ordered_providers("reasoning")],
            },
            "config": {
                "degrade_s": self.degrade_s,
                "probe_interval_s": self.probe_interval_s,
                "stats_window_h": 24,
            },
        }


def _local_fallback_text(prompt: str, task: str) -> str:
    """Motor heurístico determinístico (sem LLM). Nunca finge ser modelo."""
    words = re.findall(r"[a-zA-ZÀ-ÿ][a-zA-ZÀ-ÿ0-9\-]{2,}", (prompt or "").lower())
    freq: Dict[str, int] = {}
    for word in words:
        freq[word] = freq.get(word, 0) + 1
    keywords = [w for w, _ in sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:8]]
    clean = re.sub(r"\s+", " ", (prompt or "").strip())
    head = " ".join(clean.split(" ")[:60])[:480]
    return (
        f"[MOTOR LOCAL — SEM LLM] Tarefa: {task}.\n"
        f"Resumo: {head} [termos-chave: {', '.join(keywords) or 'n/d'}]\n"
        "Recomendação: registar como pendente de revisão humana; "
        "não produzir activos até haver validação de demanda."
    )


_SINGLETON: Dict[str, Optional[BrainRouter]] = {"router": None}
_singleton_lock = threading.Lock()


def get_brain_router() -> BrainRouter:
    """Singleton preguiçoso (importar nunca toca na rede nem no disco)."""
    router = _SINGLETON["router"]
    if router is None:
        with _singleton_lock:
            router = _SINGLETON["router"]
            if router is None:
                router = BrainRouter()
                _SINGLETON["router"] = router
    return router


def __getattr__(name: str) -> Any:
    """``brain_router`` construído só quando pedido (sem efeito no import)."""
    if name == "brain_router":
        return get_brain_router()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "REASONING_TASKS",
    "BrainProvider",
    "BrainRequest",
    "BrainResponse",
    "BrainRouter",
    "CallRecord",
    "ProviderError",
    "build_default_providers",
    "get_brain_router",
]
