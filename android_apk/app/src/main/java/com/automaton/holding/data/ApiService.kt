package com.automaton.holding.data

import android.util.Log
import com.automaton.holding.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import okhttp3.Call
import okhttp3.Callback
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

private const val TAG = "ApiService"

// ==========================================================================
// Modelos serializáveis — espelham exactamente os contratos do FastAPI.
//
// Regra: todos os campos opcionais/aninhados têm valor por omissão e o Json
// usa `ignoreUnknownKeys`, para que o backend possa evoluir sem quebrar APKs
// já instalados. Campos que o APK não consome ficam como [JsonElement].
// ==========================================================================

// ------------------------------------------------------------- segurança --
@Serializable
data class KillSwitchState(
    val engaged: Boolean = false,
    val reason: String = "",
    @SerialName("engaged_by") val engagedBy: String = "",
    @SerialName("engaged_at") val engagedAt: String? = null,
    @SerialName("released_at") val releasedAt: String? = null,
    val version: Int = 0,
)

@Serializable
data class KillSwitchResponse(
    val ok: Boolean = false,
    val state: KillSwitchState = KillSwitchState(),
)

// ------------------------------------------------------------ tesouraria --
@Serializable
data class Balances(
    @SerialName("tax_reserve_usd") val tax: Double = 0.0,
    @SerialName("owner_pocket_usd") val owner: Double = 0.0,
    @SerialName("savings_vault_usd") val savings: Double = 0.0,
    @SerialName("reinvestment_pool_usd") val reinvestment: Double = 0.0,
)

@Serializable
data class PhaseSplit(
    @SerialName("owner_pocket") val owner: Double = 0.10,
    @SerialName("savings_vault") val savings: Double = 0.20,
    @SerialName("reinvestment_pool") val reinvestment: Double = 0.70,
)

@Serializable
data class PhaseMeta(
    val name: String = "Lançamento",
    @SerialName("min_usd") val minUsd: Double = 0.0,
    @SerialName("max_usd") val maxUsd: Double = 1500.0,
    val split: PhaseSplit = PhaseSplit(),
    val description: String = "",
)

@Serializable
data class FxInfo(
    /**
     * Câmbio USD→MZN, ou `null` se o servidor não o publicou.
     *
     * ## Porque deixou de ter 63.5 por omissão
     *
     * O valor por omissão de um `data class` do kotlinx.serialization **não é
     * usado só quando o campo falta no JSON** — é usado sempre que o servidor
     * omite a chave. Com `= 63.5`, a app inventava um câmbio sem avisar, e a
     * partir daí todos os montantes em meticais eram calculados com um número
     * que ninguém mediu. Um ecrã de tesouro a dizer «≈ MZN 6.350» para 100 USD
     * com um câmbio de há dois anos é uma ficção com duas casas decimais.
     *
     * `null` obriga quem consome a decidir o que mostrar — e a decisão certa,
     * a que `Dinheiro.conversaoMzn` implementa, é «—».
     */
    @SerialName("usd_mzn") val usdMzn: Double? = null,
    val source: String = "",
    @SerialName("updated_at") val updatedAt: String = "",
)

@Serializable
data class PhaseThresholds(
    @SerialName("phase_2") val phase2: Double = 1500.0,
    @SerialName("phase_3") val phase3: Double = 15000.0,
)

@Serializable
data class TreasurySnapshot(
    val phase: Int = 1,
    @SerialName("computed_phase") val computedPhase: Int = 1,
    @SerialName("phase_meta") val phaseMeta: PhaseMeta = PhaseMeta(),
    val split: PhaseSplit = PhaseSplit(),
    @SerialName("balances_usd") val balancesUsd: Balances = Balances(),
    @SerialName("balances_mzn") val balancesMzn: Balances = Balances(),
    @SerialName("total_assets_usd") val totalAssetsUsd: Double = 0.0,
    @SerialName("gross_revenue_usd") val grossRevenueUsd: Double = 0.0,
    @SerialName("net_revenue_usd") val netRevenueUsd: Double = 0.0,
    @SerialName("spent_from_reinvestment_usd") val spentUsd: Double = 0.0,
    @SerialName("paid_out_usd") val paidOutUsd: Double = 0.0,
    @SerialName("monthly_revenue_usd") val monthlyRevenueUsd: Double = 0.0,
    @SerialName("phase_thresholds_usd") val thresholds: PhaseThresholds = PhaseThresholds(),
    @SerialName("distributable_owner_usd") val distributableOwnerUsd: Double = 0.0,
    @SerialName("tax_reserve_rate") val taxReserveRate: Double = 0.05,
)

@Serializable
data class PayoutChannel(
    val label: String = "",
    val available: Boolean = false,
    val mode: String = "dry_run",
    @SerialName("missing_config") val missingConfig: List<String> = emptyList(),
)

@Serializable
data class ChannelsStatus(
    val channels: Map<String, PayoutChannel> = emptyMap(),
    val fx: FxInfo = FxInfo(),
    @SerialName("owner_pocket_usd") val ownerPocketUsd: Double = 0.0,
    @SerialName("generated_at") val generatedAt: String = "",
)

@Serializable
data class TreasuryResponse(
    val snapshot: TreasurySnapshot = TreasurySnapshot(),
    val channels: ChannelsStatus = ChannelsStatus(),
)

/**
 * Estado do PayPal, tal como `GET /paypal` o devolve.
 *
 * `sacarParaMocambique` não é um detalhe técnico: é o aviso de que a PayPal
 * não transfere saldo para bancos moçambicanos. Aparece na app porque o
 * utilizador tem de o saber **antes** de receber dinheiro que não consegue
 * tirar de lá.
 */
@Serializable
data class PayPalStatus(
    val configurado: Boolean = false,
    val modo: String = "sandbox",
    val faltam: List<String> = emptyList(),
    @SerialName("sdk_oficial_instalado") val sdkOficialInstalado: Boolean = false,
    @SerialName("toolkit_instalado") val toolkitInstalado: Boolean = false,
    @SerialName("ferramentas_do_agente") val ferramentasDoAgente: Int = 0,
    val moedas: List<String> = emptyList(),
    val receber: String = "",
    @SerialName("sacar_para_mocambique") val sacarParaMocambique: String = "",
)

/** Uma ferramenta do toolkit oficial da PayPal, exposta a agentes de IA. */
@Serializable
data class PayPalTool(
    val metodo: String = "",
    val nome: String = "",
    val descricao: String = "",
)

@Serializable
data class PayPalToolsResponse(
    val total: Int = 0,
    val ferramentas: List<PayPalTool> = emptyList(),
    val nota: String = "",
)

/** Resposta de `POST /paypal/cobrancas`. `dryRun` significa: nada aconteceu. */
@Serializable
data class CobrancaResponse(
    val ok: Boolean = false,
    @SerialName("order_id") val orderId: String = "",
    val status: String = "",
    @SerialName("approval_url") val approvalUrl: String = "",
    @SerialName("amount_usd") val amountUsd: Double = 0.0,
    val currency: String = "USD",
    @SerialName("dry_run") val dryRun: Boolean = false,
    val pago: Boolean = false,
    val message: String = "",
)

@Serializable
data class QuoteResponse(
    val usd: Double = 0.0,
    val rate: Double = 0.0,
    val mzn: Double = 0.0,
    @SerialName("reference_note") val referenceNote: String = "",
)

@Serializable
data class CobrancaBody(
    @SerialName("valor_usd") val valorUsd: Double,
    val descricao: String,
)

@Serializable
data class ReservePayoutBody(
    @SerialName("amount_usd") val amountUsd: Double,
    val channel: String,
    val destination: String = "",
    val reason: String = "",
)

@Serializable
data class ReserveResponse(
    val ok: Boolean = false,
    @SerialName("approval_id") val approvalId: String = "",
    val quote: QuoteResponse = QuoteResponse(),
    @SerialName("next_step") val nextStep: String = "",
)

// ------------------------------------------------------------ aprovações --
@Serializable
data class ApprovalItem(
    val id: String,
    val title: String = "",
    val kind: String = "custom",
    @SerialName("amount_usd") val amountUsd: Double = 0.0,
    val priority: String = "normal",
    val status: String = "pending",
    val reason: String = "",
    @SerialName("requested_by") val requestedBy: String = "",
    val metadata: JsonObject? = null,
    @SerialName("created_at") val createdAt: String = "",
    @SerialName("expires_at") val expiresAt: String = "",
    @SerialName("biometric_verified") val biometricVerified: Boolean = false,
    @SerialName("batch_id") val batchId: String = "",
    @SerialName("execution_result") val executionResult: JsonObject? = null,
)

@Serializable
data class ApprovalDeck(
    @SerialName("pending_count") val pendingCount: Int = 0,
    @SerialName("critical_count") val criticalCount: Int = 0,
    @SerialName("total_pending_usd") val totalPendingUsd: Double = 0.0,
    val critical: List<ApprovalItem> = emptyList(),
    val batches: Map<String, List<ApprovalItem>> = emptyMap(),
    @SerialName("generated_at") val generatedAt: String = "",
)

@Serializable
data class ApprovalsResponse(
    val items: List<ApprovalItem> = emptyList(),
    val deck: ApprovalDeck = ApprovalDeck(),
)

@Serializable
data class TokenBody(val token: String)

@Serializable
data class RegistoDeDispositivo(
    val ok: Boolean = false,
    val dispositivos: Int = 0,
)

@Serializable
data class DecideBody(
    val approve: Boolean,
    @SerialName("biometric_verified") val biometricVerified: Boolean,
    val note: String = "",
)

@Serializable
data class DecideResponse(
    val ok: Boolean = false,
    val item: ApprovalItem? = null,
    val execution: JsonElement? = null,
)

// ------------------------------------------------------------- esquadrões --
@Serializable
data class SquadRecord(
    val id: String,
    val name: String = "",
    val type: String = "",
    val niche: String = "",
    @SerialName("owner_agent") val ownerAgent: String = "",
    val status: String = "active",
    val views: Int = 0,
    val clicks: Int = 0,
    val conversions: Int = 0,
    @SerialName("revenue_usd") val revenueUsd: Double = 0.0,
    @SerialName("cost_usd") val costUsd: Double = 0.0,
    @SerialName("cac_usd") val cacUsd: Double? = null,
    @SerialName("ltv_usd") val ltvUsd: Double? = null,
    @SerialName("ttfd_days") val ttfdDays: Double? = null,
    @SerialName("conversion_rate") val conversionRate: Double = 0.0,
    val ctr: Double = 0.0,
    @SerialName("days_alive") val daysAlive: Double = 0.0,
    @SerialName("profit_usd") val profitUsd: Double = 0.0,
)

@Serializable
data class PortfolioSummary(
    val total: Int = 0,
    val active: Int = 0,
    val killed: Int = 0,
    val paused: Int = 0,
    @SerialName("revenue_usd") val revenueUsd: Double = 0.0,
    @SerialName("cost_usd") val costUsd: Double = 0.0,
    @SerialName("with_first_dollar") val withFirstDollar: Int = 0,
)

@Serializable
data class PortfolioResponse(
    val squads: List<SquadRecord> = emptyList(),
    val summary: PortfolioSummary = PortfolioSummary(),
    @SerialName("kill_policy") val killPolicy: JsonObject? = null,
)

@Serializable
data class KillSquadBody(
    val cause: String,
    @SerialName("biometric_verified") val biometricVerified: Boolean,
)

@Serializable
data class KillSquadResponse(
    val ok: Boolean = false,
    @SerialName("approval_id") val approvalId: String = "",
    @SerialName("squad_id") val squadId: String = "",
    val status: String = "",
    @SerialName("post_mortem") val postMortem: JsonObject? = null,
)

// ------------------------------------------------------------- governança --
@Serializable
data class HrAgent(
    val id: String,
    val calls: Int = 0,
    @SerialName("success_rate") val successRate: Double? = null,
    @SerialName("avg_judge_score") val avgJudgeScore: Double? = null,
    @SerialName("cost_usd") val costUsd: Double = 0.0,
    val tokens: Int = 0,
    @SerialName("prompt_version") val promptVersion: Int = 1,
    val rewrites: Int = 0,
    @SerialName("last_review") val lastReview: String = "",
    val status: String = "active",
)

@Serializable
data class HrSummary(
    @SerialName("total_agents") val totalAgents: Int = 0,
    @SerialName("needing_attention") val needingAttention: Int = 0,
    @SerialName("total_tokens") val totalTokens: Int = 0,
    @SerialName("total_cost_usd") val totalCostUsd: Double = 0.0,
)

@Serializable
data class HrReport(
    val agents: List<HrAgent> = emptyList(),
    val summary: HrSummary = HrSummary(),
)

@Serializable
data class AccountingPayload(
    val treasury: JsonElement? = null,
    val portfolio: JsonElement? = null,
    @SerialName("ledger_audit") val ledgerAudit: JsonObject? = null,
    @SerialName("monthly_revenue_usd") val monthlyRevenueUsd: Double = 0.0,
    val phase: Int = 1,
    @SerialName("tax_rate") val taxRate: Double = 0.05,
    @SerialName("tax_reserve_usd") val taxReserveUsd: Double = 0.0,
)

@Serializable
data class LegalReport(
    @SerialName("tools_available") val toolsAvailable: Map<String, Boolean> = emptyMap(),
    @SerialName("allowed_licenses") val allowedLicenses: List<String> = emptyList(),
    @SerialName("forbidden_licenses") val forbiddenLicenses: List<String> = emptyList(),
    @SerialName("forbidden_packages") val forbiddenPackages: List<String> = emptyList(),
    @SerialName("recent_audits") val recentAudits: JsonElement? = null,
)

@Serializable
data class JudgeReport(
    val threshold: Double = 85.0,
    @SerialName("total_evaluations") val totalEvaluations: Int = 0,
    val passed: Int = 0,
    val failed: Int = 0,
    @SerialName("pass_rate") val passRate: Double = 0.0,
    @SerialName("average_score") val averageScore: Double? = null,
    @SerialName("by_content_type") val byContentType: JsonElement? = null,
)

@Serializable
data class GovernanceResponse(
    val hr: HrReport = HrReport(),
    val accounting: AccountingPayload = AccountingPayload(),
    val legal: LegalReport = LegalReport(),
    val judge: JudgeReport = JudgeReport(),
    val cemetery: JsonElement? = null,
)

// --------------------------------------------------------------- agentes --
@Serializable
data class BridgeInfo(
    val mode: String = "nativo",
    @SerialName("crewai_installed") val crewaiInstalled: Boolean = false,
    @SerialName("native_engine") val nativeEngine: String = "",
    val providers: List<String> = emptyList(),
    /**
     * Falso quando o único «provider» é o stub heurístico.
     *
     * O backend só passou a enviar isto depois de se descobrir que o ecrã
     * mostrava «MOTOR DE IA · ONLINE» num servidor sem GGUF, onde a
     * «resposta» era a pergunta reorganizada. Valor por omissão `false`:
     * na dúvida, não afirmar que há um modelo.
     */
    @SerialName("tem_modelo") val temModelo: Boolean = false,
    @SerialName("motor_real") val motorReal: String = "",
    @SerialName("modelos_disponiveis") val modelosDisponiveis: List<String> = emptyList(),
) {
    /**
     * «ONLINE» só se houver mesmo um modelo. Um stub que responde não é
     * uma IA online — é uma calculadora a falar.
     */
    val iaReal: Boolean get() = temModelo && modelosDisponiveis.isNotEmpty()
}

/**
 * Um agente declarado em `agents.yaml`, tal como `/agents` o devolve.
 *
 * Antes o catálogo era só `bridge`/`validation`/`llm` e esta lista era
 * descartada: o backend enviava 17 agentes e a app mostrava zero. O campo
 * `agents` do JSON não tinha destino e o kotlinx.serialization não se queixa
 * de campos a mais — falhava em silêncio, que é a pior forma de falhar.
 */
@Serializable
data class AgentSpecDto(
    val id: String = "",
    val role: String = "",
    val goal: String = "",
    @SerialName("llm_tier") val llmTier: String = "",
    val tools: List<String> = emptyList(),
    val guards: List<String> = emptyList(),
)

@Serializable
data class AiCatalog(
    val bridge: BridgeInfo = BridgeInfo(),
    val validation: JsonObject? = null,
    val llm: JsonObject? = null,
    val agents: List<AgentSpecDto> = emptyList(),
    // `/agents` devolve `tasks` como LISTA (não objecto). Declarado como
    // JsonObject, o kotlinx.serialization rebentava a descodificar o catálogo
    // inteiro — e o ecrã da Diretoria aparecia vazio, sem erro visível, porque
    // a falha ficava no Result.
    val tasks: List<JsonObject> = emptyList(),
    /**
     * Portões de eliminação. Vem de `/squads/scout/portoes`.
     *
     * Nullable e com omissão `null` para os servidores antigos continuarem a
     * descodificar: um campo novo obrigatório partiria o catálogo inteiro, e
     * já se viu nesta sessão o que isso faz ao ecrã (a Diretoria fica vazia
     * sem dizer porquê).
     */
    val portoes: PortoesDto? = null,
)

/** Os seis portões e o resultado da última varredura. */
@Serializable
data class PortoesDto(
    val limiar: Int = 8,
    val resumo: PortoesResumoDto? = null,
    val amostra: List<PortaoAmostraDto> = emptyList(),
)

@Serializable
data class PortoesResumoDto(
    val avaliadas: Int = 0,
    val aprovadas: Int = 0,
    val eliminadas: Int = 0,
)

@Serializable
data class PortaoAmostraDto(
    val title: String = "",
    val demand_score: Double = 0.0,
    val veredicto: PortaoVeredictoDto? = null,
)

@Serializable
data class PortaoVeredictoDto(
    val aprovada: Boolean = false,
    val total: Int = 0,
    val resumo: String = "",
)

// ------------------------------------------------------------- validação --
@Serializable
data class ValidationSummary(
    val total: Int = 0,
    val running: Int = 0,
    val passed: Int = 0,
    val failed: Int = 0,
    @SerialName("total_clicks") val totalClicks: Int = 0,
    @SerialName("total_signups") val totalSignups: Int = 0,
    @SerialName("overall_conversion") val overallConversion: Double = 0.0,
    @SerialName("production_unlocked") val productionUnlocked: Int = 0,
)

@Serializable
data class ValidationPayload(
    val summary: ValidationSummary = ValidationSummary(),
    val thresholds: JsonObject? = null,
    val active: List<JsonElement> = emptyList(),
)

@Serializable
data class ValidationReport(
    val report: ValidationPayload = ValidationPayload(),
    val tests: List<JsonElement> = emptyList(),
)

// ------------------------------------------------------------------ ciclo --
@Serializable
data class CycleStep(
    val step: String = "",
    val status: String = "",
    val detail: JsonElement? = null,
)

@Serializable
data class CycleRecord(
    @SerialName("cycle_id") val cycleId: String = "",
    val status: String = "",
    val summary: String = "",
    @SerialName("started_at") val startedAt: String = "",
    @SerialName("finished_at") val finishedAt: String = "",
    @SerialName("duration_seconds") val durationSeconds: Double = 0.0,
    val steps: List<CycleStep> = emptyList(),
    val errors: List<JsonElement> = emptyList(),
)

@Serializable
data class CycleRunBody(
    @SerialName("force_scan") val forceScan: Boolean = false,
    val produce: Boolean = true,
)

// ----------------------------------------------------------------- sistema --
@Serializable
data class TreasuryCounters(
    val phase: Int = 1,
    @SerialName("phase_name") val phaseName: String = "",
    @SerialName("total_assets_usd") val totalAssetsUsd: Double = 0.0,
    @SerialName("monthly_revenue_usd") val monthlyRevenueUsd: Double = 0.0,
    @SerialName("balances_usd") val balancesUsd: Balances = Balances(),
)

@Serializable
data class ApprovalsCounters(
    val pending: Int = 0,
    val critical: Int = 0,
    @SerialName("pending_usd") val pendingUsd: Double = 0.0,
)

@Serializable
data class SystemStatusResponse(
    @SerialName("kill_switch") val killSwitch: KillSwitchState = KillSwitchState(),
    val treasury: TreasuryCounters = TreasuryCounters(),
    val portfolio: PortfolioSummary = PortfolioSummary(),
    val approvals: ApprovalsCounters = ApprovalsCounters(),
    val validation: ValidationSummary = ValidationSummary(),
    @SerialName("last_cycle") val lastCycle: CycleRecord? = null,
)

/**
 * `/api/brain/status` — o cérebro novo (backend/brain/router.py).
 *
 * Regra que este modelo respeita: **nunca inventa um estado**. `verified`
 * chega a `false` quando o provedor está `healthy` por nunca ter falhado, e
 * a app tem de mostrar a diferença entre «saudável» e «provado» — foi uma
 * decisão explícita do blueprint (§0): `healthy` ≠ `provado`.
 */
@Serializable
data class BrainStatus(
    @SerialName("generated_at") val generatedAt: String = "",
    val providers: List<BrainProvider> = emptyList(),
    val summary: BrainSummary = BrainSummary(),
    val routing: BrainRouting = BrainRouting(),
)

@Serializable
data class BrainProvider(
    val name: String = "",
    /** keyless | free | local */
    val tier: String = "",
    val configured: Boolean = false,
    /** healthy | degraded | down */
    val state: String = "down",
    val reason: String = "",
    val model: String = "",
    @SerialName("latency_ms_last") val latencyMsLast: Int? = null,
    @SerialName("success_rate_24h") val successRate24h: Double? = null,
    @SerialName("calls_24h") val calls24h: Int = 0,
    val verified: Boolean = false,
    @SerialName("last_error") val lastError: String? = null,
)

@Serializable
data class BrainSummary(
    val healthy: Int = 0,
    val degraded: Int = 0,
    val down: Int = 0,
    @SerialName("tem_modelo") val temModelo: Boolean = false,
    @SerialName("modelos_disponiveis") val modelosDisponiveis: List<String> = emptyList(),
    @SerialName("verificados") val verificados: List<String> = emptyList(),
    val nota: String = "",
)

@Serializable
data class BrainRouting(
    val fast: List<String> = emptyList(),
    val reasoning: List<String> = emptyList(),
)

@Serializable
data class HealthResponse(
    val status: String = "unknown",
    val version: String = "",
    val env: String = "",
    @SerialName("kill_switch") val killSwitch: KillSwitchState = KillSwitchState(),
)

/** Evento do bus em tempo real (`/ws/live`). */
@Serializable
data class LiveEvent(
    val sequence: Long = 0,
    val type: String = "",
    val agent: String = "",
    val level: String = "info",
    val message: String = "",
    @SerialName("ts") val timestamp: String = "",
    val payload: JsonElement? = null,
)

@Serializable
data class KillSwitchBody(val reason: String)

// ==========================================================================
// Cliente REST + WebSocket
// ==========================================================================
class ApiService(
    baseUrl: String = BuildConfig.BASE_URL.trimEnd('/'),
    token: String = BuildConfig.API_TOKEN,
) {
    /**
     * Endereço e token são mutáveis: o utilizador configura-os no telefone
     * (ecrã de ligação) e a app reabre o stream com o novo valor, sem
     * reinstalar nada. Tudo o que usa estes campos lê-os no momento da
     * chamada, por isso a troca é atómica do ponto de vista do chamador.
     */
    @Volatile
    var baseUrl: String = baseUrl.trimEnd('/')
        private set

    @Volatile
    var token: String = token
        private set

    /**
     * Uma cópia deste cliente com outro endereço/token, para PROVAR credenciais
     * sem mexer no que a app está a usar. Se a prova falhar, o serviço real
     * fica como estava — uma sonda nunca deixa a app pior do que a encontrou.
     */
    fun comCredenciais(url: String, novoToken: String): ApiService =
        ApiService(baseUrl = url, token = novoToken)

    /**
     * Impressão do token em uso, para comparar com `token_exigido` do
     * `/health`. Mesmo algoritmo do backend e dos scripts: sha256 em
     * hexadecimal, primeiros 12 caracteres.
     */
    fun impressaoDoToken(): String = impressao(token)

    fun reconfigurar(novoBaseUrl: String, novoToken: String) {
        baseUrl = novoBaseUrl.trim().trimEnd('/')
        token = novoToken.trim()
        Log.i(TAG, "ApiService reconfigurado para $baseUrl")
    }

    val json: Json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
        explicitNulls = false
        isLenient = true
    }

    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(90, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        .pingInterval(20, TimeUnit.SECONDS)   // mantém o WS vivo atrás de proxies
        .retryOnConnectionFailure(true)
        .build()

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    // ------------------------------------------------------------------ REST
    /**
     * Há endereço configurado?
     *
     * Sem isto, `"$baseUrl$path"` com `baseUrl` vazio produz `/system/status`,
     * e `Request.Builder().url()` **lança** `IllegalArgumentException: Expected
     * URL scheme 'http' or 'https' but no scheme was found`. Como o
     * `requestBuilder` é chamado fora do `try` de [execute], a excepção subia
     * pela corrotina e o `CoroutineExceptionHandler` por omissão matava o
     * processo: a app abria, o ViewModel fazia `refreshAll()`, e o ecrã fechava
     * sozinho ~1 segundo depois.
     *
     * Foi exactamente o que o utilizador viu no telefone, e o que o emulador
     * reproduziu (logcat do run 47893198264):
     *
     *   FATAL EXCEPTION: main
     *   java.lang.IllegalArgumentException: Expected URL scheme 'http' or 'https'
     *     at ApiService.requestBuilder(ApiService.kt:648)
     *     at ApiService.getSystemStatus(ApiService.kt:720)
     *     at HoldingViewModel$refreshAll$1.invokeSuspend(HoldingViewModel.kt:161)
     *
     * Acontecia com o APK entregue porque o CI compila com `url=""` (não há
     * backend publicado) e o campo ficava vazio.
     */
    val temEndereco: Boolean
        get() = baseUrl.isNotBlank() && (baseUrl.startsWith("http://") || baseUrl.startsWith("https://"))

    private fun requestBuilder(path: String): Request.Builder {
        // Falha nomeada em vez de excepção de biblioteca. Quem chama trata-a
        // como qualquer outro erro de rede; o `Result.failure` chega ao ecrã
        // em vez de derrubar a app.
        if (!temEndereco) {
            throw ApiException(0, "sem endereço configurado — abra «Ligar» e escolha o servidor")
        }
        val builder = Request.Builder().url("$baseUrl$path")
        if (token.isNotBlank()) builder.header("X-Automaton-Token", token)
        builder.header("Accept", "application/json")
        return builder
    }

    private suspend fun <T> execute(
        request: Request,
        deserializer: (String) -> T,
    ): Result<T> = withContext(Dispatchers.IO) {
        try {
            val parsed = suspendCancellableCoroutine { continuation ->
                val call = client.newCall(request)
                continuation.invokeOnCancellation { call.cancel() }
                call.enqueue(object : Callback {
                    override fun onFailure(call: Call, e: IOException) {
                        if (continuation.isActive) {
                            continuation.resumeWithException(e)
                        }
                    }

                    override fun onResponse(call: Call, response: Response) {
                        response.use {
                            val body = it.body?.string().orEmpty()
                            if (!it.isSuccessful) {
                                Log.w(TAG, "HTTP ${it.code} em ${call.request().url}: $body")
                                if (continuation.isActive) {
                                    continuation.resumeWithException(
                                        ApiException(it.code, body.take(600))
                                    )
                                }
                                return
                            }
                            try {
                                val value = deserializer(body)
                                if (continuation.isActive) continuation.resume(value)
                            } catch (error: Exception) {
                                if (continuation.isActive) {
                                    continuation.resumeWithException(error)
                                }
                            }
                        }
                    }
                })
            }
            Result.success(parsed)
        } catch (error: Exception) {
            Result.failure(error)
        }
    }

    private fun bodyOf(payload: String) = payload.toRequestBody(jsonMedia)
    private val emptyBody get() = "{}".toRequestBody(jsonMedia)

    // ------------------------------------------------------------- sistema
    /**
     * O token serve para **escrever**?
     *
     * Existe porque `/health` não pede token e o APK se dava por ligado com um
     * token que o servidor recusava em tudo o que escrevia — medido em
     * 2026-12-08: Wi-Fi verde, timeline a rolar, e «token do APK inválido» ao
     * carregar em «Ciclo».
     *
     * A versão anterior disto fazia `POST /cycle/run` com corpo vazio, a
     * acreditar que os campos eram obrigatórios e que o servidor responderia
     * 422. São opcionais: `{}` é válido e **corre um ciclo a sério**. Provou-se
     * caro — a sonda equivalente criou o ciclo `cyc_20261208T101159` em
     * produção.
     *
     * Agora usa `GET /auth/verificar`, que exige o token e não tem efeitos por
     * construção. Uma verificação de credencial não pode executar a acção.
     *
     * 404 = servidor anterior a esta rota: não dá para provar. Devolve `true`
     * (não se bloqueia a ligação por falta de uma rota nova) e a escrita
     * seguinte, se falhar, acciona a re-autenticação.
     */
    suspend fun tokenAceitoParaEscrita(): Boolean = withContext(Dispatchers.IO) {
        if (!temEndereco) return@withContext false
        try {
            val pedido = requestBuilder("/auth/verificar").get().build()
            client.newCall(pedido).execute().use { resposta ->
                when (resposta.code) {
                    401, 403 -> false
                    else -> true
                }
            }
        } catch (e: Exception) {
            // Falha de rede não é prova de token errado. Não se bloqueia a
            // ligação por causa disso: o polling apanha o problema.
            Log.w(TAG, "sonda de token inconclusiva: ${e.message}")
            true
        }
    }

    suspend fun health(): Result<HealthResponse> =
        execute(requestBuilder("/health").get().build()) { text ->
            json.decodeFromString(HealthResponse.serializer(), text)
        }

    /**
     * Estado do servidor dedicado (`/api/v1/server/health`).
     *
     * Devolve o corpo inteiro como texto e deixa o ViewModel interpretá-lo: o
     * painel do servidor tem campos opcionais a mais para valer a pena fixar um
     * esquema que mudaria a cada campo novo. `ignoreUnknownKeys` não ajuda aqui
     * porque a estrutura é aninhada e variável.
     */
    suspend fun serverHealth(): Result<String> =
        execute(requestBuilder("/api/v1/server/health").get().build()) { text -> text }

    suspend fun getSystemStatus(): Result<SystemStatusResponse> =
        execute(requestBuilder("/system/status").get().build()) { text ->
            json.decodeFromString(SystemStatusResponse.serializer(), text)
        }

    // ------------------------------------------------------------ timeline
    /** Missão completa: fases, eventos e totais. */
    suspend fun timelineCurrent(): Mission =
        execute(requestBuilder("/api/timeline/current").get().build()) { text ->
            json.decodeFromString(Mission.serializer(), text)
        }.getOrThrow()

    /** Só o stepper — mais leve para o polling de 3 s. */
    suspend fun timelineFases(): TimelinePhasesResponse =
        execute(requestBuilder("/api/timeline/fases").get().build()) { text ->
            json.decodeFromString(TimelinePhasesResponse.serializer(), text)
        }.getOrThrow()

    /**
     * Stream da timeline (`/ws/timeline`). Espelha [liveEvents] mas aponta
     * para outra rota e devolve [TimelineMessage].
     */
    fun timelineStream(): Flow<TimelineMessage> = callbackFlow {
        if (!temEndereco) {
            // O `close()` com a causa faz o `collect` terminar com excepção
            // tratada no ViewModel, em vez de estourar aqui e matar o processo.
            close(ApiException(0, "sem endereço configurado"))
            return@callbackFlow
        }
        val wsUrl = baseUrl
            .replaceFirst("https://", "wss://")
            .replaceFirst("http://", "ws://") + "/ws/timeline"
        val builder = Request.Builder().url(wsUrl)
        if (token.isNotBlank()) builder.header("X-Automaton-Token", token)

        val listener = object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                Log.i(TAG, "WS timeline ligado a $wsUrl")
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    trySend(json.decodeFromString(TimelineMessage.serializer(), text))
                } catch (error: Exception) {
                    // Um heartbeat ou um tipo novo não pode fechar o stream.
                    Log.w(TAG, "Mensagem de timeline ilegível: ${error.message}")
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                Log.w(TAG, "WS timeline falhou: ${t.message}")
                close(t)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                close()
            }
        }

        val socket = client.newWebSocket(builder.build(), listener)
        awaitClose { socket.close(1000, "cliente saiu") }
    }

    // ---------------------------------------------------------- tesouraria
    suspend fun getTreasury(): Result<TreasuryResponse> =
        execute(requestBuilder("/treasury").get().build()) { text ->
            json.decodeFromString(TreasuryResponse.serializer(), text)
        }

    suspend fun reservePayout(
        amountUsd: Double,
        channel: String,
        destination: String = "",
        reason: String = "",
    ): Result<ReserveResponse> {
        val payload = json.encodeToString(
            ReservePayoutBody.serializer(),
            ReservePayoutBody(amountUsd, channel, destination, reason)
        )
        return execute(
            requestBuilder("/treasury/payouts/reserve").post(bodyOf(payload)).build()
        ) { text -> json.decodeFromString(ReserveResponse.serializer(), text) }
    }

    // ---------------------------------------------------------------- PayPal
    /**
     * Estado do PayPal. Nunca lança por falta de chaves: o backend devolve
     * `configurado=false` com a lista do que falta, e é isso que se mostra.
     */
    suspend fun getPayPalStatus(): Result<PayPalStatus> =
        execute(requestBuilder("/paypal").get().build()) { text ->
            json.decodeFromString(PayPalStatus.serializer(), text)
        }

    suspend fun getPayPalTools(): Result<PayPalToolsResponse> =
        execute(requestBuilder("/paypal/ferramentas").get().build()) { text ->
            json.decodeFromString(PayPalToolsResponse.serializer(), text)
        }

    suspend fun criarCobranca(valorUsd: Double, descricao: String): Result<CobrancaResponse> {
        val payload = json.encodeToString(
            CobrancaBody.serializer(),
            CobrancaBody(valorUsd, descricao)
        )
        return execute(requestBuilder("/paypal/cobrancas").post(bodyOf(payload)).build()) { text ->
            json.decodeFromString(CobrancaResponse.serializer(), text)
        }
    }

    // -------------------------------------------------------- notificações
    /**
     * Regista o token FCM deste telefone no backend.
     *
     * Só é chamado depois de o Presidente autorizar o serviço em segundo
     * plano. Um identificador de dispositivo enviado sem o dono saber é o
     * tipo de coisa que não se faz por conveniência.
     */
    suspend fun registarDispositivo(token: String): Result<RegistoDeDispositivo> {
        val payload = json.encodeToString(TokenBody.serializer(), TokenBody(token))
        return execute(requestBuilder("/devices").post(bodyOf(payload)).build()) { texto ->
            json.decodeFromString(RegistoDeDispositivo.serializer(), texto)
        }
    }

    // ----------------------------------------------------------- aprovações
    suspend fun getApprovals(): Result<ApprovalsResponse> =
        execute(requestBuilder("/approvals").get().build()) { text ->
            json.decodeFromString(ApprovalsResponse.serializer(), text)
        }

    suspend fun decideApproval(
        approvalId: String,
        approve: Boolean,
        biometricVerified: Boolean,
        note: String = "",
    ): Result<DecideResponse> {
        val payload = json.encodeToString(
            DecideBody.serializer(),
            DecideBody(approve, biometricVerified, note)
        )
        return execute(
            requestBuilder("/approvals/$approvalId/decide").post(bodyOf(payload)).build()
        ) { text -> json.decodeFromString(DecideResponse.serializer(), text) }
    }

    // ---------------------------------------------------------- esquadrões
    suspend fun getPortfolio(): Result<PortfolioResponse> =
        execute(requestBuilder("/squads").get().build()) { text ->
            json.decodeFromString(PortfolioResponse.serializer(), text)
        }

    suspend fun killSquad(
        squadId: String,
        cause: String,
        biometricVerified: Boolean,
    ): Result<KillSquadResponse> {
        val payload = json.encodeToString(
            KillSquadBody.serializer(),
            KillSquadBody(cause, biometricVerified)
        )
        return execute(
            requestBuilder("/squads/$squadId/kill").post(bodyOf(payload)).build()
        ) { text -> json.decodeFromString(KillSquadResponse.serializer(), text) }
    }

    // ------------------------------------------------------ cérebro (Fase 4)
    /**
     * Estado do cérebro resiliente (`/api/brain/status`).
     *
     * Rota pública — não leva token e não toca na rede do servidor: lê o
     * circuit-breaker e o registo de chamadas. O APK pode pedi-la no mesmo
     * ciclo do polling sem custo nenhum.
     */
    suspend fun getBrainStatus(): Result<BrainStatus> =
        execute(requestBuilder("/api/brain/status").get().build()) { text ->
            json.decodeFromString(BrainStatus.serializer(), text)
        }

    // --------------------------------------------------------------- agentes
    suspend fun getAgents(): Result<AiCatalog> =
        execute(requestBuilder("/agents").get().build()) { text ->
            json.decodeFromString(AiCatalog.serializer(), text)
        }

    /**
     * Pede ao backend que avalie as oportunidades pelos portões.
     *
     * O `/agents` só devolve os portões que já estejam em cache — um GET a
     * varrer o GitHub a cada polling seria uma chamada de rede a cada 15
     * segundos por cada telemóvel. Esta chamada é que faz a varredura (e
     * fica em cache 10 minutos).
     *
     * Devolve Bool para não obrigar o chamador a conhecer o modelo: o que
     * interessa é «há dados novos para ler em /agents?».
     */
    suspend fun varrerPortoes(): Result<Boolean> =
        execute(requestBuilder("/squads/scout/portoes").get().build()) { text ->
            text.contains("\"limiar\"")
        }

    // ----------------------------------------------------------- governança
    suspend fun getGovernance(): Result<GovernanceResponse> =
        execute(requestBuilder("/governance").get().build()) { text ->
            json.decodeFromString(GovernanceResponse.serializer(), text)
        }

    suspend fun getValidation(): Result<ValidationReport> =
        execute(requestBuilder("/validation").get().build()) { text ->
            json.decodeFromString(ValidationReport.serializer(), text)
        }

    // --------------------------------------------------------- kill switch
    suspend fun engageKillSwitch(reason: String): Result<KillSwitchResponse> {
        val payload = json.encodeToString(KillSwitchBody.serializer(), KillSwitchBody(reason))
        return execute(
            requestBuilder("/kill-switch/engage").post(bodyOf(payload)).build()
        ) { text -> json.decodeFromString(KillSwitchResponse.serializer(), text) }
    }

    suspend fun releaseKillSwitch(): Result<KillSwitchResponse> =
        execute(requestBuilder("/kill-switch/release").post(emptyBody).build()) { text ->
            json.decodeFromString(KillSwitchResponse.serializer(), text)
        }

    // ---------------------------------------------------------------- ciclo
    suspend fun runCycle(
        forceScan: Boolean = false,
        produce: Boolean = true,
    ): Result<CycleRecord> {
        val payload = json.encodeToString(
            CycleRunBody.serializer(),
            CycleRunBody(forceScan, produce)
        )
        return execute(
            requestBuilder("/cycle/run").post(bodyOf(payload)).build()
        ) { text -> json.decodeFromString(CycleRecord.serializer(), text) }
    }

    // ------------------------------------------------------------ WebSocket
    /**
     * Abre o stream da LiveOpsScreen. Emite cada mensagem JSON como [LiveEvent]
     * (incluindo `snapshot` e `heartbeat`). O ViewModel decide o que mostrar.
     */
    fun liveEvents(): Flow<LiveEvent> = callbackFlow {
        if (!temEndereco) {
            close(ApiException(0, "sem endereço configurado"))
            return@callbackFlow
        }
        val wsUrl = baseUrl
            .replaceFirst("https://", "wss://")
            .replaceFirst("http://", "ws://") + "/ws/live"
        val builder = Request.Builder().url(wsUrl)
        if (token.isNotBlank()) builder.header("X-Automaton-Token", token)

        val listener = object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                Log.i(TAG, "WebSocket ligado a $wsUrl")
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    trySend(json.decodeFromString(LiveEvent.serializer(), text))
                } catch (error: Exception) {
                    Log.w(TAG, "Evento ilegível: ${error.message}")
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                Log.w(TAG, "WebSocket falhou: ${t.message}")
                // Fecha o fluxo: o ViewModel reabre com backoff exponencial.
                close(t)
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                Log.i(TAG, "WebSocket fechado ($code): $reason")
                close()
            }
        }

        val socket = client.newWebSocket(builder.build(), listener)
        awaitClose { socket.close(1000, "cliente saiu") }
    }

    /** Extracção do backlog contido no evento `snapshot` do `/ws/live`. */
    fun parseSnapshotEvents(event: LiveEvent): List<LiveEvent> {
        val payload = event.payload as? JsonObject ?: return emptyList()
        val array = payload["events"] ?: return emptyList()
        return try {
            json.decodeFromString(
                kotlinx.serialization.builtins.ListSerializer(LiveEvent.serializer()),
                array.toString()
            )
        } catch (error: Exception) {
            Log.w(TAG, "Snapshot ilegível: ${error.message}")
            emptyList()
        }
    }

    /**
     * Endereço actual, para diagnóstico. O ViewModel mostra-o no ecrã de
     * ligação em vez de `BuildConfig.BASE_URL`: o que interessa ao utilizador
     * é onde a app está a tentar ligar-se *agora*.
     */
    fun endpointAtual(): String = baseUrl
}

/** Erro HTTP com o corpo devolvido pelo backend (útil para mensagens ao Presidente). */
class ApiException(val code: Int, val payload: String) :
    IOException("HTTP $code: $payload")

/**
 * Impressão de um token: sha256 em hexadecimal, primeiros 12 caracteres.
 *
 * Tem de ser **exactamente** a mesma conta do backend (`impressao_do_token`)
 * e de `scripts/publicar_ligacao.py`. Se divergirem, a app compara valores
 * diferentes, conclui «não coincide» com o token certo e recusa ligar-se —
 * um falso negativo é tão mau como não verificar nada.
 */
private fun impressao(token: String): String {
    if (token.isBlank()) return ""
    val resumo = java.security.MessageDigest.getInstance("SHA-256")
        .digest(token.toByteArray(Charsets.UTF_8))
    // Sem `String.format` e sem `joinToString` sobre bytes: os bytes em Kotlin
    // são `Byte`, que é assinado (-128..127), e `"%02x".format(byte)` imprime
    // oito dígitos em complemento para dois (ex. `ffffff8a`). Isso faria a
    // impressão do APK ter 96 caracteres em vez de 12 — diferente da do
    // backend — e a comparação diria sempre «não coincide». Um `and 0xFF`
    // converte para 0..255 antes de imprimir.
    val hex = StringBuilder(12)
    for (i in 0 until 6) {
        val b = resumo[i].toInt() and 0xFF
        hex.append("0123456789abcdef"[b shr 4])
        hex.append("0123456789abcdef"[b and 0x0F])
    }
    return hex.toString()
}
