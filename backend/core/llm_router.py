"""Roteador de LLMs com custo zero e respeito estrito dos limites gratuitos.

Cadeia de fallback (configurável por ``LLM_PROVIDER_ORDER``):
``groq`` → ``gemini`` → ``openrouter`` → ``ollama`` → ``local``.

Princípios:
  * **Nunca inventa resultados.** Se nenhum provider estiver configurado, o
    ``LocalHeuristicEngine`` produz uma resposta determinística e *marcada*
    como tal (``is_llm=False``) — os consumidores sabem que não houve LLM.
  * **Rate limiting antes da chamada**, com janela deslizante de 60s (RPM) e
    contadores diários persistidos (RPD/TPD). Um provider sem quota é saltado
    sem sequer fazer o pedido HTTP.
  * **Custo contabilizado**: os tiers gratuitos custam $0.00, mas tokens e
    latência são sempre registados para alimentar o CAC e o Langfuse.
  * **Conteúdo não confiável** (web) é embrulhado pelo ``PromptShield`` antes
    de entrar no prompt — anti prompt-injection.
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple

from . import llm_cassettes
from ..config.settings import settings
from . import grounding
from .clock import today_utc_str, utcnow_iso
from .errors import ConfigurationError, ExternalServiceError
from .logger import get_logger
from .security_guard import prompt_shield

log = get_logger("core.llm_router")

USAGE_FILE = "llm_usage.json"
HTTP_TIMEOUT_SECONDS = 90


# ==========================================================================
# Utilidades de tokens
# ==========================================================================
def estimate_tokens(text: str) -> int:
    """Estimativa conservadora: ~4 caracteres por token, mínimo 1."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    @classmethod
    def from_texts(cls, prompt: str, completion: str) -> "TokenUsage":
        p = estimate_tokens(prompt)
        c = estimate_tokens(completion)
        return cls(prompt_tokens=p, completion_tokens=c, total_tokens=p + c)

    def to_dict(self) -> Dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


# ==========================================================================
# Rate limiter persistido
# ==========================================================================
class RateLimiter:
    """Janela deslizante RPM + contadores diários RPD/TPD, por provider."""

    def __init__(self, state_path: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self._state_path = state_path or (Path(settings.vault_path) / "runtime" / USAGE_FILE)
        self._windows: Dict[str, Deque[float]] = {}
        self._daily: Dict[str, Dict[str, Any]] = {}
        self._load()

    # ------------------------------------------------------------- persistência
    def esquecer_janelas(self) -> None:
        """Esquece as janelas de 60 s de todos os provedores.

        Existe para os testes, e por uma razão medida: o `llm_router` é um
        singleton de módulo e o limitador vive dentro dele. Um teste que gasta
        a janela da pollinations (`rpm_limit=1`) faz o teste SEGUINTE — noutra
        ordem, noutro ficheiro — encontrar «rpm_excedido (aguardar 60s)» e cair
        no llm7. Aparecia como falha intermitente: 2 em 5 execuções, e só com
        `pytest-randomly` (que foi o que a expôs).

        Um teste que só passa por causa da ordem em que corre não testa nada —
        e este era o caso. Não se muda o relógio real; esquece-se o que um
        teste anterior fez ao estado global.

        NÃO toca nos contadores diários: esses são persistidos em disco de
        propósito e são o registo verdadeiro do uso.
        """
        with self._lock:
            self._windows.clear()

    def _reset_day_if_needed(self, provider: str, day: str) -> None:
        entry = self._daily.setdefault(provider, {})
        if entry.get("date") != day:
            entry.clear()
            entry["date"] = day
            entry["requests"] = 0
            entry["tokens"] = 0
            entry["cost_usd"] = 0.0

    def _load(self) -> None:
        try:
            if not self._state_path.is_file():
                return
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            daily = raw.get("daily", {})
            if isinstance(daily, dict):
                self._daily = {
                    str(k): dict(v) for k, v in daily.items() if isinstance(v, dict)
                }
        except (OSError, ValueError, TypeError) as exc:
            log.warning("Histórico de uso de LLM ilegível (%s); a reiniciar.", exc)
            self._daily = {}

    def _persist(self) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "updated_at": utcnow_iso(),
                "daily": self._daily,
            }
            tmp = self._state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            import os as _os

            _os.replace(tmp, self._state_path)
        except OSError as exc:
            log.debug("Rate limiter sem persistência: %s", exc)

    # ------------------------------------------------------------------ consulta
    def usage(self, provider: str) -> Dict[str, Any]:
        day = today_utc_str()
        with self._lock:
            self._reset_day_if_needed(provider, day)
            window = self._windows.get(provider, deque())
            now = time.monotonic()
            # `>= 60.0` e não `> 60.0`. A janela expira AO segundo 60, e nesse
            # instante `wait` calculado em `can_call` é 0 — mas a entrada ficava
            # na deque e `len(window) >= rpm_limit` mantinha a recusa. Resultado
            # observado: «rpm_excedido (aguardar 0s)», ou seja, o provedor pedia
            # zero segundos de espera e recusava-se a deixar passar.
            # Apanhado por `test_duas_chamadas_seguidas_usam_as_duas_o_modelo_real`.
            while window and now - window[0] >= 60.0:
                window.popleft()
            entry = self._daily[provider]
            return {
                "date": day,
                "requests_today": int(entry.get("requests", 0)),
                "tokens_today": int(entry.get("tokens", 0)),
                "cost_usd_today": float(entry.get("cost_usd", 0.0)),
                "requests_last_minute": len(window),
            }

    def can_call(
        self,
        provider: str,
        *,
        rpm_limit: int,
        rpd_limit: int,
        tpd_limit: int,
        estimated_tokens: int = 0,
    ) -> Tuple[bool, str]:
        day = today_utc_str()
        with self._lock:
            self._reset_day_if_needed(provider, day)
            window = self._windows.setdefault(provider, deque())
            now = time.monotonic()
            # `>= 60.0` e não `> 60.0`. A janela expira AO segundo 60, e nesse
            # instante `wait` calculado em `can_call` é 0 — mas a entrada ficava
            # na deque e `len(window) >= rpm_limit` mantinha a recusa. Resultado
            # observado: «rpm_excedido (aguardar 0s)», ou seja, o provedor pedia
            # zero segundos de espera e recusava-se a deixar passar.
            # Apanhado por `test_duas_chamadas_seguidas_usam_as_duas_o_modelo_real`.
            while window and now - window[0] >= 60.0:
                window.popleft()
            entry = self._daily[provider]

            if rpm_limit > 0 and len(window) >= rpm_limit:
                wait = max(0.0, 60.0 - (now - window[0]))
                return False, f"rpm_excedido (aguardar {wait:.0f}s)"
            if rpd_limit > 0 and int(entry.get("requests", 0)) >= rpd_limit:
                return False, "rpd_excedido"
            if tpd_limit > 0 and int(entry.get("tokens", 0)) + estimated_tokens > tpd_limit:
                return False, "tpd_excedido"
            return True, "ok"

    def record(
        self,
        provider: str,
        tokens: int,
        cost_usd: float = 0.0,
    ) -> None:
        day = today_utc_str()
        with self._lock:
            self._reset_day_if_needed(provider, day)
            window = self._windows.setdefault(provider, deque())
            window.append(time.monotonic())
            entry = self._daily[provider]
            entry["requests"] = int(entry.get("requests", 0)) + 1
            entry["tokens"] = int(entry.get("tokens", 0)) + max(0, int(tokens))
            entry["cost_usd"] = round(float(entry.get("cost_usd", 0.0)) + float(cost_usd), 6)
            self._persist()

    def headroom(
        self,
        provider: str,
        *,
        rpm_limit: int,
        rpd_limit: int,
        tpd_limit: int,
    ) -> float:
        """Fracção já consumida do limite mais apertado (0.0 a 1.0).

        Serve o failover preventivo: a 85% do limite o provedor é abandonado
        *antes* de bater no 429, para o ciclo nunca parar a meio.
        """
        usage = self.usage(provider)
        ratios = [0.0]
        if rpm_limit > 0:
            ratios.append(float(usage.get("requests_last_minute", 0)) / rpm_limit)
        if rpd_limit > 0:
            ratios.append(float(usage.get("requests_today", 0)) / rpd_limit)
        if tpd_limit > 0:
            ratios.append(float(usage.get("tokens_today", 0)) / tpd_limit)
        return min(1.0, max(ratios))

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {provider: self.usage(provider) for provider in sorted(self._daily)}


# ==========================================================================
# Contratos de pedido/resposta
# ==========================================================================
@dataclass
class LLMRequest:
    prompt: str
    system: str = ""
    task: str = "general"
    max_tokens: int = 1024
    #: Tecto de tempo do pedido HTTP, em segundos. Existe porque o caminho
    #: "sem chave" tinha `timeout=90` cravado no código: um health check que
    #: pedia 3 s esperava 90, e o `timeout_s` que o chamador passava era
    #: aceito na assinatura e deitado fora. `None` = usar o valor do router.
    http_timeout_s: Optional[float] = None
    temperature: float = 0.4
    json_mode: bool = False
    json_schema: Optional[Dict[str, Any]] = None
    untrusted_content: str = ""
    untrusted_source: str = "web"
    agent_id: str = "system"
    context: Dict[str, Any] = field(default_factory=dict)

    def build_prompt(self) -> Tuple[str, str]:
        """Compõe o prompt final aplicando o escudo a conteúdo externo."""
        prompt = self.prompt
        if self.untrusted_content:
            wrapped = prompt_shield.wrap_untrusted(
                self.untrusted_content, source=self.untrusted_source
            )
            prompt = f"{prompt}\n\n{wrapped}"
        if self.json_mode and "json" not in prompt.lower():
            prompt = f"{prompt}\n\nResponde APENAS com um objecto JSON válido."
        return prompt, self.system


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    usage: TokenUsage
    cost_usd: float = 0.0
    latency_ms: int = 0
    is_llm: bool = True
    fallback_chain: List[str] = field(default_factory=list)
    blocked: bool = False
    error: Optional[str] = None
    created_at: str = field(default_factory=utcnow_iso)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "usage": self.usage.to_dict(),
            "cost_usd": round(self.cost_usd, 6),
            "latency_ms": self.latency_ms,
            "is_llm": self.is_llm,
            "fallback_chain": list(self.fallback_chain),
            "blocked": self.blocked,
            "error": self.error,
            "created_at": self.created_at,
        }


# ==========================================================================
# Motor heurístico local (determinístico, sem LLM)
# ==========================================================================
_STOPWORDS = {
    "a", "o", "e", "de", "da", "do", "das", "dos", "em", "no", "na", "para", "por",
    "com", "sem", "que", "um", "uma", "uns", "umas", "os", "as", "the", "and", "or",
    "of", "to", "in", "on", "for", "with", "is", "are", "was", "be", "it", "this",
    "that", "as", "ao", "à", "se", "mais", "como", "mas", "já", "não", "sim", "muito",
}


class LocalHeuristicEngine:
    """Produz respostas úteis e *honestamente marcadas* sem qualquer LLM.

    Usado quando não há chaves configuradas ou todas as quotas estão esgotadas.
    A saída é sempre determinística para o mesmo input, o que a torna testável
    e auditável. Não substitui um LLM: ``is_llm`` vem sempre a ``False``.
    """

    name = "local_heuristic"

    def keywords(self, text: str, limit: int = 12) -> List[str]:
        tokens = re.findall(r"[a-zA-ZÀ-ÿ][a-zA-ZÀ-ÿ0-9\-]{2,}", (text or "").lower())
        freq: Dict[str, int] = {}
        for token in tokens:
            if token in _STOPWORDS:
                continue
            freq[token] = freq.get(token, 0) + 1
        ranked = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))
        return [word for word, _ in ranked[:limit]]

    def summary(self, text: str, max_chars: int = 480) -> str:
        clean = re.sub(r"\s+", " ", (text or "").strip())
        if not clean:
            return "Sem conteúdo para resumir."
        words = clean.split(" ")
        key = self.keywords(clean, limit=6)
        head = " ".join(words[:60])
        if len(head) > max_chars:
            head = head[:max_chars].rsplit(" ", 1)[0] + "…"
        return f"{head} [termos-chave: {', '.join(key) or 'n/d'}]"

    def fill_schema(self, prompt: str, schema: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Preenche um esquema JSON com valores derivados do prompt."""
        keys: List[str] = []
        if isinstance(schema, dict):
            props = schema.get("properties")
            if isinstance(props, dict):
                keys = list(props.keys())
            elif isinstance(schema.get("keys"), list):
                keys = [str(k) for k in schema["keys"]]
        if not keys:
            keys = ["summary", "keywords", "next_action"]

        words = self.keywords(prompt, limit=8)
        base: Dict[str, Any] = {}
        for key in keys:
            lowered = key.lower()
            if lowered in {"keywords", "tags", "terms", "palavras_chave"}:
                base[key] = words
            elif lowered in {"score", "rating", "nota", "confidence", "risk"}:
                base[key] = 50
            elif lowered.startswith("is_") or lowered.startswith("has_"):
                base[key] = False
            elif any(t in lowered for t in ("count", "number", "qty", "num_")):
                base[key] = 0
            elif any(t in lowered for t in ("price", "cost", "usd", "revenue", "amount")):
                base[key] = 0.0
            elif any(t in lowered for t in ("list", "steps", "items", "actions", "risks")):
                base[key] = []
            elif any(t in lowered for t in ("summary", "description", "text", "rationale")):
                base[key] = self.summary(prompt)
            else:
                base[key] = self.summary(prompt, max_chars=240)
        base["_engine"] = "local_heuristic"
        base["_note"] = (
            "Resposta determinística do motor local (sem LLM). "
            "Configura GROQ_API_KEY/GEMINI_API_KEY para raciocínio real."
        )
        return base

    def generate(self, prompt: str, task: str) -> str:
        keywords = ", ".join(self.keywords(prompt, limit=8)) or "n/d"
        return (
            f"[MOTOR LOCAL — SEM LLM] Tarefa: {task}.\n"
            f"Resumo: {self.summary(prompt)}\n"
            f"Termos-chave: {keywords}\n"
            "Recomendação: registar como pendente de revisão humana; "
            "não produzir activos até haver validação de demanda."
        )


# ==========================================================================
# Providers HTTP
# ==========================================================================
def _http_post_raw(
    url: str,
    payload: Dict[str, Any],
    headers: Dict[str, str],
    timeout: int = HTTP_TIMEOUT_SECONDS,
) -> Tuple[str, str]:
    """POST JSON com urllib (sem dependências), com retry simples.

    Devolve ``(corpo, content_type)`` sem interpretar o corpo. Existe porque
    o GitHub Models responde ``text/plain`` (ver GITHUB_MODELS_ENDPOINTS):
    forçar JSON aqui fazia o provider parecer morto quando estava vivo.
    """
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json")
    for key, value in headers.items():
        request.add_header(key, value)

    last_error: Optional[BaseException] = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
                ctype = response.headers.get("Content-Type", "") or ""
            return body, ctype
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                pass
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep((2 ** attempt) + random.uniform(0, 0.5))
                last_error = exc
                continue
            raise ExternalServiceError(
                f"HTTP {exc.code} em {url.split('?')[0]}: {detail or exc.reason}",
                details={"status": exc.code, "url": url.split("?")[0]},
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt < 2:
                time.sleep((2 ** attempt) + random.uniform(0, 0.5))
                last_error = exc
                continue
            raise ExternalServiceError(
                f"Falha de rede em {url.split('?')[0]}: {exc}",
                details={"url": url.split("?")[0]},
            ) from exc
    raise ExternalServiceError(f"Falha após 3 tentativas: {last_error}")


def _http_post_json(
    url: str,
    payload: Dict[str, Any],
    headers: Dict[str, str],
    timeout: int = HTTP_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """Como :func:`_http_post_raw`, mas exige JSON e explica quando não é."""
    body, ctype = _http_post_raw(url, payload, headers, timeout=timeout)
    if not body.strip():
        return {}
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        # Um 200 com HTML no corpo é o que um proxy de egress devolve quando
        # bloqueia o destino. Sem o corpo e o Content-Type no erro, isto
        # aparece como 'JSONDecodeError char 0' e nada se percebe.
        raise ExternalServiceError(
            f"Resposta não-JSON (HTTP 200) em {url.split('?')[0]} "
            f"[{ctype}]: {body[:200]!r}"
        ) from exc


@dataclass
class ProviderSpec:
    name: str
    rpm_limit: int
    rpd_limit: int
    tpd_limit: int
    model: str
    configured: bool


def _motivo_indisponivel(name: str) -> str:
    """Porque é que este provider não está configurado — dito com verdade.

    Antes, tudo o que não estivesse configurado aparecia como ``sem_chave``.
    Para o motor local isso era falso e enganador: ele não usa chave nenhuma.
    Um diagnóstico que mente custa mais caro do que um que se cala.
    """
    if name == "local_gguf":
        return "gguf_nao_encontrado"
    if name == "ollama":
        return "ollama_desligado"
    if name in ("llm7", "pollinations"):
        return "desligado_por_omissao"
    return "sem_chave"


class LLMRouter:
    """Ponto único de acesso a modelos de linguagem em toda a holding."""

    def __init__(self) -> None:
        self.limiter = RateLimiter()
        self.local_engine = LocalHeuristicEngine()
        self._lock = threading.RLock()
        self._last_response: Optional[LLMResponse] = None
        self._trace_hook: Optional[Any] = None

    # ------------------------------------------------------------------ traces
    def set_trace_hook(self, hook: Optional[Any]) -> None:
        """Permite que ``observability_langfuse`` escute cada chamada."""
        self._trace_hook = hook

    # ------------------------------------------------------------------ specs
    def provider_specs(self) -> List[ProviderSpec]:
        return [
            ProviderSpec(
                name="groq",
                rpm_limit=settings.groq_rpm_limit,
                rpd_limit=settings.groq_rpd_limit,
                tpd_limit=settings.groq_tpd_limit,
                model=settings.groq_model_reasoning,
                configured=bool(settings.groq_api_key),
            ),
            ProviderSpec(
                name="gemini",
                rpm_limit=settings.gemini_rpm_limit,
                rpd_limit=settings.gemini_rpd_limit,
                tpd_limit=settings.gemini_tpd_limit,
                model=settings.gemini_model,
                configured=bool(settings.gemini_api_key),
            ),
            ProviderSpec(
                name="github_models",
                rpm_limit=settings.github_models_rpm_limit,
                rpd_limit=settings.github_models_rpd_limit,
                tpd_limit=settings.github_models_tpd_limit,
                model=settings.github_models_model,
                configured=bool(
                    settings.github_models_enabled
                    and settings.github_models_ativo
                    and settings.github_models_token
                ),
            ),
            ProviderSpec(
                name="openrouter",
                rpm_limit=settings.openrouter_rpm_limit,
                rpd_limit=settings.openrouter_rpd_limit,
                tpd_limit=0,
                model=settings.openrouter_model,
                configured=bool(settings.openrouter_api_key),
            ),
            ProviderSpec(
                name="ollama",
                rpm_limit=0,
                rpd_limit=0,
                tpd_limit=0,
                model=settings.ollama_model,
                configured=bool(settings.ollama_enabled),
            ),
            # Endpoints públicos SEM chave. Desligados por omissão: só entram
            # na cadeia com LLM_SEM_CHAVE_ATIVO=true. Sem isso, declará-los
            # como disponíveis punha a holding a tentar rede em cada chamada.
            ProviderSpec(
                name="llm7",
                rpm_limit=30,
                rpd_limit=0,
                tpd_limit=0,
                model=self.SEM_CHAVE_MODELOS["llm7"],
                configured=bool(getattr(settings, "llm_sem_chave_ativo", False)),
            ),
            ProviderSpec(
                name="pollinations",
                rpm_limit=1,
                rpd_limit=0,
                tpd_limit=0,
                model=self.SEM_CHAVE_MODELOS["pollinations"],
                configured=bool(getattr(settings, "llm_sem_chave_ativo", False)),
            ),
            # Motor GGUF local: zero chave, zero rede, zero limite. Só conta
            # como configurado se o ficheiro existir — um caminho morto não
            # deve gastar uma tentativa da cadeia.
            ProviderSpec(
                name="local_gguf",
                rpm_limit=0,
                rpd_limit=0,
                tpd_limit=0,
                model=Path(settings.local_gguf_path).name if settings.local_gguf_path else "",
                configured=bool(
                    settings.local_gguf_path
                    and Path(settings.local_gguf_path).is_file()
                ),
            ),
        ]

    def status(self) -> Dict[str, Any]:
        specs = {spec.name: spec for spec in self.provider_specs()}
        order = [p for p in settings.llm_provider_order]
        result: Dict[str, Any] = {"order": order, "providers": {}, "last_response": None}
        for name, spec in specs.items():
            can, reason = self.limiter.can_call(
                name,
                rpm_limit=spec.rpm_limit,
                rpd_limit=spec.rpd_limit,
                tpd_limit=spec.tpd_limit,
            )
            result["providers"][name] = {
                "configured": spec.configured,
                # Um provider de verdade (GGUF, Ollama, API) é um modelo.
                # Só o stub heurístico tem is_model False.
                "is_model": True,
                "model": spec.model,
                "limits": {
                    "rpm": spec.rpm_limit,
                    "rpd": spec.rpd_limit,
                    "tpd": spec.tpd_limit,
                },
                "usage": self.limiter.usage(name),
                "available": bool(spec.configured and can),
                "reason": (
                    "pronto"
                    if (spec.configured and can)
                    else (reason if spec.configured else _motivo_indisponivel(name))
                ),
            }
        # O `local` é o stub heurístico: NÃO é um modelo de linguagem. Dizer
        # «available: True» sem qualificar foi o que fez o ecrã do APK
        # mostrar «MOTOR DE IA · ONLINE» num servidor sem GGUF, respondendo
        # com um eco da pergunta. `is_model: False` é o campo que permite a
        # qualquer cliente distinguir raciocínio de reorganização de palavras.
        # Resumo explícito, para o cliente não ter de interpretar a lista.
        # `tem_modelo` é a única pergunta que o utilizador faz na prática:
        # «isto pensa, ou está só a repetir-me?»
        modelos = [
            n for n, d in result["providers"].items()
            if d.get("is_model") and d.get("available")
        ]
        result["tem_modelo"] = bool(modelos)
        result["modelos_disponiveis"] = modelos
        result["motor_real"] = modelos[0] if modelos else "heuristic-v1 (stub)"

        result["providers"]["local"] = {
            "configured": True,
            "is_model": False,
            "model": "heuristic-v1",
            "limits": {"rpm": 0, "rpd": 0, "tpd": 0},
            "usage": self.limiter.usage("local"),
            "available": True,
            "reason": "sempre_disponivel",
        }
        if self._last_response is not None:
            result["last_response"] = self._last_response.to_dict()
        return result

    # ------------------------------------------------------------------ chamadas
    def _call_groq(self, request: LLMRequest, prompt: str, system: str) -> LLMResponse:
        model = (
            settings.groq_model_reasoning
            if request.task in {"reasoning", "strategy", "code", "analysis", "judge"}
            else settings.groq_model_fast
        )
        if request.json_mode:
            model = settings.groq_model_reasoning
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": max(64, request.max_tokens),
        }
        if request.json_mode:
            payload["response_format"] = {"type": "json_object"}
        started = time.monotonic()
        # A Groq retira modelos sem aviso e um 400 model_not_found não é
        # retentado — a chave do utilizador pareceria inválida. Tentam-se
        # nomes alternativos antes de desistir do provider.
        tentativas = [model] + [
            outro for outro in self.GROQ_MODEL_FALLBACKS if outro != model
        ]
        raw = None
        erros: list[str] = []
        for nome in tentativas:
            payload["model"] = nome
            try:
                raw = _http_post_json(
                    "https://api.groq.com/openai/v1/chat/completions",
                    payload,
                    {"Authorization": f"Bearer {settings.groq_api_key}"},
                )
                model = nome
                break
            except ExternalServiceError as exc:
                if "HTTP 400" not in str(exc) and "404" not in str(exc):
                    raise
                erros.append(f"{nome}: {str(exc)[:120]}")
        if raw is None:
            raise ExternalServiceError(
                "Groq recusou todos os modelos configurados: " + " | ".join(erros)
            )
        latency = int((time.monotonic() - started) * 1000)
        try:
            text = raw["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ExternalServiceError(f"Resposta Groq inesperada: {raw}") from exc
        usage_raw = raw.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(usage_raw.get("prompt_tokens", estimate_tokens(prompt))),
            completion_tokens=int(
                usage_raw.get("completion_tokens", estimate_tokens(text))
            ),
            total_tokens=0,
        )
        usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
        return LLMResponse(
            text=text, provider="groq", model=model, usage=usage,
            cost_usd=0.0, latency_ms=latency, is_llm=True,
        )

    def _call_gemini(self, request: LLMRequest, prompt: str, system: str) -> LLMResponse:
        model = settings.gemini_model
        contents: List[Dict[str, Any]] = [{"role": "user", "parts": [{"text": prompt}]}]
        payload: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": request.temperature,
                "maxOutputTokens": max(64, request.max_tokens),
            },
        }
        if request.json_mode:
            payload["generationConfig"]["responseMimeType"] = "application/json"
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{urllib.parse.quote(model)}:generateContent?key="
            f"{urllib.parse.quote(settings.gemini_api_key)}"
        )
        started = time.monotonic()
        raw = _http_post_json(url, payload, {})
        latency = int((time.monotonic() - started) * 1000)
        try:
            candidates = raw.get("candidates") or []
            parts = candidates[0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts)
        except (KeyError, IndexError, TypeError) as exc:
            raise ExternalServiceError(f"Resposta Gemini inesperada: {raw}") from exc
        meta = raw.get("usageMetadata") or {}
        usage = TokenUsage(
            prompt_tokens=int(meta.get("promptTokenCount", estimate_tokens(prompt))),
            completion_tokens=int(
                meta.get("candidatesTokenCount", estimate_tokens(text))
            ),
            total_tokens=0,
        )
        usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
        return LLMResponse(
            text=text, provider="gemini", model=model, usage=usage,
            cost_usd=0.0, latency_ms=latency, is_llm=True,
        )

    #: Modelos alternativos na Groq. Os IDs levam prefixo de autor e sufixo de
    #: versão (`openai/gpt-oss-120b`, `qwen/qwen3-27b`); escrever o nome curto
    #: dá HTTP 400 e a chave do utilizador parece inválida quando só o nome
    #: do modelo estava errado.
    GROQ_MODEL_FALLBACKS = (
        "openai/gpt-oss-120b",
        "qwen/qwen3-27b",
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
    )

    #: Endpoints do GitHub Models, por ordem de tentativa.
    #:
    #: Medido no runner do GitHub (sonda_rede.txt / run 46131623640):
    #:   models.github.ai                      DNS ok, POST 200 (com e sem token)
    #:   models.inference.ai.azure.com         **NÃO RESOLVE** (Name or service
    #:                                         not known) — o endpoint original
    #:                                         está desligado, não só descontinuado.
    #:
    #: O primeiro tem de ser o que funciona. Antes desta correcção o endpoint
    #: morto vinha primeiro e cada chamada pagava o timeout dele antes de
    #: tentar o bom — na prática o provider nunca era usado.
    GITHUB_MODELS_ENDPOINTS = (
        "https://models.github.ai/inference/chat/completions",
        "https://models.inference.ai.azure.com/chat/completions",
    )

    #: Timeout curto para o GitHub Models. O router usa 30 s por omissão, mas
    #: um endpoint morto não deve custar 30 s antes de se tentar o seguinte.
    GITHUB_MODELS_TIMEOUT = 20

    def _call_github_models(
        self, request: LLMRequest, prompt: str, system: str
    ) -> LLMResponse:
        model = settings.github_models_model
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": max(64, request.max_tokens),
        }
        if request.json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {settings.github_models_token}",
            "Accept": "application/json",
        }
        started = time.monotonic()
        raw: Optional[Dict[str, Any]] = None
        ultimo_erro: Optional[Exception] = None
        # Guardar TODOS os erros, não só o último: reportar apenas o do
        # endpoint final escondeu durante duas runs que o problema estava no
        # primeiro (o vivo), não no segundo (o morto).
        erros: list[str] = []
        for url in self.GITHUB_MODELS_ENDPOINTS:
            try:
                # Timeout curto: um endpoint morto não pode custar 30 s antes
                # de se tentar o seguinte (com retry de 3x, seriam 90 s).
                corpo, ctype = _http_post_raw(
                    url, payload, headers, timeout=self.GITHUB_MODELS_TIMEOUT
                )
                try:
                    raw = json.loads(corpo) if corpo.strip() else {}
                except json.JSONDecodeError:
                    # ATENÇÃO — isto não é um modelo a responder em texto puro.
                    #
                    # Medido no runner (sonda_rede.txt, run 46135545055):
                    #   modelo gpt-4o-mini              -> 200 text/plain "OK"
                    #   modelo gpt-4.1-mini             -> 200 text/plain "OK"
                    #   modelo INEXISTENTE              -> 200 text/plain "OK"
                    #   caminho /caminho/que/nao/existe -> 200 text/plain "OK"
                    #   corpo "isto-nao-e-json"         -> 200 text/plain "OK"
                    #
                    # Um LLM real responde de forma diferente a cada um destes.
                    # Um servidor real devolve 404 a um caminho inválido e 400
                    # a um corpo inválido. Isto é um proxy de egress que aceita
                    # qualquer pedido e devolve sempre "OK" — não há IA lá.
                    #
                    # Aceitar este "OK" como resposta foi um erro meu numa
                    # versão anterior: punha is_llm=True e fazia o relatório
                    # dizer "LLM real" com zero inteligência.
                    raise ExternalServiceError(
                        f"models.github.ai devolveu 200 text/plain "
                        f"({corpo[:60]!r}) para um pedido válido — é um proxy "
                        f"de egress, não a API do GitHub Models. Ignorado."
                    )
                break
            except Exception as exc:  # 404 de endpoint descontinuado, 401, 429…
                ultimo_erro = exc
                erros.append(f"{url} -> {type(exc).__name__}: {exc}")
                log.info("GitHub Models: %s falhou (%s); a tentar o seguinte", url, exc)
        if raw is None:
            raise ExternalServiceError(
                "GitHub Models indisponível em "
                f"{len(self.GITHUB_MODELS_ENDPOINTS)} endpoints: " + " | ".join(erros)
            )
        latency = int((time.monotonic() - started) * 1000)

        try:
            escolha = (raw.get("choices") or [])[0]
            text = escolha["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ExternalServiceError(
                f"Resposta GitHub Models inesperada: {str(raw)[:300]}"
            ) from exc
        if not text.strip():
            raise ExternalServiceError("GitHub Models devolveu resposta vazia")

        meta = raw.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(meta.get("prompt_tokens", estimate_tokens(prompt))),
            completion_tokens=int(
                meta.get("completion_tokens", estimate_tokens(text))
            ),
            total_tokens=0,
        )
        usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
        return LLMResponse(
            text=text, provider="github_models", model=model, usage=usage,
            cost_usd=0.0, latency_ms=latency, is_llm=True,
        )

    def _call_openrouter(self, request: LLMRequest, prompt: str, system: str) -> LLMResponse:
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: Dict[str, Any] = {
            "model": settings.openrouter_model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": max(64, request.max_tokens),
        }
        started = time.monotonic()
        raw = _http_post_json(
            "https://openrouter.ai/api/v1/chat/completions",
            payload,
            {
                "Authorization": f"Bearer {settings.openrouter_api_key}",
                "HTTP-Referer": "https://github.com/automaton-holding",
                "X-Title": "Automaton Holding Corp",
            },
        )
        latency = int((time.monotonic() - started) * 1000)
        try:
            text = raw["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ExternalServiceError(f"Resposta OpenRouter inesperada: {raw}") from exc
        usage_raw = raw.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(usage_raw.get("prompt_tokens", estimate_tokens(prompt))),
            completion_tokens=int(
                usage_raw.get("completion_tokens", estimate_tokens(text))
            ),
            total_tokens=0,
        )
        usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
        return LLMResponse(
            text=text, provider="openrouter", model=settings.openrouter_model,
            usage=usage, cost_usd=0.0, latency_ms=latency, is_llm=True,
        )

    def _call_ollama(self, request: LLMRequest, prompt: str, system: str) -> LLMResponse:
        """Ollama, preferindo o endpoint OpenAI-compatível.

        O Ollama expõe duas APIs: a nativa (`/api/chat`, que devolve
        `message.content` e `eval_count`) e a compatível com OpenAI
        (`/v1/chat/completions`, que devolve o mesmo envelope da Groq e da
        OpenAI). A segunda é preferível:

        * é o mesmo formato que os outros providers já falam, portanto um
          Ollama remoto (num portátil com 16 GB, por exemplo) comporta-se
          exactamente como a Groq — uma só via de código;
        * é a que ferramentas externas (PraisonAI, OpenAI SDK, LangChain)
          esperam encontrar em `http://localhost:11434/v1`.

        A nativa fica como alternativa, para Ollama antigo sem `/v1`.
        """
        try:
            return self._call_ollama_openai(request, prompt, system)
        except ExternalServiceError as exc:
            log.info("Ollama /v1 indisponível (%s); a tentar a API nativa", exc)
            return self._call_ollama_nativo(request, prompt, system)

    # ------------------------------------------------------------------ #
    # Endpoints públicos SEM CHAVE (licença dos serviços: uso livre, com
    # limites). Não são chave de nada: NÃO exigem registo, token nem cartão.
    #
    # Estado real: estes dois domínios estão bloqueados neste sandbox
    # (curl devolve 000). Ficam implementados, testados com resposta
    # simulada, e DESLIGADOS por omissão — ligam-se com
    # `LLM_SEM_CHAVE_ATIVO=true` num sítio com rede aberta. Prometer que
    # funcionam sem os ter medido seria o mesmo erro que a ancoragem de
    # factos veio corrigir.
    # ------------------------------------------------------------------ #
    def _call_sem_chave(
        self, request: LLMRequest, prompt: str, system: str, provider: str
    ) -> LLMResponse:
        """Cliente OpenAI-compatível para um endpoint que não pede chave."""
        url = self.SEM_CHAVE_URLS[provider]
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: Dict[str, Any] = {
            "model": self.SEM_CHAVE_MODELOS.get(provider, "openai"),
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": max(64, request.max_tokens),
            "stream": False,
        }
        if request.json_mode:
            payload["response_format"] = {"type": "json_object"}
        started = time.monotonic()
        # 90 s era o valor de antes, cravado. Passa a vir do pedido quando o
        # chamador o define — e o `timeout=90` era o triplo do timeout global
        # do router (HTTP_TIMEOUT_SECONDS), pelo que uma sonda "rápida" podia
        # demorar 90 s sem que ninguém tivesse pedido isso.
        raw = _http_post_json(
            url,
            payload,
            {},
            timeout=int(request.http_timeout_s or HTTP_TIMEOUT_SECONDS),
        )
        latency = int((time.monotonic() - started) * 1000)
        try:
            escolha = (raw.get("choices") or [])[0]
            texto = (escolha.get("message") or {}).get("content") or ""
        except (AttributeError, IndexError, TypeError) as exc:
            raise ExternalServiceError(
                f"Resposta de {provider} inesperada: {str(raw)[:200]}"
            ) from exc
        if not texto.strip():
            raise ExternalServiceError(f"{provider} devolveu resposta vazia")
        uso = raw.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(uso.get("prompt_tokens", estimate_tokens(prompt))),
            completion_tokens=int(uso.get("completion_tokens", estimate_tokens(texto))),
            total_tokens=0,
        )
        usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
        return LLMResponse(
            text=texto,
            provider=provider,
            model=self.SEM_CHAVE_MODELOS.get(provider, "openai"),
            usage=usage,
            latency_ms=latency,
            cost_usd=0.0,
            is_llm=True,
        )

    #: Endpoints públicos que respondem sem chave. Ver `_call_sem_chave`.
    SEM_CHAVE_URLS = {
        "llm7": "https://api.llm7.io/v1/chat/completions",
        "pollinations": "https://text.pollinations.ai/openai",
    }
    SEM_CHAVE_MODELOS = {
        "llm7": "gpt-4o-mini",
        "pollinations": "openai",
    }

    def _call_ollama_openai(
        self, request: LLMRequest, prompt: str, system: str
    ) -> LLMResponse:
        """Endpoint OpenAI-compatível do Ollama: `{base}/v1/chat/completions`."""
        base = settings.ollama_base_url.rstrip("/")
        if base.endswith("/v1"):
            url = base + "/chat/completions"
        else:
            url = base + "/v1/chat/completions"
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload: Dict[str, Any] = {
            "model": settings.ollama_model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": max(64, request.max_tokens),
            "stream": False,
        }
        if request.json_mode:
            payload["response_format"] = {"type": "json_object"}
        started = time.monotonic()
        raw = _http_post_json(url, payload, {}, timeout=180)
        latency = int((time.monotonic() - started) * 1000)
        try:
            text = raw["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ExternalServiceError(
                f"Resposta Ollama /v1 inesperada: {str(raw)[:200]}"
            ) from exc
        if not text.strip():
            raise ExternalServiceError("Ollama /v1 devolveu resposta vazia")
        meta = raw.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(meta.get("prompt_tokens", estimate_tokens(prompt))),
            completion_tokens=int(meta.get("completion_tokens", estimate_tokens(text))),
            total_tokens=0,
        )
        usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
        return LLMResponse(
            text=text, provider="ollama", model=settings.ollama_model,
            usage=usage, cost_usd=0.0, latency_ms=latency, is_llm=True,
        )

    def _call_ollama_nativo(
        self, request: LLMRequest, prompt: str, system: str
    ) -> LLMResponse:
        payload: Dict[str, Any] = {
            "model": settings.ollama_model,
            "messages": (
                ([{"role": "system", "content": system}] if system else [])
                + [{"role": "user", "content": prompt}]
            ),
            "stream": False,
            "options": {
                "temperature": request.temperature,
                "num_predict": max(64, request.max_tokens),
            },
        }
        if request.json_mode:
            payload["format"] = "json"
        url = settings.ollama_base_url.rstrip("/") + "/api/chat"
        started = time.monotonic()
        raw = _http_post_json(url, payload, {}, timeout=180)
        latency = int((time.monotonic() - started) * 1000)
        text = ""
        if isinstance(raw.get("message"), dict):
            text = raw["message"].get("content", "") or ""
        if not text:
            text = raw.get("response", "") or ""
        usage = TokenUsage(
            prompt_tokens=int(raw.get("prompt_eval_count", estimate_tokens(prompt))),
            completion_tokens=int(raw.get("eval_count", estimate_tokens(text))),
            total_tokens=0,
        )
        usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
        return LLMResponse(
            text=text, provider="ollama", model=settings.ollama_model,
            usage=usage, cost_usd=0.0, latency_ms=latency, is_llm=True,
        )

    #: Cache do modelo carregado. Carregar o GGUF leva ~0,6 s, mas em CPU o
    #: que dói é ficar a recarregar 397 MB por chamada — os 11 agentes fazem
    #: dezenas. Chave = (caminho, contexto, threads).
    _gguf_cache: Dict[Any, Any] = {}

    def _carregar_gguf(self) -> Any:
        """Abre o GGUF com llama-cpp-python, uma vez por processo."""
        if not settings.local_gguf_path:
            raise ExternalServiceError("LOCAL_GGUF_PATH não definido")
        caminho = Path(settings.local_gguf_path)
        if not caminho.is_file():
            raise ExternalServiceError(f"GGUF inexistente: {caminho}")
        chave = (str(caminho), settings.local_gguf_ctx, settings.local_gguf_threads)
        if chave in self._gguf_cache:
            return self._gguf_cache[chave]
        try:
            from llama_cpp import Llama
        except ImportError as exc:
            raise ExternalServiceError(
                "llama-cpp-python não instalado (pip install llama-cpp-python)"
            ) from exc
        modelo = Llama(
            model_path=str(caminho),
            n_ctx=settings.local_gguf_ctx,
            n_threads=max(1, settings.local_gguf_threads),
            verbose=False,
        )
        self._gguf_cache[chave] = modelo
        log.warning("Motor local carregado: %s (%d ctx)", caminho.name,
                    settings.local_gguf_ctx)
        return modelo

    @staticmethod
    def limpar_raciocinio(texto: str) -> str:
        """Remove o bloco ``<think>…</think>`` que os Qwen3 põem à frente.

        Sem isto, a resposta que chega ao utilizador começa com dezenas de
        linhas de raciocínio em inglês antes da resposta em português. Medido
        em ``POST /llm/chat``: o texto devolvido era
        ``"<think>\nOkay, the user is asking…</think>\n\nA capital de Moza…"``.

        Se o bloco ficou aberto (o modelo esgotou os tokens a pensar), o que
        sobra não é resposta nenhuma — devolve-se string vazia para o chamador
        poder decidir, em vez de mostrar meio pensamento como se fosse facto.
        """
        if not texto:
            return texto
        limpo = re.sub(r"<think\b[^>]*>.*?</think\s*>", "", texto, flags=re.S | re.I)
        if "<think" in limpo.lower():
            limpo = re.sub(r"<think\b[^>]*>.*", "", limpo, flags=re.S | re.I)
        return limpo.strip()

    @staticmethod
    def extrair_json(texto: str) -> Optional[str]:
        """Tira o JSON de uma resposta que pode trazer raciocínio à frente.

        Os modelos Qwen3 abrem um bloco ``<think>…</think>`` antes da
        resposta. Medido neste sandbox: com ``max_tokens=160`` o orçamento
        acabava *dentro* do raciocínio e o JSON nunca aparecia; o modelo
        respondeu de facto, só não chegou ao fim. Isto separa os dois.
        """
        if not texto:
            return None
        limpo = re.sub(r"<think\b[^>]*>.*?</think\s*>", "", texto, flags=re.S | re.I)
        if "<think" in limpo.lower():  # bloco aberto e não fechado
            limpo = re.sub(r"<think\b[^>]*>.*", "", limpo, flags=re.S | re.I)
        limpo = limpo.strip()
        if not limpo:
            return None
        # Cerca de código ```json … ```
        cerca = re.search(r"```(?:json)?\s*(.+?)```", limpo, re.S | re.I)
        if cerca:
            limpo = cerca.group(1).strip()
        if limpo.startswith("{"):
            return limpo
        # Último objecto {...} que feche
        inicio = limpo.find("{")
        fim = limpo.rfind("}")
        if inicio != -1 and fim > inicio:
            return limpo[inicio: fim + 1]
        return None

    def _call_local_gguf(
        self, request: LLMRequest, prompt: str, system: str
    ) -> LLMResponse:
        """Inferência local num ficheiro GGUF — sem rede, sem chave, sem cota.

        Orçamento de tokens: os esquadrões pedem 300–700 tokens. Um Qwen3
        gasta parte disso a raciocinar antes da resposta, por isso o mínimo
        aqui é 512; com menos, o JSON sai cortado a meio e parece falha do
        motor.
        """
        modelo = self._carregar_gguf()
        sistema = system or ""
        if request.json_mode:
            # `/no_think` reduz o bloco de raciocínio; mesmo assim ele
            # aparece, e `extrair_json` limpa-o depois.
            sistema = ("/no_think\nResponde APENAS com JSON válido, sem texto "
                       "à volta, sem markdown." + ("\n" + sistema if sistema else ""))
        elif sistema:
            # Em texto livre não se pedia /no_think e o modelo gastava tokens
            # (e tempo de CPU, que aqui é caro) a pensar antes de responder.
            sistema = "/no_think\n" + sistema
        mensagens: List[Dict[str, str]] = []
        if sistema:
            mensagens.append({"role": "system", "content": sistema})
        mensagens.append({"role": "user", "content": prompt})

        started = time.monotonic()
        try:
            saida = modelo.create_chat_completion(
                messages=mensagens,
                max_tokens=max(512, request.max_tokens),
                temperature=request.temperature,
            )
        except Exception as exc:
            raise ExternalServiceError(f"GGUF falhou: {type(exc).__name__}: {exc}") from exc
        latency = int((time.monotonic() - started) * 1000)

        escolha = (saida.get("choices") or [{}])[0]
        texto = (escolha.get("message") or {}).get("content") or ""
        # O Qwen3 abre sempre um bloco <think> antes da resposta. Sem esta
        # limpeza, o utilizador recebe o raciocínio em inglês à frente da
        # frase que pediu — medido em POST /llm/chat, provider local_gguf.
        texto = self.limpar_raciocinio(texto)
        if not texto.strip():
            raise ExternalServiceError("Motor local devolveu resposta vazia")

        uso = saida.get("usage") or {}
        usage = TokenUsage(
            prompt_tokens=int(uso.get("prompt_tokens", estimate_tokens(prompt))),
            completion_tokens=int(uso.get("completion_tokens", estimate_tokens(texto))),
            total_tokens=0,
        )
        usage.total_tokens = usage.prompt_tokens + usage.completion_tokens
        return LLMResponse(
            text=texto,
            provider="local_gguf",
            model=Path(settings.local_gguf_path).name,
            usage=usage,
            cost_usd=0.0,
            latency_ms=latency,
            is_llm=True,
        )

    # ------------------------------------------------------------------ público
    def _espera_vale_a_pena(self, provider: str, motivo: str) -> float:
        """Segundos a esperar pela janela do provedor, ou 0 para desistir.

        Só responde com um valor > 0 quando TODAS estas condições se verificam:

          - o provedor não usa chave (não há alternativa paga a preservar);
          - o motivo é `rpm_excedido` (uma janela de tempo, não uma quota);
          - a espera cabe em `settings.llm_espera_max_s`.

        Zero significa «não vale a pena, passa ao seguinte» — e é o
        comportamento para tudo o resto, incluindo qualquer motivo que não se
        saiba interpretar. Na dúvida, não se bloqueia o ciclo.
        """
        if provider not in self.SEM_CHAVE_URLS:
            return 0.0
        if not motivo.startswith("rpm_excedido"):
            return 0.0
        maximo = float(getattr(settings, "llm_espera_max_s", 70.0) or 0.0)
        if maximo <= 0:
            return 0.0
        # O motivo traz «(aguardar 47s)»; se não trouxer, não se adivinha.
        achado = re.search(r"aguardar\s+([0-9]+)s", motivo or "")
        if not achado:
            return 0.0
        espera = float(achado.group(1))
        return espera if 0 < espera <= maximo else 0.0

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Executa a cadeia de fallback e devolve sempre uma ``LLMResponse``.

        O `system` de todas as chamadas passa por `grounding.ancorar()`: um
        modelo de 0,6B inventa factos de Moçambique quando não os tem à frente
        (mediu-se: «a moeda é o moeda nacional», pagamentos «Paytm» e
        «Mobis»). A ancoragem é feita aqui, e não em cada esquadrão, para não
        depender de nenhum se lembrar.
        """
        # ------------------------------------------------------------------
        # Fase 4: desvio para o cérebro novo (backend/brain), opt-in.
        #
        # Fica AQUI, no único ponto por onde passam todos os chamadores, e não
        # em cada um dos nove sítios. Um desvio por chamador exigiria editar
        # nove ficheiros com testes verdes, e cada um deles teria de aprender
        # a ler um tipo de resposta diferente — um erro em qualquer deles não
        # apareceria no CI, apareceria num ciclo de produção.
        #
        # Com a flag desligada (omissão) este bloco não faz nada e o legado
        # corre exactamente como antes. Isso é o que permite ligar, medir e
        # desligar sem reverter código.
        # ------------------------------------------------------------------
        from ..brain.ponte import brain_ativo, completar_pelo_brain

        if brain_ativo():
            return completar_pelo_brain(request)

        prompt, system = request.build_prompt()
        system = grounding.ancorar(system)

        # Cassettes: se houver resposta gravada, devolvê-la sem tocar em
        # provider nenhum. É o que permite testar o caminho real da IA no CI,
        # onde não há GGUF nem chaves — a prática que o crewAI tem com as 242
        # cassettes dele. Em `reproduzir`, uma cassette em falta levanta erro
        # em vez de cair no stub: cair no stub em silêncio é precisamente a
        # mentira que estas gravações existem para evitar.
        gravada = llm_cassettes.interceptar(
            {
                "prompt": prompt,
                "system": system,
                "temperature": getattr(request, "temperature", None),
                "max_tokens": getattr(request, "max_tokens", None),
                "json_mode": getattr(request, "json_mode", False),
            }
        )
        if gravada is not None:
            # `usage` vem como dict do JSON; TokenUsage não aceita dict cego.
            uso = gravada.get("usage") or {}
            return LLMResponse(
                text=gravada.get("text", ""),
                provider=gravada.get("provider", "cassette"),
                model=gravada.get("model", "gravado"),
                usage=TokenUsage(
                    prompt_tokens=uso.get("prompt_tokens", 0),
                    completion_tokens=uso.get("completion_tokens", 0),
                    total_tokens=uso.get("total_tokens", 0),
                ),
                latency_ms=gravada.get("latency_ms", 0),
                fallback_chain=gravada.get("fallback_chain") or ["cassette"],
                error=gravada.get("error"),
            )
        estimated = estimate_tokens(prompt) + max(32, request.max_tokens // 2)
        chain: List[str] = []
        errors: List[str] = []

        order = list(settings.llm_provider_order) or ["local"]
        if request.json_mode and "groq" in order:
            # Groq é o único com json_object garantido no tier gratuito.
            order.remove("groq")
            order.insert(0, "groq")

        for provider in order:
            spec = next((s for s in self.provider_specs() if s.name == provider), None)
            if provider == "local":
                continue
            if spec is None or not spec.configured:
                continue
            allowed, reason = self.limiter.can_call(
                provider,
                rpm_limit=spec.rpm_limit,
                rpd_limit=spec.rpd_limit,
                tpd_limit=spec.tpd_limit,
                estimated_tokens=estimated,
            )
            if not allowed:
                # ESPERAR A JANELA, em vez de desistir — mas só para provedores
                # sem chave, e só até um limite.
                #
                # O defeito medido: a pollinations responde 3/3 às perguntas de
                # controlo, é o único provedor que prova ser um modelo, e tem
                # `rpm_limit=1`. A segunda pergunta, feita segundos depois da
                # primeira, era recusada com «rpm_excedido (aguardar 60s)» e caía
                # no heurístico — texto inventado com aparência de raciocínio.
                #
                # O router TINHA a informação: `can_call` devolve quanto falta
                # esperar. Deitava-a fora. Esperar 60 s e receber uma resposta
                # real é melhor do que responder em 0 ms com uma mentira.
                #
                # Três limites, para isto não se tornar uma armadilha:
                #   1. só para provedores em `SEM_CHAVE_URLS` — um provedor com
                #      chave e quota esgotada deve passar ao seguinte (pode ser
                #      pago, e esperar seria pior);
                #   2. só para `rpm_excedido`, que é uma janela de tempo. `rpd`
                #      e `tpd` são quotas do dia: esperar não as repõe;
                #   3. no máximo `llm_espera_max_s` segundos, e o tempo de
                #      espera conta para o orçamento do pedido.
                espera = self._espera_vale_a_pena(provider, reason)
                if espera > 0:
                    chain.append(f"{provider}:espera({espera:.0f}s)")
                    log.info(
                        "Provider %s no limite; a aguardar %.0fs pela janela "
                        "(resposta real vale mais do que heurística imediata).",
                        provider, espera,
                    )
                    time.sleep(espera)
                    # Re-verificar: a janela pode não ter aberto o suficiente
                    # (relógio, ou outro pedido a competir).
                    allowed, reason = self.limiter.can_call(
                        provider,
                        rpm_limit=spec.rpm_limit,
                        rpd_limit=spec.rpd_limit,
                        tpd_limit=spec.tpd_limit,
                        estimated_tokens=estimated,
                    )
                if not allowed:
                    chain.append(f"{provider}:skip({reason})")
                    log.info("Provider %s ignorado: %s", provider, reason)
                    continue

            # Failover preventivo a 85% do limite: em vez de esperar o 429,
            # guarda o resto da quota para as tarefas críticas.
            #
            # MAS NÃO para os provedores sem chave: aí não há quota a guardar.
            #
            # Defeito medido no servidor publicado: a pollinations tem
            # `rpm_limit=1`. Uma chamada faz `requests_last_minute = 1`, e
            # `headroom` devolve 1/1 = 1,00 >= 0,85 — portanto a SEGUNDA
            # pergunta, feita segundos depois, era saltada com
            # `pollinations:skip(quota_100%)` e caía no heurístico. Usar o
            # provedor uma vez fazia o router concluir que estava esgotado.
            #
            # O limiar faz sentido para um recurso escasso com alternativa
            # paga: se a Groq dá 30/min e gastei 26, guardo os 4. Para um
            # provedor sem chave com 1/min não há nada a reservar — há uma
            # janela de tempo a esperar, e saltar para o heurístico perde a
            # única resposta real em troca de texto inventado. Quem decide é o
            # `can_call`, que sabe devolver «aguardar 45s».
            especulativo = provider not in self.SEM_CHAVE_URLS
            used = self.limiter.headroom(
                provider,
                rpm_limit=spec.rpm_limit,
                rpd_limit=spec.rpd_limit,
                tpd_limit=spec.tpd_limit,
            )
            if especulativo and used >= settings.llm_failover_threshold:
                chain.append(f"{provider}:skip(quota_{used:.0%})")
                log.info(
                    "Provider %s em %.0f%% da quota (limiar %.0f%%): a passar "
                    "para o seguinte.", provider, used * 100,
                    settings.llm_failover_threshold * 100,
                )
                continue

            chain.append(f"{provider}:try")
            try:
                if provider == "groq":
                    response = self._call_groq(request, prompt, system)
                elif provider == "gemini":
                    response = self._call_gemini(request, prompt, system)
                elif provider == "github_models":
                    response = self._call_github_models(request, prompt, system)
                elif provider == "openrouter":
                    response = self._call_openrouter(request, prompt, system)
                elif provider == "ollama":
                    response = self._call_ollama(request, prompt, system)
                elif provider in ("llm7", "pollinations"):
                    response = self._call_sem_chave(request, prompt, system, provider)
                elif provider == "local_gguf":
                    response = self._call_local_gguf(request, prompt, system)
                else:
                    continue
            except (ExternalServiceError, ConfigurationError) as exc:
                errors.append(f"{provider}: {exc.message if hasattr(exc, 'message') else exc}")
                chain.append(f"{provider}:error")
                log.warning("Provider %s falhou: %s", provider, exc)
                continue
            except Exception as exc:  # nunca deixar o ciclo cair por um provider
                errors.append(f"{provider}: {exc}")
                chain.append(f"{provider}:unexpected_error")
                log.exception("Erro inesperado no provider %s", provider)
                continue

            self.limiter.record(provider, response.usage.total_tokens, response.cost_usd)
            response.fallback_chain = chain
            self._gravar_cassette(request, prompt, system, response)
            self._publish(response, request)
            return response

        # ------------------------------------------------------- fallback local
        chain.append("local:used")
        text = (
            self.local_engine.fill_schema(prompt, request.json_schema)
            if request.json_mode
            else self.local_engine.generate(prompt, request.task)
        )
        rendered = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
        # O raciocínio do Qwen3 não é resposta. Sem isto o utilizador recebe
        # o bloco <think> inteiro antes da frase que pediu.
        rendered = self.limpar_raciocinio(rendered)
        usage = TokenUsage.from_texts(prompt, rendered)
        self.limiter.record("local", usage.total_tokens, 0.0)
        response = LLMResponse(
            text=rendered,
            provider="local",
            model="heuristic-v1",
            usage=usage,
            cost_usd=0.0,
            latency_ms=0,
            is_llm=False,
            fallback_chain=chain,
            error="; ".join(errors) if errors else None,
        )
        self._publish(response, request)
        return response

    def _gravar_cassette(
        self,
        request: LLMRequest,
        prompt: str,
        system: str,
        response: LLMResponse,
    ) -> None:
        """Grava a resposta no disco, se o modo o permitir.

        Porquê: a pollinations dá 1 resposta a cada 45 segundos por IP. Sem
        cache, a mesma pergunta feita duas vezes paga o limite duas vezes, e
        o segundo pedido cai no heurístico — que é exactamente o que se viu
        no servidor publicado: o mesmo pedido devolveu `provider=pollinations`
        numa chamada e `provider=local` na seguinte.

        Nunca sobrescreve (ver `llm_cassettes.gravar`): a primeira resposta é
        a verdadeira, e uma gravação que se reescreve não é um registo.

        Falhar aqui não pode partir a chamada: o cache é uma optimização, não
        um requisito.
        """
        if not llm_cassettes.deve_gravar():
            return
        if not response.is_llm:
            # O heurístico não se grava. Uma resposta do stub guardada como
            # se fosse de um modelo é a mentira que as cassettes existem para
            # impedir — e ficaria a responder para sempre.
            return
        try:
            llm_cassettes.gravar(
                {
                    "prompt": prompt,
                    "system": system,
                    "temperature": getattr(request, "temperature", None),
                    "max_tokens": getattr(request, "max_tokens", None),
                    "json_mode": getattr(request, "json_mode", False),
                },
                {
                    "text": response.text,
                    "provider": response.provider,
                    "model": response.model,
                    "usage": response.usage.to_dict(),
                    "latency_ms": response.latency_ms,
                    "fallback_chain": response.fallback_chain,
                    "error": response.error,
                    # Marca de origem: uma cassette de modelo real distingue-se
                    # de uma do stub para sempre.
                    "is_llm": True,
                },
            )
        except Exception as exc:  # disco cheio, permissões, o que for
            log.debug("não consegui gravar a cassette: %s", exc)

    def _publish(self, response: LLMResponse, request: LLMRequest) -> None:
        with self._lock:
            self._last_response = response
        if callable(self._trace_hook):
            try:
                self._trace_hook(response, request)
            except Exception as exc:
                log.debug("Hook de tracing falhou: %s", exc)

    # -------------------------------------------------------------- JSON helper
    def complete_json(
        self,
        request: LLMRequest,
        *,
        required_keys: Optional[Iterable[str]] = None,
    ) -> Tuple[Dict[str, Any], LLMResponse]:
        """Chama o roteador forçando JSON e valida as chaves obrigatórias.

        Se o modelo devolver texto inválido, tenta extrair o primeiro bloco
        ``{...}``; se ainda assim falhar, cai no motor local determinístico.
        """
        request.json_mode = True
        if required_keys and not (request.json_schema or {}).get("properties"):
            # Sem esquema explícito, derivamos um mínimo a partir das chaves
            # exigidas para que o preenchimento de emergência saiba o formato.
            request.json_schema = {
                "type": "object",
                "properties": {
                    key: {"type": "string"} for key in required_keys
                },
            }
        response = self.complete(request)
        parsed = _extract_json_object(response.text)
        if parsed is None and response.is_llm:
            log.warning("Resposta não-JSON de %s; a repetir em modo estrito.", response.provider)
            strict = LLMRequest(
                prompt=request.prompt + "\n\nResponde SÓ com JSON, sem markdown.",
                system=request.system,
                task=request.task,
                max_tokens=request.max_tokens,
                temperature=0.1,
                json_mode=True,
                json_schema=request.json_schema,
                untrusted_content=request.untrusted_content,
                untrusted_source=request.untrusted_source,
                agent_id=request.agent_id,
            )
            retry = self.complete(strict)
            parsed = _extract_json_object(retry.text)
            if parsed is not None:
                response = retry

        if parsed is None:
            parsed = self.local_engine.fill_schema(request.prompt, request.json_schema)
            response = LLMResponse(
                text=json.dumps(parsed, ensure_ascii=False),
                provider="local",
                model="heuristic-v1",
                usage=TokenUsage.from_texts(request.prompt, json.dumps(parsed)),
                is_llm=False,
                fallback_chain=response.fallback_chain + ["local:json_fallback"],
                error=response.error or "json_invalido_do_provider",
            )
            self._publish(response, request)

        missing = [
            key for key in (required_keys or []) if key not in parsed
        ]
        if missing:
            log.warning("Chaves JSON em falta (%s); preenchidas pelo motor local.", missing)
            filler = self.local_engine.fill_schema(request.prompt, request.json_schema)
            for key in missing:
                parsed[key] = filler.get(key)
        return parsed, response

    def last_response(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._last_response.to_dict() if self._last_response else None


def _extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    """Extrai o primeiro objecto JSON de um texto possivelmente com markdown.

    Trata também o bloco de raciocínio ``<think>…</think>`` dos modelos Qwen3:
    o raciocínio contém chavetas soltas (``{"idea": …}`` mencionado no texto
    do pensamento) e, sem o remover primeiro, o extractor apanha o JSON de
    exemplo escrito *dentro* do raciocínio em vez da resposta final.
    """
    if not text:
        return None
    sem_think = re.sub(r"<think\b[^>]*>.*?</think\s*>", "", text, flags=re.S | re.I)
    if sem_think.strip():
        # Há conteúdo depois do bloco de raciocínio: é esse que conta.
        text = sem_think
    # Caso contrário fica o texto original (o modelo não fechou o <think>, ou
    # não tinha nenhum). A versão anterior tinha aqui um ``text = text`` —
    # atribuição a si próprio, que o ruff apanhou. Não fazia nada e confundia
    # quem lia, sugerindo uma intenção que não existia.
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*", "", candidate)
        candidate = re.sub(r"\s*```$", "", candidate)
    try:
        data = json.loads(candidate)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    depth = 0
    start = -1
    for index, char in enumerate(candidate):
        if char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                fragment = candidate[start : index + 1]
                try:
                    data = json.loads(fragment)
                    if isinstance(data, dict):
                        return data
                except json.JSONDecodeError:
                    start = -1
                    depth = 0
    return None


# Instância partilhada
llm_router = LLMRouter()

__all__ = [
    "LLMRouter",
    "llm_router",
    "LLMRequest",
    "LLMResponse",
    "TokenUsage",
    "RateLimiter",
    "LocalHeuristicEngine",
    "estimate_tokens",
]
