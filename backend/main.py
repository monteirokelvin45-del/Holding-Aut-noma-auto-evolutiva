"""API da Automaton Holding Corp.

Serve o APK Android (REST + WebSocket), o bot Telegram (webhook) e o ciclo
autónomo (GitHub Actions). Todas as rotas de escrita exigem o header
``X-Automaton-Token`` quando ``API_ACCESS_TOKEN`` está definido; decisões
financeiras exigem ainda ``biometric_verified=true`` vindo do APK.

Execução:
    uvicorn backend.main:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import hashlib
import json
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import (
    Body,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from .config.settings import settings
from .core import agent_tools as guardas_ferramentas
from .core.approvals import approval_gate
from .core.clock import utcnow_iso
from .core.crew_bridge import agent_registry, cobertura_de_tools, crew_bridge
from .core.endereco_publico import endereco_publico, ip_e_privado
from .core.errors import (
    ApprovalRequired,
    AutomatonError,
    ConfigurationError,
    KillSwitchActive,
    NotFound,
    ValidationBlocked,
)
from .core.letreiro import letreiro
from .core.llm_router import LLMRequest, llm_router
from .core.llm_smoke import run_probe
from .core.logger import get_logger
from .core.mission_timeline import mission_timeline
from .core.observability_langfuse import (
    install_observability,
    llm_tracer,
    telegram_client,
)
from .core.runtime_bus import event_bus
from .core.security_guard import kill_switch, prompt_shield
from .core.shared_memory import shared_memory
from .core.vault_store import VAULT_FILES, vault
from .finance import cfo_tools
from .finance.cfo_treasury import cfo
from .finance.mpesa_c2b import (
    LivroDeEntradas,
    Recusado,
    assinatura_valida,
    conciliar_com_loja,
    validar_payload,
)
from .finance.payout_bridge import PayoutRequest, payout_bridge
from .finance.paypal_cobranca import paypal_cobranca
from .governance.accountant_auditor import accountant
from .governance.ceo_orchestrator import ceo
from .governance.hr_department import hr_department
from .governance.legal_compliance import legal_department
from .squads.ai_video_backends import genai_backends
from .squads.infoproducts_affiliate_squad import infoproducts_squad
from .squads.micro_saas_dev_squad import micro_saas_squad
from .squads.motion_renderer import motion_renderer
from .squads.research_backends import research_backends
from .squads.scout_hunter import scout_hunter
from .squads.video_factory_squad import video_factory
from .validation.demand_validator import demand_validator
from .validation.eval_judge import eval_judge

log = get_logger("api")

STARTED_AT = utcnow_iso()


# ==========================================================================
# Ciclo de vida
# ==========================================================================
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Arranque/paragem: liga o bus ao loop, observabilidade e Telegram."""
    loop = asyncio.get_running_loop()
    event_bus.bind_loop(loop)
    installed = install_observability(llm_router)
    log.info("Observabilidade instalada: %s", installed)

    if settings.telegram_bot_token and settings.telegram_allowed_chat_ids:
        _register_telegram_commands()
        if settings.telegram_polling_enabled:
            telegram_client.start_polling()

    if not _websocket_disponivel():
        log.error(
            "SEM WEBSOCKET: /ws/live vai responder 404 e a aba «Ao Vivo» do "
            "APK fica em pausa. Falta o pacote `websockets` — instale "
            "`uvicorn[standard]` (é o que o requirements.txt pede). Este "
            "erro não aparece no /health e passou despercebido uma vez."
        )

    log.warning(
        "Automaton Holding API online | env=%s | cap diário=$%.2f | kill=%s",
        settings.app_env,
        settings.daily_spend_cap_usd,
        kill_switch.status()["engaged"],
    )
    event_bus.publish(
        "system_started",
        agent="api",
        message="Backend da holding iniciado.",
        payload={"env": settings.app_env, "daily_cap_usd": settings.daily_spend_cap_usd},
    )
    # O letreiro anuncia o endereço em UDP broadcast para o APK se ligar sem
    # o utilizador escrever nada. Falhar aqui não impede o backend de servir.
    if settings.letreiro_activo:
        letreiro.iniciar()
    else:
        log.info("Letreiro UDP desligado (LETREIRO_ACTIVO=false)")
    # A timeline alimenta-se do bus. Carregar primeiro a última missão do
    # disco faz o APK abrir com histórico em vez de um ecrã vazio quando o
    # backend acabou de arrancar.
    # O endereço que este servidor anuncia. `LETREIRO_URL` (do túnel) ganha
    # ao IP de LAN: é o único alcançável de fora.
    _url_anunciada = (
        os.environ.get("LETREIRO_URL", "").strip()
        or os.environ.get("AUTOMATON_PUBLIC_URL", "").strip()
    )
    if not _url_anunciada:
        # Reutiliza a detecção que o letreiro já faz — duplicar lógica de
        # sockets dá duas respostas diferentes para a mesma pergunta.
        from .core.letreiro import ip_local as _ip_do_letreiro

        _ip = _ip_do_letreiro()
        if _ip and not ip_e_privado(_ip):
            _url_anunciada = f"http://{_ip}:{settings.port}"
    if _url_anunciada:
        endereco_publico.definir(_url_anunciada, origem="arranque")
    _gist = os.environ.get("ENDERECO_GIST_ID", "").strip()
    if _gist:
        threading.Thread(
            target=endereco_publico.publicar_no_gist,
            args=(_gist, os.environ.get("ENDERECO_GIST_TOKEN", "").strip(),
                  os.environ.get("ENDERECO_TOKEN_PUBLICO", "").strip()),
            daemon=True,
            name="publicar-endereco",
        ).start()
    if mission_timeline.carregar():
        log.info("Timeline: missão anterior recuperada (%s)", mission_timeline.mission_id)
    mission_timeline.ligar_ao_bus()

    try:
        yield
    finally:
        letreiro.parar()
        telegram_client.stop_polling()
        llm_tracer.flush()
        log.info("Backend encerrado.")


app = FastAPI(
    title="Automaton Holding Corp API",
    description=(
        "Holding e venture builder autónoma de IA. Capital inicial $0.00, "
        "supervisão humana por APK Android e Telegram."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

# CORS: quem consome esta API é o APK (não é um browser, não faz preflight) e
# os workflows. Não há página web a chamar o backend — foi verificado: o
# `docs/index.html` não tem uma única chamada `fetch`.
#
# Com consumidores que não são browsers, `allow_origins=["*"]` não dá acesso a
# ninguém que precise dele e dá a qualquer página aberta no telefone do
# Presidente a possibilidade de ler as respostas. Num serviço que aceita
# escritas autenticadas, o wildcard é mais largo do que aquilo que serve.
#
# Fechar não parte nada porque não há chamador de browser; e se um dia houver
# um painel, a lista vem de `CORS_ORIGINS` sem tocar neste código.
#
# `allow_methods` e `allow_headers` deixam de ser `*` pela mesma razão: os
# métodos e cabeçalhos realmente usados são estes, e uma lista concreta
# responde a um preflight em vez de o autorizar por omissão.
_CORS_PERMITIDO = settings.cors_origins or []
app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_PERMITIDO,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "X-Automaton-Token",
        "Content-Type",
        "Accept",
        "Authorization",
    ],
)


# ==========================================================================
# Kill switch (bloqueio global de operações)
# ==========================================================================
# Caminhos que continuam a funcionar com o sistema parado. Sem eles, seria
# impossível desligar o interruptor: o APK precisaria de chamar
# /kill-switch/release e era bloqueado pelo próprio bloqueio.
_KILL_SWITCH_EXEMPT_PREFIXES = (
    "/kill-switch",          # ler estado, accionar e libertar
    "/health",               # liveness: o APK precisa de saber o estado
    "/docs", "/redoc", "/openapi.json",
    "/ws/live",              # stream de eventos: é como o APK vê o bloqueio
    "/events",
    "/telegram/webhook",     # o comando /release chega por aqui
)
_KILL_SWITCH_EXEMPT_EXACT = {"/"}

_READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@app.middleware("http")
async def kill_switch_guard(request: Request, call_next):
    """Recusa **escritas** enquanto o kill switch estiver accionado.

    O interruptor já travava ciclos e os gastos dos agentes, mas as rotas de
    escrita da API (aprovações, saques, abates, ciclos) continuavam a aceitar
    pedidos com o sistema «morto» — o botão vermelho do APK não parava nada
    de facto. Devolve 423 Locked, com o motivo no corpo.

    Leituras continuam permitidas: o APK tem de conseguir ver o estado para
    mostrar ao Presidente porque é que nada acontece.
    """
    path = request.url.path
    method = request.method.upper()

    if method in _READ_ONLY_METHODS:
        return await call_next(request)
    if path in _KILL_SWITCH_EXEMPT_EXACT:
        return await call_next(request)
    if any(path == p or path.startswith(p + "/") for p in _KILL_SWITCH_EXEMPT_PREFIXES):
        return await call_next(request)
    try:
        kill_switch.ensure_operational(f"{method} {path}")
    except KillSwitchActive as exc:
        log.warning("Pedido recusado pelo kill switch: %s %s", method, path)
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())

    return await call_next(request)


# ==========================================================================
# Autenticação
# ==========================================================================
def impressao_do_token() -> str:
    """Impressão digital do token que este servidor exige. Nunca o token.

    Porque existe: em 2026-12-08 o APK mostrava «token do APK inválido» e não
    havia maneira de saber — de fora — QUAL dos lados estava errado. O token
    viaja em claro num ficheiro público (`ligacao.json`) para o telemóvel o
    poder ler; portanto a impressão pode viajar ao lado dele sem revelar mais
    nada. Com as duas impressões lado a lado, «os tokens coincidem?» passa a
    ser uma comparação, não uma suposição.

    Devolve string vazia quando não há token configurado (rotas de escrita
    abertas) — e nesse caso não há nada a comparar.
    """
    if not settings.api_access_token:
        return ""
    return hashlib.sha256(settings.api_access_token.encode("utf-8")).hexdigest()[:12]


# Tokens revogados. Uma rotação de token só é real se o antigo passar a ser
# recusado — caso contrário ficam dois válidos e a rotação não aconteceu.
#
# `apk-token-publico` esteve publicado em `ligacao.json`, que é um ficheiro
# público: qualquer pessoa que o tenha lido tem este token. Enquanto ele servir,
# «o servidor está autenticado» é falso. Entra aqui por NOME, e não por
# impressão: a lista é pública como este código, e o que é público não é
# segredo — o segredo é deixar de o aceitar.
TOKENS_REVOGADOS = frozenset({"apk-token-publico"})


def token_esta_revogado(token: Optional[str]) -> bool:
    """O token é um dos que já não valem? Comparação de igualdade simples.

    Não há aqui `compare_digest` porque não é um segredo por comparar: é uma
    lista pública de nomes já queimados. Fazer disto uma comparação em tempo
    constante não esconde nada a quem lê o código.
    """
    return bool(token) and token in TOKENS_REVOGADOS


def require_token(x_automaton_token: Optional[str] = Header(default=None)) -> None:
    """Valida o token do APK quando configurado (fail-open só em dev)."""
    expected = settings.api_access_token
    if not expected:
        # Em produção, «sem token» NÃO pode significar «tudo aberto».
        #
        # Era o que acontecia: sem API_ACCESS_TOKEN o `if` avisava no log e
        # fazia `return`, ou seja, deixava passar todas as escritas. Um serviço
        # do Render criado a partir do render.yaml sem preencher o segredo
        # (ele vem com `sync: false`) ficava a aceitar POSTs de qualquer pessoa
        # que soubesse o URL — e o único sinal era um `WARNING` num log que
        # ninguém lê.
        #
        # Medido: https://holding-aut-noma-auto-evolutiva.onrender.com devolvia
        # `/health` com `token_exigido: ""` e `/auth/verificar` com HTTP 200
        # SEM token (runs 48795011958, 48795265297).
        #
        # Agora é 503: não é «proibido» (o token pode estar certo) nem «ok» (não
        # está configurado). É «não configurado» — e o cliente sabe que tem de
        # falar com quem administra, em vez de assumir que o token dele é que
        # está mal.
        if settings.is_production:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Servidor sem API_ACCESS_TOKEN configurado: as rotas de "
                    "escrita estão desligadas por segurança. Preencher a "
                    "variável API_ACCESS_TOKEN no serviço."
                ),
            )
        # Fora de produção mantém-se aberto: um ambiente local sem token é
        # deliberado, e obrigar a configurá-lo tornaria os testes uma dança.
        return
    # A revogação vem PRIMEIRO. Se viesse depois do `!= expected`, um token
    # revogado daria «inválido ou ausente» — verdadeiro mas inútil: manda
    # procurar um token que está certo, quando o problema é que foi queimado.
    # O erro tem de dizer o que fazer.
    #
    # E isto vale mesmo quando o servidor está configurado com o token antigo:
    # um deploy com a variável velha repunha o problema em silêncio, e é este
    # caminho que o impede.
    if token_esta_revogado(x_automaton_token):
        raise HTTPException(
            status_code=401,
            detail="Token revogado. Usar o token publicado em ligacao.json.",
        )
    if not x_automaton_token or x_automaton_token != expected:
        raise HTTPException(status_code=401, detail="Token do APK inválido ou ausente.")


def require_biometric(authorized: bool) -> None:
    if not authorized:
        raise ApprovalRequired(
            "Verificação biométrica obrigatória para esta operação.",
            details={"hint": "Confirmar no APK com impressão digital."},
        )


# ==========================================================================
# Mapeamento de erros
# ==========================================================================
@app.exception_handler(AutomatonError)
async def automaton_error_handler(request: Request, exc: AutomatonError) -> JSONResponse:
    log.warning("Erro de negócio em %s: %s (%s)", request.url.path, exc.message, exc.code)
    return JSONResponse(status_code=exc.http_status, content=exc.to_dict())


@app.exception_handler(ValueError)
async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={"error": "INVALID_INPUT", "message": str(exc), "details": {}},
    )


# ==========================================================================
# Modelos de pedido
# ==========================================================================
class DecideRequest(BaseModel):
    approve: bool
    biometric_verified: bool = False
    note: str = Field(default="", max_length=600)


class KillRequest(BaseModel):
    reason: str = Field(default="paragem de emergência", max_length=400)


class SpendRequest(BaseModel):
    amount_usd: float = Field(gt=0)
    agent_id: str = Field(default="ceo", max_length=80)
    purpose: str = Field(max_length=300)
    approval_id: Optional[str] = None


class PayoutRequestBody(BaseModel):
    amount_usd: float = Field(gt=0)
    channel: str = Field(pattern="^(mpesa|emola|paypal|wise)$")
    approval_id: str
    destination: str = ""
    note: str = ""
    currency_target: str = "MZN"


class PayoutReserveRequest(BaseModel):
    amount_usd: float = Field(gt=0)
    channel: str = Field(pattern="^(mpesa|emola|paypal|wise)$")
    destination: str = ""
    reason: str = ""


class CobrancaRequest(BaseModel):
    """Pedido de cobrança internacional (PayPal)."""

    valor_usd: float = Field(gt=0)
    descricao: str = Field(min_length=3, max_length=127)
    reference_id: str = Field(default="", max_length=60)
    moeda: str = Field(default="USD", max_length=3)


class CapturaRequest(BaseModel):
    order_id: str = Field(min_length=3, max_length=64)
    # Registar a receita no cofre é uma decisão, não um efeito automático:
    # uma captura pode ser feita só para confirmar o estado.
    registar_receita: bool = True
    squad: str = Field(default="unknown", max_length=80)


class RevenueRequest(BaseModel):
    amount_usd: float = Field(gt=0)
    source: str = Field(max_length=80)
    squad: str = Field(default="unknown", max_length=80)
    description: str = ""
    currency: str = "USD"
    external_ref: str = ""


class ActivityRequest(BaseModel):
    views: int = Field(default=0, ge=0)
    clicks: int = Field(default=0, ge=0)
    conversions: int = Field(default=0, ge=0)
    revenue_usd: float = Field(default=0.0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0)
    notes: str = ""


class SmokeTestRequest(BaseModel):
    idea: str = Field(min_length=8, max_length=600)
    niche: str = ""
    squad_type: str = "generic"
    hypothesis: str = ""
    cta: str = "Quero entrar na lista VIP"
    price_anchor_usd: float = Field(default=0.0, ge=0)
    min_clicks: Optional[int] = None
    min_conversion_rate: Optional[float] = None
    window_days: Optional[int] = None


class SmokeEventRequest(BaseModel):
    event: str = "click"
    source: str = "direct"
    value_usd: float = 0.0
    count: int = Field(default=1, ge=1, le=10000)


class CycleRequest(BaseModel):
    force_scan: bool = False
    produce: bool = True


class VideoRequest(BaseModel):
    idea: str
    niche: str = ""
    smoke_test_id: str
    duration_target: int = 40
    language: str = "pt"


class InfoproductRequest(BaseModel):
    idea: str
    niche: str = ""
    smoke_test_id: str
    product_type: str = "ebook"
    price_usd: float = 12.0


class MicroSaasRequest(BaseModel):
    idea: str
    niche: str = ""
    smoke_test_id: str
    price_usd: float = 9.0
    allow_code_execution: bool = False


class CrewTaskRequest(BaseModel):
    task_id: str = Field(min_length=3, max_length=80)
    inputs: Dict[str, Any] = Field(default_factory=dict)
    require_json: bool = False


class CrewPipelineRequest(BaseModel):
    task_ids: Optional[List[str]] = None
    inputs: Dict[str, Any] = Field(default_factory=dict)


class JudgeRequest(BaseModel):
    content: str
    content_type: str = "copy"
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ChatRequest(BaseModel):
    prompt: str
    task: str = "general"
    json_mode: bool = False


class FxRequest(BaseModel):
    usd_mzn: float = Field(gt=0)


class SquadKillRequest(BaseModel):
    cause: str = Field(min_length=4, max_length=600)
    biometric_verified: bool = False


@app.get("/auth/verificar", tags=["sistema"], dependencies=[Depends(require_token)])
def verificar_credenciais() -> Dict[str, Any]:
    """Diz se o token apresentado é aceite. **Não faz mais nada.**

    Existe para que o APK e as sondas possam provar a credencial sem correr
    um ciclo, accionar o kill switch ou enfileirar trabalho. Antes desta rota
    a única forma de testar a autenticação era pedir uma operação real — e a
    sonda de 2026-12-08 provou o token criando o ciclo
    `cyc_20261208T101159` e engatilhando a paragem de emergência.

    A regra que fica: **uma verificação de credencial tem de ser um efeito
    nenhum**. Se provar o token exige executar a acção, a verificação passa a
    ser parte do problema.

    Não devolve o token nem a impressão: o `/health` já publica a impressão
    (é pública, serve para comparar) e esta rota só confirma o que dela se
    deduziu. Estar autenticado é a resposta.
    """
    return {
        "ok": True,
        "autenticado": True,
        "token_impressao": impressao_do_token(),
        "nota": "verificação sem efeitos: nenhum ciclo, nenhuma alteração de estado",
    }


# ==========================================================================
# Saúde e estado
# ==========================================================================
@app.get("/health", tags=["sistema"])
def health() -> Dict[str, Any]:
    """Estado técnico (sem segredos) — usado pela monitorização e pelo APK."""
    return {
        "status": "ok",
        "service": "automaton-holding-api",
        "version": "1.0.0",
        "env": settings.app_env,
        # Sem isto, um `uvicorn` instalado sem `websockets` dá 404 no
        # /ws/live e a aba «Ao Vivo» do APK mostra um erro que parece de
        # rede. Um campo no /health torna o problema visível em 2 segundos.
        "websocket_disponivel": _websocket_disponivel(),
        # Onde este servidor está alcançável. É o que permite ao telemóvel
        # descobrir o endereço sem ninguém o escrever: basta que já saiba um
        # endereço qualquer (o do build, o último bom) para aprender o resto.
        **endereco_publico.estado(),
        # Impressão (não o valor) do token que este servidor exige, para que
        # a app e as sondas possam PROVAR se o token que têm é o certo em vez
        # de descobrirem num 401. Vazio = escrita sem token configurado.
        "token_exigido": impressao_do_token(),
        "started_at": STARTED_AT,
        "now": utcnow_iso(),
        # Qual COMMIT está a correr. Sem isto, provar que uma correcção
        # chegou a produção obrigava a inferi-la do horário do deploy — e um
        # servidor que já estava no ar continua a servir o código antigo sem
        # nada o dizer. Já aconteceu nesta sessão: li `/governance/hr` de um
        # processo arrancado antes do commit e quase tomei o valor velho por
        # prova de que a correcção falhou.
        #
        # Vem do ambiente do CI (`GITHUB_SHA`); vazio quando corre local.
        "commit": os.environ.get("GITHUB_SHA", "")[:12],
        "kill_switch": kill_switch.status(),
        "vault": vault.health(),
        "integrations": settings.configured_secrets(),
        "budget": {
            "daily_cap_usd": settings.daily_spend_cap_usd,
            "per_agent_cap_usd": settings.per_agent_daily_cap_usd,
            "approval_threshold_usd": settings.approval_threshold_usd,
        },
        "llm": {
            provider: {
                "configured": data["configured"],
                "available": data["available"],
                "reason": data["reason"],
                "requests_today": data["usage"]["requests_today"],
            }
            for provider, data in llm_router.status()["providers"].items()
        },
        "websocket_clients": event_bus.subscriber_count(),
        "telegram": {
            "enabled": telegram_client.enabled,
            "allowed_chats": len(telegram_client.allowed),
        },
        "cloud": _estado_cloud(),
    }


def _websocket_disponivel() -> bool:
    """O servidor consegue aceitar /ws/live?

    Isto quase passou despercebido: `uvicorn` sem `[standard]` (ou sem o
    pacote `websockets`) responde **404** ao `/ws/live` — não 500, não um
    erro claro. O APK mostra «stream em pausa» e o utilizador pensa que é a
    rede. Medido: 19/20 passos do `device_sim.py` passavam e o único que
    falhava era este, com `HTTP 404`.

    Com `uvicorn[standard]==0.34.0` (que é o que o requirements.txt pede)
    vem o `websockets` e o stream funciona: 20/20.
    """
    try:
        import websockets  # noqa: F401
    except ImportError:
        try:
            import wsproto  # noqa: F401
        except ImportError:
            return False
    return True


@app.get("/letreiro", tags=["sistema"])
def letreiro_estado() -> Dict[str, Any]:
    """O backend anuncia-se na rede? Com que endereço?

    Serve para responder em dois segundos à pergunta «porque é que o APK
    não encontra o servidor?». Se `activo=false`, o APK tem de ser
    configurado à mão.
    """
    from .core.letreiro import url_anunciado

    return {**letreiro.estado(), "url_detectada": url_anunciado()}


def _fila_de_trabalho():
    """A fila persistente, no cofre do produto (nunca na raiz do repo).

    Import tardio: ``backend.cloud`` puxa o cofre, que puxa configuração, e um
    import no topo de ``main.py`` criaria mais um ciclo.
    """
    from .cloud.fila_persistente import FilaPersistente

    return FilaPersistente(Path(settings.vault_path) / "cloud" / "fila_trabalho.json")


@app.get("/ia/fila", tags=["sistema"])
def estado_da_fila() -> Dict[str, Any]:
    """Trabalho por fazer, e quanto dele está à espera de um modelo.

    É o número que distingue «o sistema está bem» de «o sistema não está a
    fazer nada». Sem isto, uma holding parada parece uma holding saudável: o
    ``/system/status`` dizia «ok», o widget dizia «US$ 0,00», e ninguém sabia
    que havia trabalho acumulado à espera de uma IA que não existe.

    Sem ficheiro de fila devolve zeros honestos — não um 404 nem um erro.
    """
    try:
        fila = _fila_de_trabalho()
        resumo = fila.resumo()
        adiados = [
            {"id": t.id, "tipo": t.tipo, "motivo": t.motivo, "tentativas": t.tentativas}
            for t in fila.todos()
            if t.estado == "adiado"
        ][:10]
        return {**resumo, "exemplos_adiados": adiados}
    except Exception as exc:  # pragma: no cover - ficheiro ilegível, disco cheio
        return {
            "total": 0,
            "por_fazer": 0,
            "por_estado": {},
            "adiados_por_falta_de_llm": 0,
            "exemplos_adiados": [],
            "erro": f"{type(exc).__name__}: {exc}",
        }


#: Último relatório do vigia das AIs, por processo. A sonda toca na rede: não
#: pode correr a cada pedido do APK. Corre no CI (workflow ``vigia_ia.yml``) e
#: por pedido explícito; aqui só se guarda o que já se sabe.
_ultimo_relatorio_ia: Optional[Dict[str, Any]] = None


@app.get("/ia/vigia", tags=["sistema"])
def estado_das_ias(sondar: bool = False) -> Dict[str, Any]:
    """As AIs estão vivas? Resposta honesta, com a data em que foi medida.

    Sem ``?sondar=true`` devolve o que se sabe — e se nunca se soube, diz
    ``nao_sondado`` em vez de inventar um «pronto». Foi esse o defeito: o
    ``/system/status`` anunciava cinco provedores «pronto» que ninguém tinha
    testado, e a única coisa viva era a heurística local.

    Com ``?sondar=true`` faz uma pergunta de controlo aos provedores sem chave.
    Demora alguns segundos (inclui os timeouts dos que estão mortos) e gasta um
    pedido do limite de cada provedor — por isso é explícito e não automático.
    """
    global _ultimo_relatorio_ia

    if sondar:
        from .core.llm_vigia import sondar_provedores

        relatorio = sondar_provedores().to_dict()
        relatorio["fonte"] = "sonda_agora"
        _ultimo_relatorio_ia = relatorio
        return relatorio

    if _ultimo_relatorio_ia is not None:
        return {**_ultimo_relatorio_ia, "fonte": "memoria_do_processo"}

    return {
        "quando": None,
        "veredicto": "nao_sondado",
        "nota": (
            "Nenhuma sonda correu neste processo. O estado real dos provedores "
            "sem chave está em estado-ia/relatorio.json (escrito pelo CI a cada "
            "6 horas). Pedir /ia/vigia?sondar=true força uma sonda agora."
        ),
        "sondas": [],
        "fonte": "nunca_sondado",
    }


@app.get("/api/brain/status", tags=["sistema"])
def brain_status() -> Dict[str, Any]:
    """Estado do cérebro resiliente (Fase 1 do BLUEPRINT_V2).

    Devolve, por provedor, ``healthy``/``degraded``/``down`` com latência
    e taxa de sucesso das últimas 24 h, mais a ordem de roteamento
    (``fast`` vs ``reasoning``). Não toca na rede: lê o circuit-breaker
    e o registo de chamadas em memória/disco.

    Pública como ``/health`` e ``/ia/vigia`` (não contém segredos; o APK
    precisa de a ler para o painel «Motor de IA»). Enviar
    ``X-Automaton-Token`` também funciona — é ignorado, não exigido.
    """
    from .brain.router import get_brain_router

    return get_brain_router().status()


@app.post("/api/brain/sondar", tags=["sistema"], dependencies=[Depends(require_token)])
def brain_sondar() -> Dict[str, Any]:
    """Sonda ACTIVA dos provedores: toca na rede e diz quem responde agora.

    Porque existe, e porque não bastava o `/api/brain/status`: aquele lê o
    circuit-breaker e o registo de chamadas, ou seja, **o que aconteceu**, não
    o que está a acontecer. Um servidor acabado de acordar tem todos os
    provedores «healthy» porque nunca falharam — e nenhum deles alguma vez foi
    contactado. «Provedores vivos» era, com o status sozinho, uma afirmação que
    ninguém podia provar.

    Aqui chama-se `probe_all()`, que faz um pedido real a cada provedor
    configurado (é o que o cron da Fase 4 usa). É POST porque tem efeitos — gasta
    quota e mexe no estado do circuito — e porque um GET que gasta quota seria
    indexável e repetível por engano.

    Exige token: quem pode gastar a quota não pode ser qualquer um.
    """
    from .brain.router import get_brain_router

    router = get_brain_router()
    sondas = router.probe_all()
    vivos = [s for s in sondas if s.get("state") == "healthy"]
    return {
        "sondado_em": datetime.datetime.now(datetime.UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "total": len(sondas),
        "vivos": len(vivos),
        # `nenhum_vivo` é o critério que interessa ao smoke: um servidor sem
        # nenhum provedor a responder está de pé e não serve para nada.
        "nenhum_vivo": len(vivos) == 0,
        "provedores": sondas,
    }


def _estado_cloud() -> Dict[str, Any]:
    """Estado da Automaton Cloud, dito com verdade mesmo quando está em baixo.

    Três estados possíveis, e o ``/system/status`` distingue-os:

    * ``montada``   — o router está incluído e responde;
    * ``falhou``    — tentou montar e não conseguiu (motivo em ``erro``);
    * ``ausente``   — a cloud não faz parte desta instalação.

    A distinção importa: ``falhou`` é uma avaria a corrigir, ``ausente`` é uma
    escolha. Antes disto, uma cloud que não arrancava era indistinguível de uma
    cloud que não existia — e ficámos com um servidor sem cloud sem ninguém dar
    por isso.
    """
    runtime = getattr(app.state, "runtime", None)
    erro = getattr(app.state, "cloud_erro_arranque", None)

    if runtime is None:
        return {
            "estado": "falhou" if erro else "ausente",
            "erro": erro,
            "subsistemas": [],
        }

    try:
        # Os nomes públicos do runtime são os atributos, não os módulos:
        # ``grid`` vem de compute_grid, ``vault`` de storage_vault, etc.
        # A primeira versão deste código comparava com os nomes dos módulos e
        # publicava uma lista vazia — parece igual e não é.
        modulos = {
            "compute_grid": "grid",
            "storage_vault": "vault",
            "cost_guard": "costs",
            "health_monitor": "health",
            "workflow_engine": "workflows",
        }
        presentes = [nome for nome, attr in modulos.items() if getattr(runtime, attr, None) is not None]
        return {
            "estado": "montada",
            "erro": None,
            "subsistemas": presentes,
            "governanca": runtime.governance.to_dict(),
            "custos": runtime.costs.status(),
        }
    except Exception as exc:  # pragma: no cover - runtime meio construído
        return {"estado": "falhou", "erro": f"{type(exc).__name__}: {exc}", "subsistemas": []}


@app.get("/system/status", tags=["sistema"])
def system_status() -> Dict[str, Any]:
    """Dashboard consolidado (topo do APK)."""
    return ceo.status_snapshot()


@app.get("/system/config", tags=["sistema"])
def system_config() -> Dict[str, Any]:
    """Configuração pública (sem segredos) para o APK ajustar a UI."""
    return {
        **settings.safe_summary(),
        "thresholds": {
            "eval_min_score": settings.eval_min_score,
            "smoke_min_clicks": settings.smoke_min_clicks,
            "smoke_min_conversion_rate": settings.smoke_min_conversion_rate,
            "smoke_window_days": [settings.smoke_min_days, settings.smoke_max_days],
            "video": {
                "width": settings.video_target_width,
                "height": settings.video_target_height,
                "fps": settings.video_target_fps,
                "max_seconds": settings.video_max_duration_seconds,
            },
        },
        "server_now": utcnow_iso(),
    }


# ==========================================================================
# Kill switch
# ==========================================================================
@app.post("/kill-switch/engage", tags=["segurança"], dependencies=[Depends(require_token)])
def engage_kill_switch(payload: KillRequest) -> Dict[str, Any]:
    """Paragem de emergência (< 1s): congela agentes, ciclos e gastos."""
    state = kill_switch.engage(payload.reason, actor="president_apk")
    event_bus.publish(
        "kill_switch",
        agent="security",
        message=f"KILL SWITCH ACCIONADO: {payload.reason}",
        level="critical",
        payload=state,
    )
    return {"ok": True, "state": state}


@app.post("/kill-switch/release", tags=["segurança"], dependencies=[Depends(require_token)])
def release_kill_switch() -> Dict[str, Any]:
    state = kill_switch.release(actor="president_apk")
    event_bus.publish(
        "kill_switch_released",
        agent="security",
        message="Kill switch libertado: operações retomadas.",
        payload=state,
    )
    return {"ok": True, "state": state}


@app.get("/kill-switch", tags=["segurança"])
def kill_switch_status() -> Dict[str, Any]:
    return kill_switch.status()


# ==========================================================================
# Aprovações
# ==========================================================================
@app.get("/approvals", tags=["aprovações"])
def list_approvals(
    status: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
) -> Dict[str, Any]:
    return {
        "items": approval_gate.list_items(status=status, kind=kind, limit=limit),
        "deck": approval_gate.pending_batches(),
    }


@app.post("/devices", tags=["notificações"], dependencies=[Depends(require_token)])
def register_device(token: str = Body(..., embed=True)) -> Dict[str, Any]:
    """Guarda o token FCM de um telefone (ponto 5b do acréscimo).

    O token é a única forma de o backend acordar *aquele* telefone. Fica no
    cofre, não em memória: um reinício do servidor não pode obrigar o
    Presidente a reabrir a app para voltar a receber decisões.

    Não valida o formato do token — o formato é do Google e muda. O que se
    garante é que não fica vazio e que o registo é idempotente: o mesmo
    telefone a registar-se duas vezes é uma linha, não duas.
    """
    limpo = (token or "").strip()
    if len(limpo) < 20:
        raise HTTPException(status_code=400, detail="Token FCM inválido ou vazio.")

    with vault.transaction("devices.json") as dados:
        tokens = [t for t in dados.get("tokens", []) if t != limpo]
        tokens.append(limpo)
        # Limite: tokens acumulam com reinstalações. Os antigos deixam de
        # funcionar mas ficam no ficheiro para sempre se não houver corte.
        dados["tokens"] = tokens[-10:]
        dados["atualizado_em"] = utcnow_iso()

    return {"ok": True, "dispositivos": len(tokens[-10:])}


@app.post("/approvals", tags=["aprovações"], dependencies=[Depends(require_token)])
def create_approval(
    title: str = Body(..., embed=True),
    kind: str = Body(default="custom", embed=True),
    amount_usd: float = Body(default=0.0, embed=True),
    reason: str = Body(default="", embed=True),
    metadata: Dict[str, Any] = Body(default_factory=dict, embed=True),
) -> Dict[str, Any]:
    approval_id = approval_gate.request(
        title=title,
        kind=kind,
        amount_usd=amount_usd,
        reason=reason,
        requested_by="president_apk",
        metadata=metadata,
    )
    return {"ok": True, "approval_id": approval_id}


@app.post("/approvals/{approval_id}/decide", tags=["aprovações"],
          dependencies=[Depends(require_token)])
def decide_approval(approval_id: str, payload: DecideRequest) -> Dict[str, Any]:
    """Aprova/veta com biometria. Executa automaticamente se aprovado."""
    updated = approval_gate.decide(
        approval_id,
        approve=payload.approve,
        decided_by="president_apk",
        biometric_verified=payload.biometric_verified,
        note=payload.note,
        require_biometric=True,
    )
    execution: Optional[Dict[str, Any]] = None
    if payload.approve:
        execution = ceo.execute_approved(approval_id)
    return {"ok": True, "item": updated, "execution": execution}


@app.get("/approvals/{approval_id}", tags=["aprovações"])
def get_approval(approval_id: str) -> Dict[str, Any]:
    return approval_gate.get(approval_id).to_dict()


# ==========================================================================
# Tesouraria
# ==========================================================================
@app.get("/paypal", tags=["cobranca"])
def paypal_estado() -> Dict[str, Any]:
    """Estado honesto do PayPal: o que funciona e o que não está resolvido."""
    return paypal_cobranca.diagnostico()


@app.get("/paypal/ferramentas", tags=["cobranca"])
def paypal_ferramentas() -> Dict[str, Any]:
    """As operações que o toolkit oficial da PayPal expõe a agentes de IA."""
    ferramentas = paypal_cobranca.ferramentas_do_agente()
    return {
        "total": len(ferramentas),
        "ferramentas": ferramentas,
        "nota": (
            "Lidas do pacote paypal-agent-toolkit em tempo de execução."
            if ferramentas
            else "toolkit não instalado (pip install paypal-agent-toolkit)"
        ),
    }


@app.post("/paypal/cobrancas", tags=["cobranca"],
          dependencies=[Depends(require_token)])
def criar_cobranca(payload: CobrancaRequest) -> Dict[str, Any]:
    """Cria um pedido de cobrança. Sem credenciais devolve dry-run."""
    cobranca = paypal_cobranca.criar_cobranca(
        valor_usd=payload.valor_usd,
        descricao=payload.descricao,
        reference_id=payload.reference_id,
        moeda=payload.moeda,
    )
    return {"ok": cobranca.ok, **cobranca.to_dict()}


@app.post("/paypal/capturar", tags=["cobranca"],
          dependencies=[Depends(require_token)])
def capturar_cobranca(payload: CapturaRequest) -> Dict[str, Any]:
    """Captura um pedido aprovado e, se for o caso, registra a receita.

    A receita só entra no cofre com estado COMPLETED. «Aprovado» não é
    «pago», e tratá-los como iguais é como se contabiliza dinheiro que
    nunca chegou.
    """
    resultado = paypal_cobranca.capturar(payload.order_id)
    registo = None
    if resultado.get("capturado") and payload.registar_receita:
        valor = float(resultado.get("amount_usd") or 0)
        if valor <= 0:
            # Não inventar um montante. Entrar no cofre com o valor errado
            # é pior do que não entrar: estraga a divisão por fase em
            # silêncio e ninguém descobre até ao fecho do mês.
            raise ValidationBlocked(
                f"PayPal capturou {payload.order_id} mas não devolveu o "
                "montante. Registe a receita manualmente em /treasury/revenue "
                "com o valor real."
            )
        divisao = cfo.record_revenue(
            valor,
            source="paypal",
            squad=payload.squad,
            description=f"Receita PayPal {payload.order_id}",
            external_ref=payload.order_id,
        )
        registo = divisao.to_dict()
    return {"ok": resultado.get("ok", False), **resultado, "receita_registada": registo}


@app.get("/treasury", tags=["tesouraria"])
def treasury() -> Dict[str, Any]:
    return {
        "snapshot": cfo.snapshot(),
        "channels": payout_bridge.channels_status(),
        "payouts": list(reversed(cfo.ledger().get("payouts", [])))[:30],
        "audit": cfo.audit(),
    }


@app.get("/treasury/ledger", tags=["tesouraria"])
def treasury_ledger(
    limit: int = Query(default=100, ge=1, le=500),
    entry_type: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    return {
        "entries": cfo.ledger_history(limit=limit, entry_type=entry_type),
        "history_by_month": cfo.monthly_revenue_by_month(),
        "fx": cfo.ledger().get("fx", {}),
    }


@app.post("/treasury/revenue", tags=["tesouraria"], dependencies=[Depends(require_token)])
def record_revenue(payload: RevenueRequest) -> Dict[str, Any]:
    split = cfo.record_revenue(
        payload.amount_usd,
        source=payload.source,
        squad=payload.squad,
        description=payload.description,
        currency=payload.currency,
        external_ref=payload.external_ref,
    )
    return {"ok": True, "split": split.to_dict(), "snapshot": cfo.snapshot()}


@app.post("/treasury/spend", tags=["tesouraria"], dependencies=[Depends(require_token)])
def record_spend(payload: SpendRequest) -> Dict[str, Any]:
    result = cfo.spend(
        payload.amount_usd,
        agent_id=payload.agent_id,
        purpose=payload.purpose,
        approved_by="president_apk" if payload.approval_id else None,
        approval_id=payload.approval_id,
    )
    return {"ok": True, **result}


@app.post("/treasury/payouts", tags=["tesouraria"], dependencies=[Depends(require_token)])
def request_payout(payload: PayoutRequestBody) -> Dict[str, Any]:
    result = payout_bridge.request_payout(
        PayoutRequest(
            amount_usd=payload.amount_usd,
            channel=payload.channel,
            approval_id=payload.approval_id,
            destination=payload.destination,
            note=payload.note,
            currency_target=payload.currency_target,
        )
    )
    return {"ok": result.ok, "result": result.to_dict()}


@app.post("/treasury/payouts/reserve", tags=["tesouraria"],
          dependencies=[Depends(require_token)])
def reserve_payout(payload: PayoutReserveRequest) -> Dict[str, Any]:
    """Cria o pedido de aprovação de saque (passo 1 do fluxo de 2 passos)."""
    quote = payout_bridge.quote(payload.amount_usd)
    approval_id = approval_gate.request(
        title=f"Saque {payload.channel.upper()} de ${payload.amount_usd:.2f}",
        kind="payout",
        amount_usd=payload.amount_usd,
        reason=payload.reason or "Saque de lucros do Presidente",
        requested_by="president_apk",
        metadata={
            "channel": payload.channel,
            "destination": payload.destination,
            "amount_mzn": quote["mzn"],
        },
    )
    return {
        "ok": True,
        "approval_id": approval_id,
        "quote": quote,
        "next_step": "Aprovar no APK com biometria e chamar POST /treasury/payouts.",
    }


# ==========================================================================
# Entradas de dinheiro por M-Pesa (C2B) — o lado que faltava
# ==========================================================================
# O `payout_bridge` só sabia ENVIAR dinheiro (B2C). Uma venda da loja era um
# comprador a declarar um código de transacção, que alguém confirmava à mão no
# extracto. Este webhook fecha o ciclo: a operadora confirma a entrada e o
# pagamento fica registado com o valor e o número reais.
#
# Porque não o leitor de SMS no APK: o APK é assinado com a chave de debug
# (docs/chave_de_debug.md), que é pública — qualquer pessoa pode assinar um
# APK que se declara nosso. Um app forjável a libertar produtos a partir de um
# SMS que ele próprio pode forjar é uma máquina de dar produtos de graça. A
# assinatura vem da operadora, por HMAC, e não do telefone.
#
# Ver backend/finance/mpesa_c2b.py para o porquê de cada validação.

def _livro_de_entradas() -> "LivroDeEntradas":
    return LivroDeEntradas(settings.vault_path / "mpesa_entradas.json")


@app.post("/webhooks/mpesa", tags=["pagamentos"])
async def webhook_mpesa(request: Request) -> JSONResponse:
    """Recebe a confirmação de pagamento C2B da Vodacom.

    Autenticação: corpo + HMAC-SHA256 em `X-Mpesa-Signature`, com o segredo
    `MPESA_C2B_SECRET`. Sem segredo configurado, **recusa tudo** (503): um
    webhook aberto é uma forma de encher a Mesa de Aprovações com vendas que
    não existiram, e de convencer alguém a aprovar uma delas.

    Idempotente por `TransactionReference`: a Vodacom repete o webhook quando
    a resposta não chega em tempo, e sem isto o comprador aparecia três vezes
    na Mesa com a mesma compra.
    """
    segredo = settings.mpesa_c2b_secret
    if not segredo:
        log.warning("webhook M-Pesa chamado sem MPESA_C2B_SECRET configurado; a recusar")
        raise HTTPException(
            status_code=503,
            detail=(
                "Confirmação de pagamentos desligada: MPESA_C2B_SECRET não está "
                "configurado. Definir o segredo para aceitar entradas."
            ),
        )

    corpo = await request.body()
    assinatura = request.headers.get("X-Mpesa-Signature", "")
    if not assinatura_valida(corpo, segredo, assinatura):
        log.warning("webhook M-Pesa com assinatura inválida de %s", request.client)
        raise HTTPException(status_code=401, detail="Assinatura do webhook inválida.")

    try:
        dados = json.loads(corpo or b"{}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Corpo não é JSON.") from None
    if not isinstance(dados, dict):
        raise HTTPException(status_code=400, detail="Corpo não é um objecto JSON.")

    try:
        pagamento = validar_payload(dados)
    except Recusado as recusa:
        # 400 e não 500: o payload está mal, não somos nós. A Vodacom repete
        # em erro de servidor, e repetir um payload inválido não o torna bom.
        raise HTTPException(status_code=recusa.status, detail=recusa.motivo) from None

    livro = _livro_de_entradas()
    anterior = livro.procurar(pagamento.codigo_transacao)

    # Tentar ligar o pagamento a um produto da loja. Devolver None é aceitável:
    # fica no livro e aparece na Mesa para o dono decidir. O dinheiro não
    # desaparece por não sabermos o que era.
    produto = None
    try:
        from .squads.storefront_publisher import storefront

        produtos = storefront._ler_produtos()
        produto = conciliar_com_loja(pagamento, produtos)
    except Exception as exc:  # noqa: BLE001 - a loja pode não existir ainda
        log.info("não consegui ler a loja para conciliar: %s", exc)
        produtos = []

    if produto is not None:
        pagamento.produto_id = str(produto.get("id", ""))

    if anterior is not None:
        # Já conhecido: não se cria segunda aprovação. Mas continua a ser 200 —
        # um erro faria a Vodacom repetir para sempre.
        return JSONResponse(
            status_code=200,
            content={
                "ok": True,
                "idempotente": True,
                "codigo_transacao": pagamento.codigo_transacao,
                "approval_id": anterior.get("approval_id", ""),
            },
        )

    titulo = (
        f"Entrada M-Pesa {pagamento.valor:.2f} {pagamento.moeda} — "
        f"{produto['titulo'][:50] if produto else 'sem produto identificado'}"
    )
    motivo = (
        f"Pagamento confirmado pela operadora: {pagamento.valor:.2f} "
        f"{pagamento.moeda} de {pagamento.msisdn} "
        f"(referência {pagamento.codigo_transacao}). "
    )
    if produto is not None:
        motivo += f"Corresponde ao produto «{produto.get('titulo', '')}»."
    else:
        motivo += (
            "Não foi possível identificar o produto pela referência escrita pelo "
            "comprador. Confirmar com ele antes de entregar."
        )

    pagamento.approval_id = approval_gate.request(
        title=titulo[:120],
        kind="sale",
        amount_usd=round(pagamento.valor / settings.usd_mzn_rate, 2)
        if pagamento.moeda == "MZN"
        else pagamento.valor,
        reason=motivo,
        requested_by="mpesa_c2b",
        metadata={
            "codigo_transacao": pagamento.codigo_transacao,
            "msisdn": pagamento.msisdn,
            "valor": pagamento.valor,
            "moeda": pagamento.moeda,
            "produto_id": pagamento.produto_id,
            "origem": "c2b",
        },
    )
    livro.registar(pagamento)
    event_bus.publish(
        "mpesa_confirmed",
        agent="finance",
        message=f"Entrada confirmada: {pagamento.valor:.2f} {pagamento.moeda} "
                f"({pagamento.codigo_transacao})",
        payload=pagamento.to_dict(),
    )
    log.warning(
        "entrada M-Pesa %s de %.2f %s registada; aprovação %s",
        pagamento.codigo_transacao, pagamento.valor, pagamento.moeda,
        pagamento.approval_id,
    )
    return JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "idempotente": False,
            "codigo_transacao": pagamento.codigo_transacao,
            "produto_id": pagamento.produto_id,
            "approval_id": pagamento.approval_id,
        },
    )


@app.get("/afiliados", tags=["governança"], dependencies=[Depends(require_token)])
def afiliados() -> Dict[str, Any]:
    """Estado real dos programas de afiliados — e porque nenhum está integrado.

    Devolve a comissão **efectiva** (depois das taxas), não a anunciada. É a
    diferença entre «30%» e «~25%», e é a única que serve para decidir se vale
    a pena.

    Nenhum programa está pronto, e isso é o resultado honesto: integrar exige
    candidatura e aprovação nominais de cada plataforma. O `falta` de cada um
    diz exactamente o que está a travar.
    """
    from .squads.afiliados import GestorDeAfiliados

    configurados = {
        "gumroad": bool(settings.gumroad_access_token),
        "lemonsqueezy": bool(settings.lemonsqueezy_api_key),
        "amazon": bool(settings.amazon_associate_tag),
        "hotmart": bool(settings.hotmart_affiliate_id),
        "shopee": bool(settings.shopee_affiliate_id),
    }
    gestor = GestorDeAfiliados(settings.vault_path / "afiliados.json")
    return gestor.relatorio(configurados)


@app.get("/pagamentos/entradas", tags=["pagamentos"], dependencies=[Depends(require_token)])
def entradas_mpesa() -> Dict[str, Any]:
    """O que já entrou, do lado de confirmação automática.

    `configurado=false` é informação, não erro: diz que o webhook está
    desligado e que os pagamentos continuam a entrar pelo caminho manual
    (o comprador declara o código e o dono confirma no extracto).
    """
    livro = _livro_de_entradas()
    pagamentos = livro._ler()
    return {
        "configurado": bool(settings.mpesa_c2b_secret),
        "total_mzn": livro.total("MZN"),
        "total_pagamentos": len(pagamentos),
        "pagamentos": pagamentos[-50:],
        "nota": (
            "Sem MPESA_C2B_SECRET configurado, o endpoint /webhooks/mpesa "
            "recusa tudo (503). Este total reflecte apenas confirmações "
            "automáticas; vendas declaradas à mão vivem em storefront_orders.json."
        ),
    }


@app.get("/treasury/quote", tags=["tesouraria"])
def quote(
    amount_usd: float = Query(gt=0),
    currency: str = Query(default="MZN"),
) -> Dict[str, Any]:
    return payout_bridge.quote(amount_usd, currency)


@app.post("/treasury/fx", tags=["tesouraria"], dependencies=[Depends(require_token)])
def update_fx(payload: FxRequest) -> Dict[str, Any]:
    return {"ok": True, "fx": cfo.update_fx_rate(payload.usd_mzn, source="president_apk")}


@app.post("/treasury/fx/refresh", tags=["tesouraria"], dependencies=[Depends(require_token)])
def refresh_fx() -> Dict[str, Any]:
    return {"ok": True, "fx": payout_bridge.refresh_exchange_rate()}


# ==========================================================================
# Governança
# ==========================================================================
@app.get("/governance", tags=["governança"])
def governance() -> Dict[str, Any]:
    return {
        "hr": hr_department.report(),
        "accounting": accountant.financial_report(),
        "legal": legal_department.report(),
        "judge": eval_judge.report(),
        "cemetery": shared_memory.stats(),
        "generated_at": utcnow_iso(),
    }


@app.get("/governance/hr", tags=["governança"])
def hr_report() -> Dict[str, Any]:
    return hr_department.report()


@app.post("/governance/hr/review", tags=["governança"], dependencies=[Depends(require_token)])
def hr_review(agent_id: Optional[str] = Body(default=None, embed=True),
              auto_rewrite: bool = Body(default=False, embed=True)) -> Dict[str, Any]:
    if agent_id:
        return {"ok": True, "review": hr_department.review_agent(agent_id, auto_rewrite=auto_rewrite).to_dict()}
    return {"ok": True, "review": hr_department.review_all(auto_rewrite=auto_rewrite)}


@app.get("/governance/accounting", tags=["governança"])
def accounting() -> Dict[str, Any]:
    return {
        "report": accountant.financial_report(),
        "audit": accountant.audit_all(),
    }


@app.get("/governance/legal", tags=["governança"])
def legal() -> Dict[str, Any]:
    return legal_department.report()


@app.post("/governance/legal/audit", tags=["governança"],
          dependencies=[Depends(require_token)])
def legal_audit(platforms: Optional[List[str]] = Body(default=None, embed=True),
                packages: Optional[List[str]] = Body(default=None, embed=True)) -> Dict[str, Any]:
    repo = legal_department.audit_repository().to_dict()
    tos = [legal_department.audit_terms(p).to_dict() for p in (platforms or [])]
    pkgs = (
        legal_department.audit_package_licenses(packages).to_dict() if packages else None
    )
    return {"repository": repo, "tos": tos, "packages": pkgs}


@app.get("/governance/cemetery", tags=["governança"])
def cemetery(limit: int = Query(default=100, ge=1, le=300)) -> Dict[str, Any]:
    return {"stats": shared_memory.stats(), "entries": shared_memory.list_entries(limit)}


@app.post("/governance/cemetery/check", tags=["governança"])
def cemetery_check(
    idea: str = Body(..., embed=True),
    niche: str = Body(default="", embed=True),
    tags: Optional[List[str]] = Body(default=None, embed=True),
) -> Dict[str, Any]:
    try:
        return shared_memory.check_against_cemetery(idea=idea, niche=niche, tags=tags)
    except ValidationBlocked as exc:
        return {"allowed": False, **exc.details}


# ==========================================================================
# Portefólio de esquadrões
# ==========================================================================
@app.get("/squads", tags=["esquadrões"])
def list_squads(status: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    return accountant.portfolio()


@app.get("/squads/{squad_id}", tags=["esquadrões"])
def get_squad(squad_id: str) -> Dict[str, Any]:
    try:
        return accountant.get_squad(squad_id)
    except ValueError as exc:
        raise NotFound(str(exc))


@app.post("/squads/{squad_id}/activity", tags=["esquadrões"],
          dependencies=[Depends(require_token)])
def record_squad_activity(squad_id: str, payload: ActivityRequest) -> Dict[str, Any]:
    record = accountant.record_activity(
        squad_id,
        views=payload.views,
        clicks=payload.clicks,
        conversions=payload.conversions,
        revenue_usd=payload.revenue_usd,
        cost_usd=payload.cost_usd,
        notes=payload.notes,
    )
    verdict = accountant.evaluate_squad(squad_id)
    return {"ok": True, "squad": record, "verdict": verdict.to_dict()}


@app.post("/squads/{squad_id}/kill", tags=["esquadrões"],
          dependencies=[Depends(require_token)])
def kill_squad(squad_id: str, payload: SquadKillRequest) -> Dict[str, Any]:
    """Abate manual: exige biometria e cria registo no cemitério."""
    require_biometric(payload.biometric_verified)
    approval_id = approval_gate.request(
        title=f"Abater esquadrão {squad_id}",
        kind="kill_squad",
        reason=payload.cause,
        requested_by="president_apk",
        metadata={"squad_id": squad_id},
    )
    approval_gate.decide(
        approval_id, approve=True, decided_by="president_apk",
        biometric_verified=True, note="abate manual",
    )
    result = accountant.kill_squad(squad_id, cause=payload.cause, approved_by="president_apk")
    approval_gate.mark_executed(approval_id, {"squad_id": squad_id})
    return {"ok": True, "approval_id": approval_id, **result}


# ==========================================================================
# Esquadrões — execução directa
# ==========================================================================
@app.post("/squads/scout/scan", tags=["esquadrões"], dependencies=[Depends(require_token)])
def scout_scan() -> Dict[str, Any]:
    return scout_hunter.run(max_viable=3).to_dict()


#: Cache da última varredura dos portões. Um GET não deve varrer o GitHub.
_portoes_cache: Dict[str, Any] = {}


def _portoes_resumo_em_cache() -> Optional[Dict[str, Any]]:
    """O resumo guardado, ou None se ainda não houve varredura.

    Devolver None (e não um resumo vazio) é deliberado: a app distingue
    «não sei» de «zero aprovadas», e essas duas coisas não podem parecer
    iguais no ecrã.
    """
    dados = _portoes_cache.get("dados")
    if not isinstance(dados, dict):
        return None
    return {
        "limiar": dados.get("limiar", 8),
        "resumo": dados.get("resumo", {}),
        "amostra": dados.get("amostra", []),
    }


@app.get("/squads/scout/portoes", tags=["esquadrões"], dependencies=[Depends(require_token)])
def scout_portoes() -> Dict[str, Any]:
    """Os portões de eliminação, com a última varredura avaliada.

    Existe porque a pergunta «porque é que a holding não produziu nada?» tem
    de ter resposta visível. Antes dos portões, o scout dizia «8 viáveis» e
    produzia sobre «correr GTA VI num PC». Agora diz «0 viáveis» — e sem
    esta rota o utilizador veria zero sem saber porquê.
    """
    from .squads import portoes as _portoes

    # Cache de 10 minutos. Sem isto, um GET fazia uma varredura ao GitHub
    # — duas fontes de rede dentro de um pedido que devia ser só leitura.
    # Foi o que fez a rota falhar por tempo no emulador (run 46700894775).
    agora = time.time()
    if _portoes_cache.get("quando", 0) + 600 > agora and _portoes_cache.get("dados"):
        return _portoes_cache["dados"]

    ultimo = scout_hunter.scan_sources(["github_trending"])
    dados = {
        "limiar": _portoes.LIMIAR_APROVACAO,
        "portoes": _portoes.PORTOES,
        "resumo": ultimo.get("portoes", {}),
        "total_encontradas": ultimo.get("total_found", 0),
        "amostra": [
            {
                "title": o.get("title", ""),
                "demand_score": o.get("demand_score", 0.0),
                "veredicto": o.get("veredicto", {}),
            }
            for o in (ultimo.get("opportunities") or [])[:5]
        ],
    }
    _portoes_cache["quando"] = agora
    _portoes_cache["dados"] = dados
    return dados


@app.post("/squads/video/produce", tags=["esquadrões"], dependencies=[Depends(require_token)])
def produce_video(payload: VideoRequest) -> Dict[str, Any]:
    return video_factory.run(
        idea=payload.idea,
        niche=payload.niche,
        smoke_test_id=payload.smoke_test_id,
        duration_target=payload.duration_target,
        language=payload.language,
    ).to_dict()


@app.post("/squads/infoproducts/produce", tags=["esquadrões"],
          dependencies=[Depends(require_token)])
def produce_infoproduct(payload: InfoproductRequest) -> Dict[str, Any]:
    return infoproducts_squad.run(
        idea=payload.idea,
        niche=payload.niche,
        smoke_test_id=payload.smoke_test_id,
        product_type=payload.product_type,
        price_usd=payload.price_usd,
    ).to_dict()


@app.post("/squads/micro-saas/build", tags=["esquadrões"],
          dependencies=[Depends(require_token)])
def build_micro_saas(payload: MicroSaasRequest) -> Dict[str, Any]:
    return micro_saas_squad.run(
        idea=payload.idea,
        niche=payload.niche,
        smoke_test_id=payload.smoke_test_id,
        price_usd=payload.price_usd,
        allow_code_execution=payload.allow_code_execution,
    ).to_dict()


# ==========================================================================
# Validação
# ==========================================================================
@app.get("/validation", tags=["validação"])
def validation_report() -> Dict[str, Any]:
    return {
        "report": demand_validator.report(),
        "tests": demand_validator.list_tests(),
    }


@app.post("/validation", tags=["validação"], dependencies=[Depends(require_token)])
def create_validation(payload: SmokeTestRequest) -> Dict[str, Any]:
    return demand_validator.create_smoke_test(
        idea=payload.idea,
        niche=payload.niche,
        squad_type=payload.squad_type,
        hypothesis=payload.hypothesis,
        cta=payload.cta,
        price_anchor_usd=payload.price_anchor_usd,
        min_clicks=payload.min_clicks,
        min_conversion_rate=payload.min_conversion_rate,
        window_days=payload.window_days,
    )


@app.post("/validation/{test_id}/event", tags=["validação"])
def validation_event(test_id: str, payload: SmokeEventRequest) -> Dict[str, Any]:
    """Endpoint público chamado pela landing page (cliques/inscrições)."""
    result = demand_validator.record_event(
        test_id,
        event=payload.event,
        source=payload.source,
        value_usd=payload.value_usd,
        count=payload.count,
    )
    return {"ok": True, **result}


@app.get("/validation/{test_id}", tags=["validação"])
def validation_get(test_id: str) -> Dict[str, Any]:
    try:
        return demand_validator.evaluate(test_id)
    except NotFound as exc:
        raise exc


@app.get("/validation/{test_id}/page", response_class=HTMLResponse, tags=["validação"])
def validation_page(test_id: str) -> HTMLResponse:
    """Serve a landing page do smoke test (gratuita, sem GitHub Pages)."""
    try:
        html = demand_validator.render_page(test_id)
    except NotFound as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    return HTMLResponse(content=html, headers={"Cache-Control": "no-store"})


@app.post("/validation/judge", tags=["validação"])
def judge_content(payload: JudgeRequest) -> Dict[str, Any]:
    verdict = eval_judge.evaluate(
        content=payload.content,
        content_type=payload.content_type,
        metadata=payload.metadata,
        squad_id="api",
        agent_id="api_client",
    )
    return verdict.to_dict()


# ==========================================================================
# Ciclo do CEO
# ==========================================================================
@app.get("/cycle", tags=["ciclo"])
def cycle_status() -> Dict[str, Any]:
    return {
        "last_cycle": ceo.last_cycle(),
        "history": ceo.cycle_history(limit=10),
        "kill_switch": kill_switch.status(),
    }


@app.post("/cycle/run", tags=["ciclo"], dependencies=[Depends(require_token)])
# NOTA sobre a sonda de token: NÃO se usa `/cycle/run` com corpo vazio para
# provar credenciais. `CycleRequest` tem todos os campos opcionais, portanto
# `{}` é válido e CORRE UM CICLO A SÉRIO. Medido em 2026-12-08 10:11:59: a
# sonda de escrita criou o ciclo `cyc_20261208T101159` e accionou o kill
# switch em produção, porque tratava qualquer resposta que não fosse 401 como
# «token aceite». A rota para provar o token é `/auth/verificar`, que não tem
# efeitos por construção.
def run_cycle(payload: CycleRequest) -> Dict[str, Any]:
    return ceo.run_cycle(source="api", force_scan=payload.force_scan, produce=payload.produce)


# ==========================================================================
# Observabilidade / LLM
# ==========================================================================
@app.get("/events", tags=["observabilidade"])
def recent_events(
    limit: int = Query(default=100, ge=1, le=500),
    since_sequence: int = Query(default=0, ge=0),
) -> Dict[str, Any]:
    return {
        "events": event_bus.recent(limit=limit, since_sequence=since_sequence),
        "last_sequence": event_bus.last_sequence(),
        "subscribers": event_bus.subscriber_count(),
    }


@app.get("/observability", tags=["observabilidade"])
def observability() -> Dict[str, Any]:
    return {
        "llm": llm_router.status(),
        "tracer": llm_tracer.metrics(),
        "recent_traces": llm_tracer.recent(limit=30),
        "budget": {
            "daily_cap_usd": settings.daily_spend_cap_usd,
            "per_agent_cap_usd": settings.per_agent_daily_cap_usd,
        },
        "generated_at": utcnow_iso(),
    }


@app.post("/llm/chat", tags=["observabilidade"], dependencies=[Depends(require_token)])
def llm_chat(payload: ChatRequest) -> Dict[str, Any]:
    response = llm_router.complete(
        LLMRequest(
            prompt=payload.prompt,
            task=payload.task,
            json_mode=payload.json_mode,
            agent_id="api_client",
        )
    )
    return {"text": response.text, "meta": response.to_dict()}


# ==========================================================================
# Agentes (agents.yaml / tasks.yaml) — ponte CrewAI + roteador LLM
# ==========================================================================
@app.get("/mcp", tags=["agentes"])
def mcp_catalogo() -> Dict[str, Any]:
    """Servidores MCP configurados e quais arrancam de facto."""
    from .core.mcp_bridge import catalogo

    return catalogo()


@app.get("/mcp/{servidor}/ferramentas", tags=["agentes"])
def mcp_ferramentas(servidor: str) -> Dict[str, Any]:
    """Arranca o servidor, descobre as ferramentas, classifica-as e fecha.

    A classificação diz quais passariam pelo `approval_gate` — é o que o
    Jurídico pediu para poder ver antes de ligar o servidor a um agente.
    """
    from .core.mcp_bridge import ferramentas_para_registo

    ferramentas = ferramentas_para_registo(servidor)
    return {
        "servidor": servidor,
        "total": len(ferramentas),
        "ferramentas": ferramentas,
        "auditoria": guardas_ferramentas.auditar(ferramentas),
    }


@app.get("/qualidade/evals", tags=["qualidade"])
def qualidade_evals() -> Dict[str, Any]:
    """Estado do banco de evals: casos, versões, e o que é estável."""
    from .validation import eval_bench

    return eval_bench.estado()


@app.get("/qualidade/dspy", tags=["qualidade"])
def qualidade_dspy() -> Dict[str, Any]:
    """DSPy disponível? Com que backend? O que ficou de fora e porquê."""
    from .validation import dspy_local

    return dspy_local.disponivel()


@app.get("/qualidade/comparar", tags=["qualidade"])
def qualidade_comparar(versao_a: str, versao_b: str) -> Dict[str, Any]:
    """Duas versões de prompt: B é melhor? Só se a diferença vencer o ruído.

    Esta rota existe para impedir o erro mais fácil de cometer: olhar para
    duas médias e declarar vitória. Devolve `sem_diferenca_detectavel`
    quando os intervalos de confiança se sobrepõem.
    """
    from .validation.eval_bench import BancoEvals, comparar

    banco = BancoEvals()
    notas: Dict[str, list] = {"A": [], "B": []}
    for caso in banco.casos():
        notas["A"].extend(caso.notas_por_versao.get(versao_a, []))
        notas["B"].extend(caso.notas_por_versao.get(versao_b, []))
    resultado = comparar(notas["A"], notas["B"])
    resultado["versao_a"] = versao_a
    resultado["versao_b"] = versao_b
    return resultado


@app.get("/agents/tools", tags=["agentes"])
def agent_tools() -> Dict[str, Any]:
    """Que ferramentas os YAML prometem vs. as que existem mesmo.

    Zero em ``sem_implementacao`` é a meta. Enquanto não estiver lá, esta
    rota é a lista de trabalho — e não uma surpresa para quem pedir a um
    agente que use uma ferramenta que nunca foi escrita.
    """
    return cobertura_de_tools()


@app.get("/finance/cfo-tools", tags=["tesouraria"])
def cfo_tools_estado() -> Dict[str, Any]:
    """Os três tools do Agente CFO e as guardas que os limitam."""
    return cfo_tools.diagnostico()


@app.get("/agents", tags=["agentes"])
def list_agents() -> Dict[str, Any]:
    """Catálogo de agentes e tarefas declarados nos YAML, com validação."""
    validation = agent_registry.validate()
    return {
        "validation": validation,
        "bridge": crew_bridge.availability(),
        "guardas_ferramentas": [guardas_ferramentas.diagnostico()],
        "agents": [spec.to_dict() for spec in agent_registry.agents()],
        "tasks": [task.to_dict() for task in agent_registry.tasks()],
        "defaults": agent_registry.defaults(),
        "llm": llm_router.status(),
        # Os portões vêm do CACHE, nunca de uma varredura: /agents é pedido
        # a cada ciclo de polling do APK, e varrer o GitHub a cada pedido
        # seria uma chamada de rede a cada 15 segundos por cada telemóvel.
        # Chave ausente (`None`) até a primeira consulta a
        # `/squads/scout/portoes` — o APK trata a ausência e mostra o cartão
        # quando os dados aparecerem.
        "portoes": _portoes_resumo_em_cache(),
    }


@app.get("/agents/probe", tags=["agentes"])
def probe_llm_providers() -> Dict[str, Any]:
    """Testa de verdade cada provedor de IA (chamada real, custo $0.00).

    Devolve ``status`` por provedor e uma conclusão legível — a resposta
    directa à pergunta «a IA está ligada?».
    """
    return run_probe()


@app.post("/agents/reload", tags=["agentes"], dependencies=[Depends(require_token)])
def reload_agents() -> Dict[str, Any]:
    """Recarrega os YAML sem reiniciar o processo (hot reload auditável)."""
    agent_registry.reload(force=True)
    return agent_registry.validate()


@app.post("/agents/run", tags=["agentes"], dependencies=[Depends(require_token)])
def run_agent_task(payload: CrewTaskRequest) -> Dict[str, Any]:
    """Executa uma tarefa declarada em ``tasks.yaml`` com o agente dono dela.

    Usa CrewAI quando instalado; caso contrário o roteador LLM nativo. Nunca
    gasta dinheiro: provedores pagos não estão na cadeia.
    """
    result = crew_bridge.run_task(
        payload.task_id, payload.inputs, require_json=payload.require_json
    )
    return {"ok": True, **result}


@app.post("/agents/pipeline", tags=["agentes"], dependencies=[Depends(require_token)])
def run_agent_pipeline(payload: CrewPipelineRequest) -> Dict[str, Any]:
    """Corre um pipeline de tarefas respeitando ``depends_on`` e os gates."""
    result = crew_bridge.run_pipeline(payload.task_ids, payload.inputs)
    return {"ok": True, **result}


# ==========================================================================
# Stack de IA aberta: vídeo gerado, imagem, pesquisa profunda
# ==========================================================================
@app.get("/platform/stack", tags=["plataforma"])
def platform_stack() -> Dict[str, Any]:
    """Estado real de **todos** os componentes de IA da stack.

    Uma única chamada responde a: que motores estão instalados, quais estão
    prontos (com chave/endpoint) e o que fica em fallback. Nada é inventado —
    ``ready`` só é ``True`` quando o componente pode mesmo ser usado agora.
    """
    tts_available = video_factory.tts.available()
    return {
        "video": {
            "generative_backends": genai_backends.status(),
            # Motion graphics próprios: é o que garante vídeo real sem GPU.
            "motion_graphics": motion_renderer.capabilities(),
            "stock_sources": {
                "pexels": bool(settings.pexels_api_key),
                "pixabay": bool(settings.pixabay_api_key),
                "procedural_ffmpeg": True,
            },
            "engines": {
                "moneyprinterturbo": {
                    "base_url": settings.moneyprinter_base_url,
                    "repo": "https://github.com/harry0703/MoneyPrinterTurbo",
                    "license": "mit",
                    "enabled": True,
                },
                "shortgpt": {
                    "repo": "https://github.com/RayVentura/ShortGPT",
                    "license": "mit",
                    "enabled": settings.shortgpt_enabled,
                },
                "youtube_shorts_generator": {
                    "repo": "https://github.com/SamurAIGPT/AI-Youtube-Shorts-Generator",
                    "license": "mit",
                    "enabled": settings.youtube_shorts_generator_enabled,
                },
            },
        },
        "voice": {
            "preferred": settings.tts_provider,
            "available": tts_available,
            "engines": {
                "edge_tts": {"license": "lgpl", "repo": "https://github.com/rany2/edge-tts"},
                "kokoro": {"license": "apache-2.0", "repo": "https://github.com/hexgrad/kokoro"},
                "chatterbox": {"license": "mit", "repo": "https://github.com/resemble-ai/chatterbox"},
                "piper": {"license": "mit", "repo": "https://github.com/rhasspy/piper"},
            },
            "forbidden": ["chattts", "f5-tts"],
        },
        "research": research_backends.availability(),
        "agents": crew_bridge.availability(),
        "payments": {
            "mpesa": {
                "sdk": "paymentsds-mpesa",
                "repo": "https://github.com/paymentsds/mpesa-python-sdk",
                "license": "apache-2.0",
                "configured": bool(
                    settings.mpesa_api_key and settings.mpesa_public_key
                ),
                "base_url": settings.mpesa_base_url,
            },
            "mode": "live" if settings.mpesa_api_key else "dry_run",
        },
        "compliance": {
            "allowed_licenses": ["mit", "apache-2.0", "bsd", "lgpl"],
            "forbidden_packages": ["chattts", "f5-tts"],
            "generated_at": utcnow_iso(),
        },
    }


@app.get("/platform/media", tags=["plataforma"])
def platform_media() -> Dict[str, Any]:
    """Pode a holding produzir vídeo **agora**, sem GPU?

    Responde ao estado real: motion graphics (Pillow + ffmpeg) disponível,
    TTS disponível, e por isso se um vídeo sairia com narração ou mudo.
    """
    motion = motion_renderer.capabilities()
    tts = video_factory.tts.available()
    audio_engines = [name for name, ready in tts.items() if ready]
    return {
        "can_render_video": motion["available"],
        "requires_gpu": False,
        "engine": motion.get("engine"),
        "ffmpeg": motion.get("ffmpeg"),
        "pillow": motion.get("pillow"),
        "tts_engines_installed": audio_engines,
        # Instalado != utilizável: o edge-tts precisa de rede até à Microsoft.
        "audio_note": (
            "edge-tts requer rede; sem ela o vídeo sai mudo e o pacote fica "
            "marcado como não publicável."
            if "edge_tts" in audio_engines else
            "Nenhum motor de voz instalado: instalar edge-tts ou kokoro."
        ),
        "generative_video": genai_backends.status()["ready"],
        "fallback_order": [
            "IA local (GPU)", "motion graphics (Pillow+ffmpeg)",
            "Pexels", "Pixabay", "fundo procedimental",
        ],
    }


@app.get("/platform/genai", tags=["plataforma"])
def genai_status() -> Dict[str, Any]:
    """Backends de geração de vídeo/imagem por IA aberta."""
    return genai_backends.status()


class ResearchRequest(BaseModel):
    query: str = Field(min_length=3, max_length=300)
    max_results: int = Field(default=3, ge=1, le=10)


@app.post("/platform/research", tags=["plataforma"])
def platform_research(payload: ResearchRequest) -> Dict[str, Any]:
    """Pesquisa profunda real (Crawl4AI → GPT-Researcher → extrator nativo).

    Todo o texto passa pelo escudo anti-injection antes de sair daqui; páginas
    bloqueadas são contadas e nunca devolvidas como conteúdo.
    """
    result = research_backends.deep_research(payload.query, payload.max_results)
    return {"ok": result.get("ok", False), **result}


@app.post("/platform/genai/probe", tags=["plataforma"],
          dependencies=[Depends(require_token)])
def genai_probe() -> Dict[str, Any]:
    """Gera 1 frame de teste no primeiro backend pronto (custo $0.00)."""
    from pathlib import Path as _Path

    out_dir = _Path(settings.vault_path) / "runtime" / "genai_probe"
    result = genai_backends.generate(
        "fundo abstracto escuro com linhas ciano, sem texto",
        out_dir=out_dir,
        kind="image",
        duration_seconds=2.0,
    )
    return {"ok": result.ok, **result.to_dict()}


@app.post("/security/scan", tags=["segurança"])
def scan_content(text: str = Body(..., embed=True), source: str = Body(default="api", embed=True)) -> Dict[str, Any]:
    """Verifica conteúdo não confiável contra prompt injection."""
    result = prompt_shield.scan(text, source=source)
    return result.to_dict()


# ==========================================================================
# WebSocket — LiveOps (Chain-of-Thought em tempo real)
# ==========================================================================
@app.websocket("/ws/live")
async def websocket_live(websocket: WebSocket) -> None:
    """Streaming de eventos para a aba LiveOps do APK.

    Duas fontes concorrentes de mensagens:
      * eventos do bus (via subscrição);
      * heartbeat a cada 25 s, para manter viva a ligação atrás de proxies.

    O laço termina assim que o cliente fecha. A versão anterior bloqueava no
    `receive` até 25 s quando o cliente desaparecia — fechar uma ligação
    custava um ciclo de heartbeat (medido: 25,0 s por ligação em teste). Aqui
    um `receive()` concorrente detecta a desconexão imediatamente.
    """
    await websocket.accept()
    queue = event_bus.subscribe()

    async def _desligar() -> None:
        await websocket.receive()

    tarefa_desligar = asyncio.create_task(_desligar())

    try:
        backlog = event_bus.recent(limit=50)
        await websocket.send_json(
            {
                "type": "snapshot",
                "agent": "api",
                "message": "Histórico recente carregado.",
                "payload": {
                    "events": backlog,
                    "kill_switch": kill_switch.status(),
                    "budget": {
                        "daily_cap_usd": settings.daily_spend_cap_usd,
                    },
                },
                "ts": utcnow_iso(),
            }
        )
        while True:
            receber = asyncio.create_task(queue.get())
            concluidas, _ = await asyncio.wait(
                {receber, tarefa_desligar},
                timeout=settings.ws_heartbeat_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if tarefa_desligar in concluidas:
                receber.cancel()
                log.info("Cliente WebSocket desligado.")
                break
            if receber in concluidas:
                await websocket.send_json(receber.result())
                continue
            # Nem evento nem desconexão em 25 s: heartbeat.
            await websocket.send_json(
                {"type": "heartbeat", "agent": "api", "message": "ping",
                 "payload": {"kill_switch": kill_switch.status()},
                 "ts": utcnow_iso()}
            )
    except WebSocketDisconnect:
        log.info("Cliente WebSocket desligado.")
    except Exception as exc:
        log.warning("WebSocket encerrado por erro: %s", exc)
    finally:
        tarefa_desligar.cancel()
        event_bus.unsubscribe(queue)
        with contextlib.suppress(Exception):
            await websocket.close()


# ==========================================================================
# Telegram — webhook e comandos
# ==========================================================================
def _register_telegram_commands() -> None:
    """Liga os comandos do bot às camadas da holding."""

    def cmd_status(chat_id: str, args: List[str], raw: str) -> str:
        snap = ceo.status_snapshot()
        treasury = snap["treasury"]
        return (
            f"🏛 *Automaton Holding* — fase {treasury['phase']} "
            f"({treasury['phase_name']})\n"
            f"Património: ${treasury['total_assets_usd']:.2f}\n"
            f"Receita 30d: ${treasury['monthly_revenue_usd']:.2f}\n"
            f"Esquadrões activos: {snap['portfolio']['active']}\n"
            f"Aprovações pendentes: {snap['approvals']['pending']} "
            f"({snap['approvals']['critical']} críticas)\n"
            f"Kill switch: {'🔴 ACTIVO' if snap['kill_switch']['engaged'] else '🟢 livre'}"
        )

    def cmd_kill(chat_id: str, args: List[str], raw: str) -> str:
        reason = " ".join(args) or "comando /kill no Telegram"
        state = kill_switch.engage(reason, actor=f"telegram:{chat_id}")
        event_bus.publish("kill_switch", agent="security",
                          message=f"KILL SWITCH via Telegram: {reason}",
                          level="critical", payload=state)
        return f"🔴 Kill switch accionado. Motivo: {reason}"

    def cmd_release(chat_id: str, args: List[str], raw: str) -> str:
        state = kill_switch.release(actor=f"telegram:{chat_id}")
        return "🟢 Sistema libertado. Operações retomadas." if not state["engaged"] else "Falhou."

    def cmd_pendentes(chat_id: str, args: List[str], raw: str) -> str:
        deck = approval_gate.pending_batches()
        if not deck["pending_count"]:
            return "Sem aprovações pendentes."
        lines = [f"📋 {deck['pending_count']} pendentes "
                 f"(${deck['total_pending_usd']:.2f}):"]
        for item in approval_gate.list_items(status="pending", limit=10):
            flag = "🚨" if item["priority"] == "critical" else "•"
            lines.append(f"{flag} `{item['id']}` — {item['title'][:70]}")
        return "\n".join(lines)

    def cmd_aprovar(chat_id: str, args: List[str], raw: str) -> str:
        if not args:
            return "Uso: /aprovar <id>"
        try:
            updated = approval_gate.decide(
                args[0], approve=True, decided_by=f"telegram:{chat_id}",
                biometric_verified=False, note="aprovado via Telegram",
                require_biometric=False,
            )
            execution = ceo.execute_approved(args[0])
            status = "executado" if execution.get("ok") else "aprovado (execução manual)"
            return f"✅ {updated['title'][:60]} — {status}."
        except Exception as exc:
            return f"⚠️ Falha: {exc}"

    def cmd_vetar(chat_id: str, args: List[str], raw: str) -> str:
        if not args:
            return "Uso: /vetar <id>"
        try:
            approval_gate.decide(
                args[0], approve=False, decided_by=f"telegram:{chat_id}",
                biometric_verified=False, note="vetado via Telegram",
                require_biometric=False,
            )
            return "🚫 Item vetado."
        except Exception as exc:
            return f"⚠️ Falha: {exc}"

    def cmd_tesouraria(chat_id: str, args: List[str], raw: str) -> str:
        snap = cfo.snapshot()
        balances = snap["balances_usd"]
        mzn = snap["balances_mzn"]
        return (
            f"💰 *Tesouraria* — fase {snap['phase']} ({snap['phase_meta']['name']})\n"
            f"Impostos: ${balances['tax_reserve_usd']:.2f}\n"
            f"Bolso Presidente: ${balances['owner_pocket_usd']:.2f} "
            f"(≈ MZN {mzn['owner_pocket_usd']:.2f})\n"
            f"Poupança: ${balances['savings_vault_usd']:.2f}\n"
            f"Reinvestimento: ${balances['reinvestment_pool_usd']:.2f}\n"
            f"Total: ${snap['total_assets_usd']:.2f}"
        )

    def cmd_esquadroes(chat_id: str, args: List[str], raw: str) -> str:
        portfolio = accountant.portfolio()
        squads = portfolio["squads"]
        if not squads:
            return "Sem esquadrões registados."
        lines = ["🧩 *Esquadrões*"]
        for squad in squads[:10]:
            lines.append(
                f"• {squad['name'][:40]} [{squad['status']}] "
                f"views={squad['views']} receita=${squad['revenue_usd']:.2f}"
            )
        return "\n".join(lines)

    def cmd_ajuda(chat_id: str, args: List[str], raw: str) -> str:
        return (
            "*Comandos*\n"
            "/status — estado geral\n"
            "/tesouraria — cofres e fase\n"
            "/esquadroes — portefólio\n"
            "/pendentes — aprovações\n"
            "/aprovar <id> — aprovar item\n"
            "/vetar <id> — vetar item\n"
            "/kill [motivo] — paragem de emergência\n"
            "/release — libertar o sistema"
        )

    telegram_client.register("status", cmd_status)
    telegram_client.register("kill", cmd_kill)
    telegram_client.register("release", cmd_release)
    telegram_client.register("pendentes", cmd_pendentes)
    telegram_client.register("aprovar", cmd_aprovar)
    telegram_client.register("vetar", cmd_vetar)
    telegram_client.register("tesouraria", cmd_tesouraria)
    telegram_client.register("esquadroes", cmd_esquadroes)
    telegram_client.register("start", cmd_ajuda)
    telegram_client.register("ajuda", cmd_ajuda)
    telegram_client.register("help", cmd_ajuda)


@app.post("/telegram/webhook", tags=["telegram"])
async def telegram_webhook(request: Request) -> Dict[str, Any]:
    """Webhook opcional (alternativa ao long polling)."""
    if not telegram_client.enabled:
        raise ConfigurationError("TELEGRAM_BOT_TOKEN não configurado.")
    try:
        update = await request.json()
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Payload JSON inválido.")
    message = update.get("message") or {}
    chat_id = str((message.get("chat") or {}).get("id", ""))
    text = str(message.get("text") or "")
    if not chat_id or not text:
        return {"ok": True, "ignored": True}
    if not telegram_client.is_allowed(chat_id):
        return {"ok": True, "ignored": True, "reason": "chat não autorizado"}
    reply = telegram_client.dispatch(chat_id, text)
    if reply:
        telegram_client.send(chat_id, reply, markdown=True)
    return {"ok": True}


# ==========================================================================
# Debug / utilitários
# ==========================================================================
@app.get("/", response_class=PlainTextResponse, include_in_schema=False)
def root() -> str:
    return (
        "Automaton Holding Corp API v1.0.0\n"
        f"Status: online | kill switch: {kill_switch.status()['engaged']}\n"
        "Docs: /docs | Health: /health | WebSocket: /ws/live\n"
    )


@app.get("/vault/files", tags=["sistema"], dependencies=[Depends(require_token)])
def vault_files() -> Dict[str, Any]:
    return {"files": vault.list_files(), "expected": list(VAULT_FILES),
            "health": vault.health()}


@app.get("/endereco", tags=["sistema"])
def endereco() -> Dict[str, Any]:
    """Onde este backend está, em texto simples.

    Existe separado do /health porque o /health é diagnóstico técnico e
    muda com frequência; o /endereco é estável e é o que um script de
    arranque (ou o telemóvel) consulta para saber para onde apontar.
    """
    return endereco_publico.estado()


# ===========================================================================
# TIMELINE — a missão como linha do tempo
#
# O /ws/live (aba «Ao Vivo» → terminal) continua exactamente como estava: é o
# protocolo que o APK já instalado usa. Estas rotas são aditivas.
# ===========================================================================


@app.get("/api/timeline/current", tags=["timeline"])
def timeline_current() -> Dict[str, Any]:
    """Missão actual completa: fases, progresso, eventos e totais.

    Funciona offline no APK: se o backend não responder, a app mostra o que
    guardou em disco. Aqui a resposta é sempre a verdade do momento.
    """
    return mission_timeline.snapshot()


# ---------------------------------------------------------------------------
# O ficheiro que o botão «Ver» do APK abre.
#
# O caminho vem da timeline, que o constrói a partir de eventos — mas um
# caminho que vem de fora **nunca** é servido às cegas. Servir
# `/api/artifact?path=../../etc/passwd` seria entregar o servidor inteiro a
# quem tem o token. Aqui só se serve o que está dentro de `artifacts/` ou do
# cofre, e depois de `resolve()`, para `..` não escapar.
# ---------------------------------------------------------------------------
DIRECTORIOS_ARTEFACTOS = ("artifacts", "vault_data/artifacts", "saida_video", "models/../artifacts")


@app.get("/api/artifact", tags=["timeline"])
def ler_artifact(path: str = Query(..., description="caminho do PDF/MP4 na timeline")) -> FileResponse:
    """Devolve o PDF ou MP4 de um artefacto da missão.

    Procura o ficheiro **relativo à raiz do repositório** e confirma que o
    resultado continua dentro de um directório autorizado. Não confia no
    caminho: a timeline é escrita por agentes, e um agente pode ser
    convencido a escrever `../../`.
    """
    pedido = (path or "").strip()
    if not pedido:
        raise HTTPException(status_code=400, detail="path vazio")

    raiz = Path(__file__).resolve().parent.parent
    alvo = (raiz / pedido).resolve()

    autorizados = [(raiz / d).resolve() for d in DIRECTORIOS_ARTEFACTOS]
    if not any(alvo == aut or aut in alvo.parents for aut in autorizados):
        raise HTTPException(status_code=403, detail="caminho fora dos directórios de artefactos")
    if not alvo.is_file():
        raise HTTPException(status_code=404, detail="artefacto inexistente")

    tipo = {".pdf": "application/pdf", ".mp4": "video/mp4"}.get(alvo.suffix.lower())
    if tipo is None:
        raise HTTPException(status_code=415, detail=f"tipo não servível: {alvo.suffix}")
    # `filename=` dá ao Android um nome útil na pasta de transferências.
    return FileResponse(alvo, media_type=tipo, filename=alvo.name)


@app.get("/api/timeline/fases", tags=["timeline"])
def timeline_fases() -> Dict[str, Any]:
    """Só o stepper. Mais leve para o polling de 3 s do telemóvel."""
    return {
        "mission_id": mission_timeline.mission_id,
        "progresso": mission_timeline.progresso_global(),
        "fases": mission_timeline.fases(),
    }


@app.websocket("/ws/timeline")
async def websocket_timeline(websocket: WebSocket) -> None:
    """Um evento por mudança, com throttle de 2/s.

    Porque throttle: uma fase que produz um e-book pode emitir dezenas de
    eventos em segundos. Enviar todos gasta bateria do telemóvel e não
    acrescenta informação — o que interessa é o último estado de cada fase.
    Agrupar é mais honesto do que fingir que são 80 marcos distintos.
    """
    await websocket.accept()
    fila = event_bus.subscribe()

    async def _desligar() -> None:
        await websocket.receive()

    tarefa_desligar = asyncio.create_task(_desligar())
    ultimo_envio = 0.0
    INTERVALO_MIN = 0.5  # 2 por segundo

    try:
        await websocket.send_json(
            {"type": "timeline_snapshot", "payload": mission_timeline.snapshot()}
        )
        while True:
            receber = asyncio.create_task(fila.get())
            concluidas, _ = await asyncio.wait(
                {receber, tarefa_desligar},
                timeout=settings.ws_heartbeat_seconds,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if tarefa_desligar in concluidas:
                receber.cancel()
                break
            if receber not in concluidas:
                # heartbeats também são limitados: mantêm a ligação viva, não
                # despejam dados.
                agora = time.monotonic()
                if agora - ultimo_envio >= INTERVALO_MIN:
                    await websocket.send_json({"type": "heartbeat", "payload": {}})
                    ultimo_envio = agora
                continue

            evento = receber.result()
            evento_tl = mission_timeline.registar_do_bus(evento)
            if evento_tl is None:
                continue
            agora = time.monotonic()
            if agora - ultimo_envio < INTERVALO_MIN:
                continue
            ultimo_envio = agora
            await websocket.send_json(
                {
                    "type": "timeline_event",
                    "payload": evento_tl.to_dict(),
                    "fases": mission_timeline.fases(),
                    "progresso": mission_timeline.progresso_global(),
                }
            )
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        tarefa_desligar.cancel()
        event_bus.unsubscribe(fila)


# ===========================================================================
# Automaton Cloud — montada por cima da app do produto, não ao lado dela
# ===========================================================================
#
# A cloud traz cinco subsistemas (compute grid, cofre, cost guard, health
# monitor, workflow engine) que não existiam aqui. A tentação é servi-los como
# uma segunda aplicação FastAPI; é o que o ramo da ilha fazia, e o resultado era
# um backend sem as 80 rotas do produto e sem APK nenhum.
#
# A montagem certa é esta: uma aplicação, um router incluído, e uma regra
# inviolável — **se a cloud falhar a arrancar, o produto continua de pé**. O dono
# não pode ficar sem telefone porque um cofre de nuvem não encontrou um ficheiro.
# Por isso a montagem inteira está dentro de um try/except e o motivo da falha
# fica publicado em /system/status, em vez de morrer em silêncio nos logs.


def _montar_cloud(application: FastAPI) -> Optional[str]:
    """Inclui o router da cloud. Devolve o motivo da falha, ou None se montou."""
    try:
        from .api.cloud_routes import cloud_router
        from .cloud.governance_bridge import BridgedGovernanceState
        from .cloud.runtime import CloudRuntime
    except ImportError as exc:  # pragma: no cover - dependência em falta
        log.warning("Cloud não montada (import): %s", exc)
        return f"import: {exc}"

    try:
        # A governança da cloud passa a delegar no kill switch do produto: um
        # «Congelar» no telemóvel pára também o despacho para o GitHub Actions.
        governance = BridgedGovernanceState(kill_switch)
        # ``root_dir`` explícito, ligado ao cofre do produto (``VAULT_DIR``).
        #
        # O valor por omissão do runtime é ``AUTOMATON_ROOT`` ou ``"."`` — o
        # directório de onde o processo arrancou. Num teste, isso é a raiz do
        # repositório, e o construtor do cofre escreve lá um
        # ``storage/cloud_vault/.hmac_key``. Uma chave de assinatura a nascer na
        # raiz do repo por se ter importado um módulo é o tipo de coisa que
        # acaba commitada — já esteve, e foi apanhada por sorte antes do push.
        root_dir = Path(settings.vault_path) / "cloud"
        runtime = CloudRuntime.build(root_dir=root_dir, governance=governance)
        application.state.runtime = runtime
        application.include_router(cloud_router)
        log.info("Automaton Cloud montada: 5 subsistemas em /api/v1/cloud.")
        return None
    except Exception as exc:  # pragma: no cover - avaria de arranque
        # Nunca propagar: o produto vale mais do que a cloud.
        log.error("Cloud NÃO montada: %s", exc, exc_info=True)
        return f"{type(exc).__name__}: {exc}"


cloud_erro_arranque: Optional[str] = _montar_cloud(app)

#: Motivo pelo qual a cloud não está montada. ``None`` significa montada.
app.state.cloud_erro_arranque = cloud_erro_arranque


def _montar_servidor(app: Any) -> Any:
    """Monta o servidor dedicado (fila + réplica + batimento) em /api/v1/server.

    Desligado por omissão: ``SERVIDOR_AUTONOMO_ATIVO=true`` para ligar. Um
    import de ``backend.main`` não deve criar um ``estado.db`` nem lançar
    threads — é o mesmo motivo pelo qual a cloud só monta dentro de um ``try``.
    """
    try:
        from backend.server.runtime import montar

        return montar(app)
    except Exception as exc:  # pragma: no cover - avaria de arranque
        log.error("Servidor dedicado NÃO montado: %s", exc, exc_info=True)
        return None


servidor_runtime = _montar_servidor(app)
app.state.servidor_runtime = servidor_runtime


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
    )
