"""Configuração central tipada da Automaton Holding Corp.

Lê variáveis de ambiente (ou ``.env``) uma única vez, valida invariantes de
segurança e expõe um objecto imutável ``settings`` para todo o backend.

Regras não negociáveis aplicadas aqui:
  * Capital inicial zero: os limites de gasto arrancam em ``0.00`` quando não
    definidos e nunca podem ser negativos.
  * Nenhuma chave é obrigatória para o sistema arrancar — sem chaves o roteador
    cai no motor heurístico local e os conectores externos entram em dry-run.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]

_TRUTHY = {"1", "true", "yes", "on", "sim", "y", "t"}


def _load_dotenv_file(path: Path) -> None:
    """Carrega um ficheiro ``.env`` simples sem dependências externas.

    Só define variáveis que ainda não existam no ambiente real, para que
    Docker/CI tenham sempre precedência. Nunca falha: ficheiros ausentes ou
    malformados são ignorados linha a linha.
    """
    if not path.is_file():
        return
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            continue
        if key not in os.environ:
            os.environ[key] = value


_load_dotenv_file(REPO_ROOT / ".env")


def env_str(name: str, default: str = "") -> str:
    value = os.environ.get(name, default)
    return value.strip() if isinstance(value, str) else default


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in _TRUTHY


def env_int(name: str, default: int, minimum: Optional[int] = None) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(float(raw.strip()))
    except (TypeError, ValueError):
        return default
    if minimum is not None and value < minimum:
        return minimum
    return value


def env_float(name: str, default: float, minimum: Optional[float] = None) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw.strip().replace(",", "."))
    except (TypeError, ValueError):
        return default
    if minimum is not None and value < minimum:
        return minimum
    return value


def env_list(name: str, default: Optional[List[str]] = None) -> List[str]:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return list(default or [])
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass(frozen=True)
class Settings:
    """Configuração imutável da holding (lida uma vez no import)."""

    # ---------------------------------------------------------------- ambiente
    app_env: str = "production"
    log_level: str = "INFO"
    timezone: str = "Africa/Maputo"
    host: str = "0.0.0.0"
    port: int = 8000
    secret_key: str = "insecure-development-key-change-me"
    api_access_token: str = ""
    # Intervalo do heartbeat do /ws/live. 25 s mantém viva a ligação atrás de
    # proxies; em testes baixa-se para não esperar meio minuto por ligação.
    ws_heartbeat_seconds: float = 25.0
    cors_origins: List[str] = field(default_factory=lambda: ["*"])

    # -------------------------------------------------------------------- vault
    vault_dir: Path = field(default_factory=lambda: REPO_ROOT / "vault_data")
    daily_spend_cap_usd: float = 0.0
    per_agent_daily_cap_usd: float = 0.0
    approval_threshold_usd: float = 5.0
    base_currency: str = "USD"
    usd_mzn_rate: float = 63.5

    # ------------------------------------------------------ servidor dedicado
    # Segredo HMAC dos webhooks de pagamento (PayPal/Wise/M-Pesa/e-Mola).
    # Vazio = webhooks aceites **sem** verificação de assinatura, e a resposta
    # diz ``assinatura_verificada: false``. Preenchido = assinatura exigida.
    payment_webhook_secret: str = ""
    # Destino da réplica do estado: ``dono/repo`` + ramo. Vazio = sem backup
    # remoto (o /health diz "configurada: false", não finge que replicou).
    servidor_replica_repo: str = ""
    servidor_replica_ramo: str = "estado-servidor"
    # Arranca a fila e o batimento no próprio processo web. Desligado nos
    # testes, para um import não começar a escrever em disco.
    servidor_autonomo_ativo: bool = False

    # --------------------------------------------------------------------- LLM
    groq_api_key: str = ""
    # IDs de modelo da Groq exigem o sufixo de versão: "gpt-oss-120b" sem
    # sufixo devolve HTTP 400 model_not_found, e um 400 não é retentado —
    # a chave do utilizador pareceria inválida. Verificado na consola da
    # Groq; ambos são free-tier.
    groq_model_reasoning: str = "openai/gpt-oss-120b"
    groq_model_fast: str = "qwen/qwen3-27b"
    groq_rpm_limit: int = 30
    groq_rpd_limit: int = 1000
    groq_tpd_limit: int = 200_000

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    gemini_rpm_limit: int = 10
    gemini_rpd_limit: int = 250
    gemini_tpd_limit: int = 250_000

    # GitHub Models: catálogo de modelos servido pela Azure com um
    # GITHUB_TOKEN normal. É a única fonte de LLM que já existe em qualquer
    # execução do GitHub Actions — não precisa de chave nova. Limites do tier
    # gratuito variam por modelo; os valores abaixo são conservadores.
    #
    # O endpoint é configurável porque a Microsoft migrou o serviço duas vezes:
    #   models.inference.ai.azure.com   (original, em descontinuação)
    #   models.github.ai/inference      (sucessor)
    # Se um falhar, o outro é tentado antes de desistir do provider.
    github_models_enabled: bool = True  # token presente; ver github_models_ativo
    github_models_token: str = ""
    github_models_model: str = "gpt-4o-mini"
    github_models_rpm_limit: int = 10
    github_models_rpd_limit: int = 150
    github_models_tpd_limit: int = 0

    openrouter_api_key: str = ""
    openrouter_model: str = "meta-llama/llama-3.3-70b-instruct:free"
    openrouter_rpm_limit: int = 20
    openrouter_rpd_limit: int = 50
    openrouter_rpd_limit_upgraded: int = 1000

    #: Ollama / motor local. `localhost` por omissão (e não `ollama`, que só
    #: existe em docker-compose). O ciclo no GitHub Actions aponta
    #: OLLAMA_BASE_URL para onde estiver o servidor.
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"
    ollama_enabled: bool = False
    #: Anunciar o endereço do backend em UDP broadcast (o APK encontra-o
    #: sozinho em vez de o utilizador escrever o IP à mão).
    letreiro_activo: bool = True

    #: GitHub Models fica DESLIGADO por omissão. Medido no runner: o host
    #: devolve `200 text/plain "OK"` a tudo (modelo inexistente, caminho
    #: inválido, JSON inválido) — é um proxy de egress. Cada tentativa custa
    #: ~25 s de TLS/retry antes de falhar, e como estava antes do motor local
    #: na cadeia, pagava-se esse tempo em cada uma das dezenas de chamadas do
    #: ciclo. Quem tiver acesso real liga com GITHUB_MODELS_ENABLED=true.
    github_models_ativo: bool = False

    #: Caminho directo para um GGUF local — o motor que **não** precisa de
    #: Ollama nem de chave. É o que corre quando o Ollama não está instalado
    #: (sandbox, runner sem Docker): abre o ficheiro .gguf e responde.
    #: Liga os endpoints públicos SEM chave (LLM7, Pollinations).
    #:
    #: Estavam desligados por omissão porque nunca tinham sido medidos — «num
    #: ambiente sem rede aberta, tentá-los só gasta tempo». A premissa caiu:
    #: medidos no runner em 2026-12-02 (`scripts/sonda_ia_gratis.py`, ramo
    #: `sonda-ia`), a pollinations respondeu **3/3** às perguntas de controlo:
    #:
    #:   Quanto é 2+2?                       -> 4
    #:   Qual é a capital de Moçambique?     -> Maputo
    #:   Uma frase sobre chuva em Maputo.    -> «A chuva cai sobre Maputo e
    #:                                          refresca a cidade.»
    #:
    #: Passa a estar ligado por omissão. A ordem da cadeia põe o motor local
    #: antes destes, e o limite da pollinations (1 resposta/45 s por IP) torna
    #: o Ollama/GGUF preferível sempre que exista — mas quando não existe,
    #: isto é a diferença entre a holding pensar e a holding reorganizar
    #: palavras. Nota: o llm7 deu 400 e o models.github.ai devolveu 200 sem
    #: corpo; só a pollinations é usada.
    llm_sem_chave_ativo: bool = True

    #: Modo das cassettes (respostas gravadas).
    #:
    #: `auto` = usa a gravação se existir, grava se não existir, nunca falha.
    #: É o que o limite da pollinations (1 resposta/45 s por IP) exige: sem
    #: cache, a mesma pergunta duas vezes paga o limite duas e a segunda cai
    #: no heurístico.
    #:
    #: O que NÃO se faz: gravar respostas do heurístico. Uma resposta do stub
    #: guardada como se fosse de um modelo ficaria a responder para sempre —
    #: ver `LLMRouter._gravar_cassette`.
    #:
    #: CORRIGIDO (auditoria 2026-12-07): era `auto` e o directório por omissão
    #: era `backend/tests/cassettes`. Juntas, as duas coisas fizeram a produção
    #: servir-se de respostas gravadas por testes — o ciclo criou um smoke test
    #: com a ideia «Proposta de Smoke Test para demanda com preço de $150», que
    #: é uma fixture. Agora o default é `desligado` e o cache só existe com
    #: `LLM_CASSETTES_DIR` explícito. `auto` continua disponível para quem o
    #: pedir — o que já não acontece é ser o comportamento de quem nunca pediu.
    llm_cassettes_mode: str = "desligado"

    local_gguf_path: str = ""
    #: Contexto do motor GGUF. 2048 chega para os prompts dos esquadrões e
    #: cabe em 4 GB de RAM com um modelo Q4 de 0,6B.
    local_gguf_ctx: int = 2048

    #: Kokoro-82M offline (Apache-2.0). Os pesos não vêm do HuggingFace (está
    #: bloqueado neste ambiente): vêm de fragmentos publicados no registry npm,
    #: com SHA-256 verificado por `scripts/instalar_motor_local.sh`.
    kokoro_modelo_onnx: str = "models/kokoro/kokoro-q8.onnx"
    kokoro_vozes_dir: str = "models/kokoro/voices"
    #: Idioma do espeak para fonemas. `pt-br` é a única variante portuguesa que
    #: o espeak traz; há diferenças de sotaque em relação a Moçambique.
    kokoro_idioma_espeak: str = "pt-br"
    local_gguf_threads: int = 2


    llm_provider_order: List[str] = field(
        default_factory=lambda: [
            # Ordem = qualidade/cota. As duas listas (aqui e em
            # `llm_provider_order` do `Settings`) têm de ser iguais: duas
            # cópias divergentes já esconderam um provider antes.
            #
            # `pollinations` antes do `local`: medido a responder 3/3 em
            # 2026-12-02. Um modelo real grátis é melhor do que reorganizar
            # palavras. Depois do Ollama/GGUF, que não têm limite de pedidos.
            "groq", "gemini", "local_gguf", "ollama", "pollinations", "llm7",
            "github_models", "openrouter", "local",
        ]
    )
    #: Fracção do limite de um provedor a partir da qual se muda de rota, antes
    #: de bater no 429. 0.85 = 85% do RPM/RPD/TPD mais apertado.
    llm_failover_threshold: float = 0.85
    #: Quanto tempo o router aceita ESPERAR pela janela de um provedor sem
    #: chave antes de passar ao seguinte. Zero desliga a espera.
    #:
    #: Medido: a pollinations tem 1 pedido/minuto e é o único provedor que
    #: prova ser um modelo. Sem espera, a segunda pergunta de uma sequência caía
    #: em heurística — texto inventado — porque a janela ainda não tinha aberto.
    #: 70 s cobre a janela de 60 s com margem para o relógio.
    #:
    #: Só se aplica a provedores SEM CHAVE: um provedor com quota esgotada deve
    #: passar ao seguinte, porque aí a espera bloqueia sem garantir nada.
    llm_espera_max_s: float = 70.0

    # ------------------------------------------------- brain (Fase 1, V2)
    # Cérebro resiliente: backend/brain/router.py. Todas as chaves via env,
    # nunca commitadas. Sem chave, os provedores com chave ficam "down" e o
    # router cai no motor local — nunca inventa que está online.
    brain_enabled: bool = True
    #: Penalização passiva após Timeout/RateLimit/5xx (e, por decisão
    #: documentada, após qualquer falha do provedor): 10 minutos.
    brain_degrade_seconds: int = 600
    #: Sonda activa que pode reactivar um provedor degradado: a cada 5 min.
    brain_probe_interval_seconds: int = 300
    #: OVHcloud AI Endpoints — anónimo real (2 RPM/IP/modelo), sem chave.
    #: Com chave (opcional) o limite sobe; a chave nunca é obrigatória.
    brain_ovh_model: str = "Olala-v1.0-mini-7A1B"
    brain_ovh_api_key: str = ""
    #: Kilo Gateway — ATENÇÃO: não é keyless. Exige KILO_API_KEY + créditos
    #: (sem saldo devolve 402). Fica na ordem keyless por pedido da missão,
    #: mas marcado requires_key=True no router. Sem chave, fica "down".
    brain_kilo_model: str = "kilo-auto/free"
    kilo_api_key: str = ""
    #: AI Horde (OpenAI-compatível) — anónimo com a chave pública 0000000000.
    #: Lento (2-30 s, workers voluntários): o circuit-breaker é essencial.
    brain_horde_model: str = "koboldcpp/Fimbulvetr-11B-v2"
    brain_horde_api_key: str = ""

    # ------------------------------------------------- persistência (Fase 2)
    # Postgres do Supabase via PostgREST. Sem URL/chave o cofre fica local
    # (comportamento antigo, 740 testes intactos). A chave é de serviço: só
    # existe no backend e no GitHub Secrets, nunca no APK.
    supabase_url: str = ""
    supabase_service_key: str = ""
    supabase_cofre_ativo: bool = True
    #: URL pública do backend no host fixo (ex.: https://automaton.onrender.com).
    #: Vazia = ainda não há host; o APK e as sondas usam o endereço que tiverem.
    host_base_url: str = ""

    # -------------------------------------------------------- observabilidade
    langfuse_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://langfuse:3000"

    # ---------------------------------------------------------------- telegram
    telegram_bot_token: str = ""
    telegram_allowed_chat_ids: List[str] = field(default_factory=list)
    telegram_polling_enabled: bool = False

    # ---------------------------------------------------------------- segurança
    llm_guard_enabled: bool = True
    llm_guard_fail_closed: bool = True
    prompt_injection_block_score: float = 0.85
    max_untrusted_content_chars: int = 12_000

    # ------------------------------------------------------------ scout / web
    crawl4ai_enabled: bool = False
    gpt_researcher_enabled: bool = False
    scout_sources: List[str] = field(default_factory=list)
    scout_interval_minutes: int = 360
    scout_user_agent: str = "AutomatonHoldingBot/1.0 (+research)"

    # --------------------------------------------------------------- validação
    smoke_min_clicks: int = 25
    smoke_min_conversion_rate: float = 0.04
    smoke_min_days: int = 3
    smoke_max_days: int = 7
    eval_min_score: float = 85.0
    eval_max_retries: int = 3

    # ------------------------------------------------------------ mídia / vídeo
    pexels_api_key: str = ""
    pixabay_api_key: str = ""
    ffmpeg_binary: str = "ffmpeg"
    video_output_dir: Path = field(
        default_factory=lambda: REPO_ROOT / "vault_data" / "media" / "videos"
    )
    video_target_width: int = 1080
    video_target_height: int = 1920
    video_target_fps: int = 30
    video_max_duration_seconds: int = 58
    tts_provider: str = "edge_tts"
    tts_voice_pt: str = "pt-PT-RaquelNeural"
    tts_voice_en: str = "en-US-AriaNeural"
    moneyprinter_base_url: str = "http://moneyprinter:8080"
    shortgpt_enabled: bool = False
    youtube_shorts_generator_enabled: bool = False
    # --- geração de footage/imagem por IA aberta (custo $0.00, local) -------
    genai_video_enabled: bool = False
    genai_video_order: List[str] = field(
        default_factory=lambda: ["wan22", "longcat", "kandinsky", "ltx", "sdxl"]
    )
    genai_timeout_seconds: int = 600
    wan22_endpoint: str = ""
    longcat_endpoint: str = ""
    kandinsky_endpoint: str = ""
    ltx_endpoint: str = ""
    sdxl_endpoint: str = ""
    # --- pesquisa profunda (Crawl4AI / GPT-Researcher) -----------------------
    research_max_results: int = 5
    research_timeout_seconds: int = 240
    # --- pesquisa profunda: quantos resultados o Scout deve recolher ---------
    # (o bot Telegram usa ``telegram_polling_enabled``, definido acima)

    # ------------------------------------------------------------------ negócios
    gumroad_access_token: str = ""
    gumroad_email: str = ""
    lemonsqueezy_api_key: str = ""
    lemonsqueezy_store_id: str = ""
    amazon_associate_tag: str = ""
    hotmart_affiliate_id: str = ""
    shopee_affiliate_id: str = ""
    adsense_client_id: str = ""
    wordpress_base_url: str = ""
    wordpress_app_password: str = ""
    github_token: str = ""
    github_pages_base_url: str = "https://automaton-holding.github.io"

    # ------------------------------------------------------------------ financeiro
    tax_reserve_rate: float = 0.05
    # Segredo que autentica o webhook de ENTRADA (C2B). É nosso, não da
    # Vodacom: define-se aqui e configura-se do lado dela ao registar o URL.
    # Vazio = o endpoint de confirmação de pagamentos RECUSA tudo (503). Um
    # webhook aberto que cria aprovações de venda é uma forma de encher a Mesa
    # de Aprovações com vendas que não existiram.
    mpesa_c2b_secret: str = ""
    # Reposto: a primeira versão desta alteração substituiu a linha em vez de
    # a juntar, e o `_build_settings()` passou a receber um `mpesa_base_url=`
    # que não existia no dataclass («unexpected keyword argument»). O
    # compilador não apanha isto — só o import.
    mpesa_base_url: str = "https://api.sandbox.vm.co.mz"
    mpesa_api_key: str = ""
    mpesa_public_key: str = ""
    mpesa_service_provider_code: str = ""
    mpesa_origin: str = "+258840000000"
    mpesa_initiator_identifier: str = ""
    mpesa_initiator_password: str = ""
    mpesa_security_credential: str = ""
    mpesa_receiver_msisdn: str = "+258840000000"
    mpesa_sandbox: bool = True
    emola_base_url: str = "https://api.emola.co.mz"
    emola_api_key: str = ""
    emola_merchant_code: str = ""
    emola_receiver_msisdn: str = "+258860000000"
    paypal_client_id: str = ""
    paypal_client_secret: str = ""
    paypal_mode: str = "sandbox"
    wise_api_token: str = ""
    wise_profile_id: str = ""
    wise_default_target_currency: str = "MZN"

    # --------------------------------------------------------------- RH / juiz
    hr_min_success_rate: float = 0.60
    hr_max_cost_per_success_usd: float = 0.0
    judge_min_score: float = 85.0

    # ------------------------------------------------------------------ helpers
    @property
    def vault_path(self) -> Path:
        return Path(self.vault_dir)

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    def configured_secrets(self) -> Dict[str, bool]:
        """Mapa de quais integrações têm credenciais (útil para /health)."""
        return {
            "groq": bool(self.groq_api_key),
            "gemini": bool(self.gemini_api_key),
            "github_models": bool(self.github_models_token),
            "openrouter": bool(self.openrouter_api_key),
            "ollama": bool(self.ollama_enabled),
            "langfuse": bool(self.langfuse_enabled and self.langfuse_public_key),
            "telegram": bool(self.telegram_bot_token),
            "pexels": bool(self.pexels_api_key),
            "pixabay": bool(self.pixabay_api_key),
            "genai_video": bool(self.genai_video_enabled and any([
                self.wan22_endpoint, self.longcat_endpoint,
                self.kandinsky_endpoint, self.ltx_endpoint, self.sdxl_endpoint,
            ])),
            "gumroad": bool(self.gumroad_access_token),
            "lemonsqueezy": bool(self.lemonsqueezy_api_key),
            "mpesa": bool(self.mpesa_api_key and self.mpesa_public_key),
            "emola": bool(self.emola_api_key),
            "paypal": bool(self.paypal_client_id and self.paypal_client_secret),
            "wise": bool(self.wise_api_token),
            "github": bool(self.github_token),
        }

    def safe_summary(self) -> Dict[str, object]:
        """Resumo sem segredos, para expor em endpoints públicos."""
        return {
            "app_env": self.app_env,
            "phase_caps": {
                "daily_spend_cap_usd": self.daily_spend_cap_usd,
                "per_agent_daily_cap_usd": self.per_agent_daily_cap_usd,
                "approval_threshold_usd": self.approval_threshold_usd,
            },
            "llm_provider_order": list(self.llm_provider_order),
            "llm_failover_threshold": self.llm_failover_threshold,
            "genai_video": {
                "enabled": self.genai_video_enabled,
                "order": list(self.genai_video_order),
            },
            "tts_provider": self.tts_provider,
            "integrations": self.configured_secrets(),
            "eval_min_score": self.eval_min_score,
            "kill_policy": {
                "min_traction_days": 7,
                "first_dollar_deadline_days": 21,
            },
        }



#: Sítios onde o GGUF local é procurado, por ordem. A variável de ambiente
#: `LOCAL_GGUF_PATH` continua a mandar; isto é só a rede de segurança para o
#: caso comum — o modelo foi reconstruído por `scripts/instalar_motor_local.sh`
#: (que o põe em ``~/modelos``) e o backend nunca soube onde o ir buscar.
#: Sem isto o cérebro ficava desligado em silêncio e o `/agents` dizia
#: ``sem_chave`` a falar de um modelo que não usa chave nenhuma.
_CAMINHOS_GGUF_CONHECIDOS = (
    "~/modelos/qwen3-0.6b-q4_k_m.gguf",
    "models/local/qwen3-0.6b-q4_k_m.gguf",
    "./Qwen3-0.6B-Q4_K_M.gguf",
    "~/modelos/*.gguf",
    "models/local/*.gguf",
)


def _descobrir_gguf() -> str:
    """Devolve o caminho do primeiro GGUF local que exista, ou ``""``."""
    import glob
    import os
    from pathlib import Path

    for padrao in _CAMINHOS_GGUF_CONHECIDOS:
        expandido = os.path.expanduser(padrao)
        if any(ch in expandido for ch in "*?["):
            achados = sorted(glob.glob(expandido))
            if achados:
                return achados[0]
            continue
        if Path(expandido).is_file():
            return expandido
    return ""


def _gguf_configurado() -> str:
    """``LOCAL_GGUF_PATH`` se válido; senão descoberta automática."""
    import os

    explicito = os.environ.get("LOCAL_GGUF_PATH", "").strip()
    if explicito:
        return explicito
    return _descobrir_gguf()

def _build_settings() -> Settings:
    vault_env = env_str("VAULT_DIR", "./vault_data")
    vault_dir = Path(vault_env)
    if not vault_dir.is_absolute():
        vault_dir = (REPO_ROOT / vault_dir).resolve()

    video_env = env_str("VIDEO_OUTPUT_DIR", "./vault_data/media/videos")
    video_dir = Path(video_env)
    if not video_dir.is_absolute():
        video_dir = (REPO_ROOT / video_dir).resolve()

    return Settings(
        app_env=env_str("APP_ENV", "production"),
        log_level=env_str("LOG_LEVEL", "INFO").upper(),
        timezone=env_str("TZ", "Africa/Maputo"),
        host=env_str("HOST", "0.0.0.0"),
        port=env_int("PORT", 8000, minimum=1),
        secret_key=env_str("SECRET_KEY", "insecure-development-key-change-me"),
        api_access_token=env_str("API_ACCESS_TOKEN", ""),
        ws_heartbeat_seconds=env_float("WS_HEARTBEAT_SECONDS", 25.0, minimum=0.1),
        # Vazio por omissão, não `*`: o backend não tem consumidor de browser
        # (verificado — `docs/index.html` não faz `fetch`). O APK e os
        # workflows não precisam de CORS. Um wildcard por omissão num serviço
        # com escritas autenticadas autoriza qualquer página aberta no
        # telefone a ler as respostas; vazio autoriza ninguém, e um painel
        # futuro entra por `CORS_ORIGINS` sem se tocar no código.
        cors_origins=env_list("CORS_ORIGINS", []),
        vault_dir=vault_dir,
        daily_spend_cap_usd=env_float("DAILY_SPEND_CAP_USD", 0.0, minimum=0.0),
        per_agent_daily_cap_usd=env_float("PER_AGENT_DAILY_CAP_USD", 0.0, minimum=0.0),
        approval_threshold_usd=env_float("APPROVAL_THRESHOLD_USD", 5.0, minimum=0.0),
        base_currency=env_str("BASE_CURRENCY", "USD"),
        usd_mzn_rate=env_float("USD_MZN_RATE", 63.5, minimum=0.01),
        payment_webhook_secret=env_str("PAYMENT_WEBHOOK_SECRET"),
        servidor_replica_repo=env_str("SERVIDOR_REPLICA_REPO"),
        servidor_replica_ramo=env_str("SERVIDOR_REPLICA_RAMO", "estado-servidor"),
        servidor_autonomo_ativo=env_bool("SERVIDOR_AUTONOMO_ATIVO", False),
        groq_api_key=env_str("GROQ_API_KEY"),
        groq_model_reasoning=env_str("GROQ_MODEL_REASONING", "openai/gpt-oss-120b"),
        groq_model_fast=env_str("GROQ_MODEL_FAST", "qwen/qwen3-27b"),
        groq_rpm_limit=env_int("GROQ_RPM_LIMIT", 30, minimum=1),
        groq_rpd_limit=env_int("GROQ_RPD_LIMIT", 1000, minimum=1),
        groq_tpd_limit=env_int("GROQ_TPD_LIMIT", 200_000, minimum=1),
        gemini_api_key=env_str("GEMINI_API_KEY"),
        gemini_model=env_str("GEMINI_MODEL", "gemini-2.5-flash"),
        gemini_rpm_limit=env_int("GEMINI_RPM_LIMIT", 10, minimum=1),
        gemini_rpd_limit=env_int("GEMINI_RPD_LIMIT", 250, minimum=1),
        gemini_tpd_limit=env_int("GEMINI_TPD_LIMIT", 250_000, minimum=1),
        # Qualquer uma das duas serve: GITHUB_MODELS_TOKEN (explícita) ou o
        # GITHUB_TOKEN que o Actions já injeta. Sem chave nova, o cron passa a
        # ter um LLM real.
        github_models_token=env_str(
            "GITHUB_MODELS_TOKEN", env_str("GITHUB_TOKEN", "")
        ),
        github_models_model=env_str("GITHUB_MODELS_MODEL", "gpt-4o-mini"),
        github_models_enabled=env_bool("GITHUB_MODELS_ENABLED", True),
        github_models_rpm_limit=env_int("GITHUB_MODELS_RPM_LIMIT", 10, minimum=1),
        github_models_rpd_limit=env_int("GITHUB_MODELS_RPD_LIMIT", 150, minimum=1),
        openrouter_api_key=env_str("OPENROUTER_API_KEY"),
        openrouter_model=env_str(
            "OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"
        ),
        openrouter_rpm_limit=env_int("OPENROUTER_RPM_LIMIT", 20, minimum=1),
        openrouter_rpd_limit=env_int("OPENROUTER_RPD_LIMIT", 50, minimum=1),
        openrouter_rpd_limit_upgraded=env_int(
            "OPENROUTER_RPD_LIMIT_UPGRADED", 1000, minimum=1
        ),
        ollama_base_url=env_str("OLLAMA_BASE_URL", "http://localhost:11434"),
        ollama_model=env_str("OLLAMA_MODEL", "llama3.2:3b"),
        ollama_enabled=env_bool("OLLAMA_ENABLED", False),
        letreiro_activo=env_bool("LETREIRO_ACTIVO", True),
        llm_sem_chave_ativo=env_bool("LLM_SEM_CHAVE_ATIVO", True),
        llm_cassettes_mode=env_str("LLM_CASSETTES_MODE", "desligado"),
        local_gguf_path=_gguf_configurado(),
        local_gguf_ctx=env_int("LOCAL_GGUF_CTX", 2048),
        kokoro_modelo_onnx=env_str("KOKORO_MODELO_ONNX", "models/kokoro/kokoro-q8.onnx"),
        kokoro_vozes_dir=env_str("KOKORO_VOZES_DIR", "models/kokoro/voices"),
        kokoro_idioma_espeak=env_str("KOKORO_IDIOMA_ESPEAK", "pt-br"),
        local_gguf_threads=env_int("LOCAL_GGUF_THREADS", 2),
        llm_provider_order=env_list(
            "LLM_PROVIDER_ORDER",
            # Duas cópias da lista já causaram um provider invisível: o
            # default do dataclass e este env_str. Mantêm-se iguais.
            # Os sem chave entram antes do `local` (heurístico): se existe um
            # modelo real grátis, ele é melhor do que reorganizar palavras.
            # Depois do Ollama/GGUF, que não têm limite de pedidos.
            ["groq", "gemini", "local_gguf", "ollama", "pollinations",
             "llm7", "github_models", "openrouter", "local"],
        ),
        llm_failover_threshold=env_float("LLM_FAILOVER_THRESHOLD", 0.85),
        llm_espera_max_s=env_float("LLM_ESPERA_MAX_S", 70.0),
        brain_enabled=env_bool("BRAIN_ENABLED", True),
        brain_degrade_seconds=env_int("BRAIN_DEGRADE_SECONDS", 600, minimum=60),
        brain_probe_interval_seconds=env_int(
            "BRAIN_PROBE_INTERVAL_SECONDS", 300, minimum=30
        ),
        brain_ovh_model=env_str("BRAIN_OVH_MODEL", "Olala-v1.0-mini-7A1B"),
        brain_ovh_api_key=env_str("BRAIN_OVH_API_KEY"),
        brain_kilo_model=env_str("BRAIN_KILO_MODEL", "kilo-auto/free"),
        kilo_api_key=env_str("KILO_API_KEY"),
        brain_horde_model=env_str(
            "BRAIN_HORDE_MODEL", "koboldcpp/Fimbulvetr-11B-v2"
        ),
        brain_horde_api_key=env_str("BRAIN_HORDE_API_KEY"),
        supabase_url=env_str("SUPABASE_URL"),
        supabase_service_key=env_str("SUPABASE_SERVICE_KEY"),
        supabase_cofre_ativo=env_bool("SUPABASE_COFRE_ATIVO", True),
        host_base_url=env_str("AUTOMATON_BASE_URL"),
        langfuse_enabled=env_bool("LANGFUSE_ENABLED", False),
        langfuse_public_key=env_str("LANGFUSE_PUBLIC_KEY"),
        langfuse_secret_key=env_str("LANGFUSE_SECRET_KEY"),
        langfuse_host=env_str("LANGFUSE_HOST", "http://langfuse:3000"),
        telegram_bot_token=env_str("TELEGRAM_BOT_TOKEN"),
        telegram_allowed_chat_ids=env_list("TELEGRAM_ALLOWED_CHAT_IDS", []),
        telegram_polling_enabled=env_bool("TELEGRAM_POLLING_ENABLED", False),
        llm_guard_enabled=env_bool("LLM_GUARD_ENABLED", True),
        llm_guard_fail_closed=env_bool("LLM_GUARD_FAIL_CLOSED", True),
        prompt_injection_block_score=env_float(
            "PROMPT_INJECTION_BLOCK_SCORE", 0.85, minimum=0.0
        ),
        max_untrusted_content_chars=env_int(
            "MAX_UNTRUSTED_CONTENT_CHARS", 12_000, minimum=500
        ),
        crawl4ai_enabled=env_bool("CRAWL4AI_ENABLED", False),
        gpt_researcher_enabled=env_bool("GPT_RESEARCHER_ENABLED", False),
        scout_sources=env_list(
            "SCOUT_SOURCES",
            [
                # Fontes com implementação real. As quatro que aqui estavam
                # (`gumroad`, `appsumo`, `youtube_trending`, `tiktok_creative`)
                # não tinham uma única linha de código: o `scan_sources` nunca
                # as tratava e o diagnóstico culpava a falta de Crawl4AI. Um
                # ciclo com metade das fontes a fingir não é um ciclo.
                "github_trending",
                "github_bounties",   # pagamento DECLARADO, não inferido
                "reddit_sideproject",
                "reddit_entrepreneur",
                "reddit_passiveincome",
            ],
        ),
        scout_interval_minutes=env_int("SCOUT_INTERVAL_MINUTES", 360, minimum=30),
        scout_user_agent=env_str("SCOUT_USER_AGENT", "AutomatonHoldingBot/1.0 (+research)"),
        smoke_min_clicks=env_int("SMOKE_MIN_CLICKS", 25, minimum=1),
        smoke_min_conversion_rate=env_float(
            "SMOKE_MIN_CONVERSION_RATE", 0.04, minimum=0.0
        ),
        smoke_min_days=env_int("SMOKE_MIN_DAYS", 3, minimum=1),
        smoke_max_days=env_int("SMOKE_MAX_DAYS", 7, minimum=1),
        eval_min_score=env_float("EVAL_MIN_SCORE", 85.0, minimum=0.0),
        eval_max_retries=env_int("EVAL_MAX_RETRIES", 3, minimum=1),
        pexels_api_key=env_str("PEXELS_API_KEY"),
        pixabay_api_key=env_str("PIXABAY_API_KEY"),
        ffmpeg_binary=env_str("FFMPEG_BINARY", "ffmpeg"),
        video_output_dir=video_dir,
        video_target_width=env_int("VIDEO_TARGET_WIDTH", 1080, minimum=16),
        video_target_height=env_int("VIDEO_TARGET_HEIGHT", 1920, minimum=16),
        video_target_fps=env_int("VIDEO_TARGET_FPS", 30, minimum=1),
        video_max_duration_seconds=env_int(
            "VIDEO_MAX_DURATION_SECONDS", 58, minimum=5
        ),
        tts_provider=env_str("TTS_PROVIDER", "edge_tts"),
        tts_voice_pt=env_str("TTS_VOICE_PT", "pt-PT-RaquelNeural"),
        tts_voice_en=env_str("TTS_VOICE_EN", "en-US-AriaNeural"),
        moneyprinter_base_url=env_str("MONEYPRINTER_BASE_URL", "http://moneyprinter:8080"),
        shortgpt_enabled=env_bool("SHORTGPT_ENABLED", False),
        youtube_shorts_generator_enabled=env_bool(
            "YOUTUBE_SHORTS_GENERATOR_ENABLED", False
        ),
        genai_video_enabled=env_bool("GENAI_VIDEO_ENABLED", False),
        genai_video_order=env_list(
            "GENAI_VIDEO_ORDER", ["wan22", "longcat", "kandinsky", "ltx", "sdxl"]
        ),
        genai_timeout_seconds=env_int("GENAI_TIMEOUT_SECONDS", 600, minimum=30),
        wan22_endpoint=env_str("WAN22_ENDPOINT"),
        longcat_endpoint=env_str("LONGCAT_ENDPOINT"),
        kandinsky_endpoint=env_str("KANDINSKY_ENDPOINT"),
        ltx_endpoint=env_str("LTX_ENDPOINT"),
        sdxl_endpoint=env_str("SDXL_ENDPOINT"),
        research_max_results=env_int("RESEARCH_MAX_RESULTS", 5, minimum=1),
        research_timeout_seconds=env_int("RESEARCH_TIMEOUT_SECONDS", 240, minimum=30),
        gumroad_access_token=env_str("GUMROAD_ACCESS_TOKEN"),
        gumroad_email=env_str("GUMROAD_EMAIL"),
        lemonsqueezy_api_key=env_str("LEMONSQUEEZY_API_KEY"),
        lemonsqueezy_store_id=env_str("LEMONSQUEEZY_STORE_ID"),
        amazon_associate_tag=env_str("AMAZON_ASSOCIATE_TAG"),
        hotmart_affiliate_id=env_str("HOTMART_AFFILIATE_ID"),
        shopee_affiliate_id=env_str("SHOPEE_AFFILIATE_ID"),
        adsense_client_id=env_str("ADSENSE_CLIENT_ID"),
        wordpress_base_url=env_str("WORDPRESS_BASE_URL"),
        wordpress_app_password=env_str("WORDPRESS_APP_PASSWORD"),
        github_token=env_str("GITHUB_TOKEN"),
        github_pages_base_url=env_str(
            "GITHUB_PAGES_BASE_URL", "https://automaton-holding.github.io"
        ),
        tax_reserve_rate=env_float("TAX_RESERVE_RATE", 0.05, minimum=0.0),
        mpesa_c2b_secret=env_str("MPESA_C2B_SECRET"),
        mpesa_base_url=env_str("MPESA_BASE_URL", "https://api.sandbox.vm.co.mz"),
        mpesa_api_key=env_str("MPESA_API_KEY"),
        mpesa_public_key=env_str("MPESA_PUBLIC_KEY"),
        mpesa_service_provider_code=env_str("MPESA_SERVICE_PROVIDER_CODE"),
        mpesa_origin=env_str("MPESA_ORIGIN", "+258840000000"),
        mpesa_initiator_identifier=env_str("MPESA_INITIATOR_IDENTIFIER"),
        mpesa_initiator_password=env_str("MPESA_INITIATOR_PASSWORD"),
        mpesa_security_credential=env_str("MPESA_SECURITY_CREDENTIAL"),
        mpesa_receiver_msisdn=env_str("MPESA_RECEIVER_MSISDN", "+258840000000"),
        mpesa_sandbox=env_bool("MPESA_SANDBOX", True),
        emola_base_url=env_str("EMOLA_BASE_URL", "https://api.emola.co.mz"),
        emola_api_key=env_str("EMOLA_API_KEY"),
        emola_merchant_code=env_str("EMOLA_MERCHANT_CODE"),
        emola_receiver_msisdn=env_str("EMOLA_RECEIVER_MSISDN", "+258860000000"),
        paypal_client_id=env_str("PAYPAL_CLIENT_ID"),
        paypal_client_secret=env_str("PAYPAL_CLIENT_SECRET"),
        paypal_mode=env_str("PAYPAL_MODE", "sandbox"),
        wise_api_token=env_str("WISE_API_TOKEN"),
        wise_profile_id=env_str("WISE_PROFILE_ID"),
        wise_default_target_currency=env_str("WISE_DEFAULT_TARGET_CURRENCY", "MZN"),
        hr_min_success_rate=env_float("HR_MIN_SUCCESS_RATE", 0.60, minimum=0.0),
        hr_max_cost_per_success_usd=env_float(
            "HR_MAX_COST_PER_SUCCESS_USD", 0.0, minimum=0.0
        ),
        judge_min_score=env_float("JUDGE_MIN_SCORE", 85.0, minimum=0.0),
    )


settings: Settings = _build_settings()


def get_settings() -> Settings:
    """Acessor para injecção em testes/routers."""
    return settings


__all__ = [
    "REPO_ROOT",
    "Settings",
    "env_bool",
    "env_float",
    "env_int",
    "env_list",
    "env_str",
    "get_settings",
    "settings",
]
