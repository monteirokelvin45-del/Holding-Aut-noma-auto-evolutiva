package com.automaton.holding.ui

import android.app.Application
import android.content.Context
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.automaton.holding.BuildConfig
import com.automaton.holding.data.ApiException
import com.automaton.holding.data.CobrancaResponse
import com.automaton.holding.data.PayPalStatus
import com.automaton.holding.data.AiCatalog
import com.automaton.holding.data.BrainStatus
import com.automaton.holding.data.ApiService
import com.automaton.holding.data.EndpointRules
import com.automaton.holding.data.EndpointDiscovery
import com.automaton.holding.data.EndpointSettings
import com.automaton.holding.data.HistoricoDeEnderecos
import com.automaton.holding.data.ApprovalItem
import com.automaton.holding.data.GovernanceResponse
import com.automaton.holding.data.KillSwitchState
import com.automaton.holding.data.LiveEvent
import com.automaton.holding.data.PortfolioResponse
import com.automaton.holding.data.SystemStatusResponse
import com.automaton.holding.data.TreasuryResponse
import com.automaton.holding.data.ValidationReport
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.plus
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.withContext
import kotlinx.coroutines.Dispatchers
import kotlinx.serialization.json.JsonObject
import org.json.JSONObject

/**
 * Estado único da aplicação. Mantém os dados das 5 abas e o stream da LiveOps.
 *
 * Estratégia de actualização:
 *  - WebSocket alimenta os eventos (pensamento dos agentes) em tempo real;
 *  - *polling* leve a cada 20s actualiza números (tesouraria, aprovações),
 *    porque o backend pode estar atrás de um proxy que fecha sockets ociosos.
 *
 * Regra de ouro: nenhuma acção destrutiva (kill switch, saque, abate) é
 * enviada sem biometria confirmada no APK.
 */
class HoldingViewModel(application: Application) : AndroidViewModel(application) {

    private val contexto: Context = application.applicationContext

    /**
     * Rede de segurança das corrotinas da UI.
     *
     * Sem isto, uma excepção não apanhada dentro de um `scope.launch`
     * sobe até ao `CoroutineExceptionHandler` por omissão do Android, que
     * **mata o processo**. Não é uma teoria: foi assim que o APK entregue
     * abria e fechava sozinho, com o ecrã a aparecer ~1 segundo e a
     * desaparecer sem mensagem nenhuma.
     *
     * A causa concreta (`IllegalArgumentException` do OkHttp por `baseUrl`
     * vazio) está corrigida no `ApiService`. Isto é a segunda linha: uma
     * falha de rede ou um campo novo na API que quebre a descodificação passa
     * a dar uma mensagem no ecrã, não um fecho silencioso. Uma app que fecha
     * não diz nada a quem a usa; uma app com um erro no ecrã diz onde olhar.
     */

    // O ApiService arranca com o que estiver guardado no telefone (ou com a
    // sugestão do build, se nunca foi configurado).
    private val api = ApiService(
        baseUrl = EndpointSettings.lerUrl(contexto),
        token = EndpointSettings.lerToken(contexto),
    )

    /**
     * O mesmo [ApiService] para o [TimelineViewModel]. Um segundo cliente
     * HTTP seria um segundo WebSocket e uma segunda cópia do token — e a
     * timeline ficaria dessincronizada quando o utilizador mudasse de
     * endereço no ecrã de ligação.
     */
    val apiPartilhado: ApiService get() = api

    /** Endereço actualmente em uso (mostrado no ecrã de ligação). */
    private val _endpoint = MutableStateFlow(api.endpointAtual())
    val endpoint: StateFlow<String> = _endpoint.asStateFlow()

    /**
     * Verdadeiro quando a app não tem para onde ligar.
     *
     * É diferente de `error`: um erro diz «tentei e falhou», isto diz «não há
     * nada para tentar». A UI usa-o para abrir o ecrã de ligação **sem**
     * esperar que a descoberta automática falhe — que era o caminho antigo e
     * fazia a app parecer avariada durante os segundos da procura.
     */
    private val _erroDeLigacao = MutableStateFlow(false)
    val erroDeLigacao: StateFlow<Boolean> = _erroDeLigacao.asStateFlow()

    /** Verdadeiro quando o backend respondeu ao último teste. */
    private val _ligado = MutableStateFlow<Boolean?>(null)
    val ligado: StateFlow<Boolean?> = _ligado.asStateFlow()

    private val _testando = MutableStateFlow(false)
    val testando: StateFlow<Boolean> = _testando.asStateFlow()

    /** Leitura mais recente do /health, para diagnóstico no ecrã. */
    private val _diagnostico = MutableStateFlow<String?>(null)
    val diagnostico: StateFlow<String?> = _diagnostico.asStateFlow()

    private val _status = MutableStateFlow<SystemStatusResponse?>(null)
    val status: StateFlow<SystemStatusResponse?> = _status.asStateFlow()

    private val _treasury = MutableStateFlow<TreasuryResponse?>(null)
    val treasury: StateFlow<TreasuryResponse?> = _treasury.asStateFlow()

    private val _paypal = MutableStateFlow<PayPalStatus?>(null)
    val paypal: StateFlow<PayPalStatus?> = _paypal.asStateFlow()

    private val _cobranca = MutableStateFlow<CobrancaResponse?>(null)
    val cobranca: StateFlow<CobrancaResponse?> = _cobranca.asStateFlow()

    private val _approvals = MutableStateFlow<List<ApprovalItem>>(emptyList())
    val approvals: StateFlow<List<ApprovalItem>> = _approvals.asStateFlow()

    private val _portfolio = MutableStateFlow<PortfolioResponse?>(null)
    val portfolio: StateFlow<PortfolioResponse?> = _portfolio.asStateFlow()

    private val _governance = MutableStateFlow<GovernanceResponse?>(null)
    val governance: StateFlow<GovernanceResponse?> = _governance.asStateFlow()

    private val _validation = MutableStateFlow<ValidationReport?>(null)
    val validation: StateFlow<ValidationReport?> = _validation.asStateFlow()

    private val _ai = MutableStateFlow<AiCatalog?>(null)
    val ai: StateFlow<AiCatalog?> = _ai.asStateFlow()

    /**
     * Estado do cérebro resiliente (Fase 4). `null` = ainda não perguntado.
     *
     * Separado de `_ai` (catálogo de agentes) de propósito: são dois motores
     * diferentes e misturá-los foi o que produziu o cartão «MOTOR DE IA ·
     * ONLINE» com uma resposta heurística por trás.
     */
    private val _brain = MutableStateFlow<BrainStatus?>(null)
    val brain: StateFlow<BrainStatus?> = _brain.asStateFlow()

    private val _events = MutableStateFlow<List<LiveEvent>>(emptyList())
    val events: StateFlow<List<LiveEvent>> = _events.asStateFlow()

    private val _loading = MutableStateFlow(true)
    val loading: StateFlow<Boolean> = _loading.asStateFlow()

    private val _error = MutableStateFlow<String?>(null)
    val error: StateFlow<String?> = _error.asStateFlow()

    private val _toast = MutableStateFlow<String?>(null)
    val toast: StateFlow<String?> = _toast.asStateFlow()

    private val _busyAction = MutableStateFlow<String?>(null)
    val busyAction: StateFlow<String?> = _busyAction.asStateFlow()

    /** Instante do último sinal de vida do backend (snapshot ou heartbeat). */
    private val _lastSignalAt = MutableStateFlow(0L)
    val lastSignalAt: StateFlow<Long> = _lastSignalAt.asStateFlow()

    /**
     * O mesmo `viewModelScope`, com o [tratadorDeFalhas] colado. Todos os
     * lançamentos deste ViewModel usam este e não o `viewModelScope` cru —
     * é a diferença entre um erro visível e um processo morto.
     */
    private val tratadorDeFalhas = CoroutineExceptionHandler { _, erro ->
        android.util.Log.e("HoldingViewModel", "falha não tratada numa corrotina", erro)
        _error.value = "Falha inesperada: ${describe(erro)}"
        _loading.value = false
    }

    private val scope = viewModelScope + SupervisorJob() + tratadorDeFalhas

    private var pollJob: Job? = null
    private var streamJob: Job? = null
    private val maxEvents = 300
    private var lastSequence = 0L

    init {
        // `/health` ANTES de pedir dados (Fase 3, critério 3).
        //
        // Sem isto a app arrancava a disparar dez pedidos para um endereço que
        // podia estar morto: dez falhas, dez mensagens, e só ao terceiro ciclo
        // de polling (60 s) é que a descoberta começava. Um `/health` é um
        // pedido que responde em milissegundos quando o servidor está vivo e
        // falha depressa quando não está — é a pergunta certa para fazer
        // primeiro.
        //
        // Se responder, segue-se tudo como sempre. Se não responder, a
        // descoberta arranca JÁ em vez de esperar 60 s. O ecrã «Ligar ao
        // backend» não entra nesta conversa: com endereço no build e histórico
        // guardado, a app tem sempre para onde tentar.
        scope.launch {
            // uma excepção aqui matava este `launch` — o `recordError` e a
            // descoberta não chegariam a correr e a app parecia só «lenta».
            // A captura é do tipo mais largo de propósito: o que está em
            // causa não é *porque* falhou, é que a app não pode ficar sem
            // tentar.
            val saude = try {
                withContext(Dispatchers.IO) {
                    withTimeoutOrNull(8_000) { api.health() } ?: Result.failure(
                        java.net.SocketTimeoutException("sonda de /health excedeu 8 s")
                    )
                }
            } catch (e: Exception) {
                Result.failure(e)
            }
            saude
                .onSuccess { _ligado.value = true }
                .onFailure {
                    _ligado.value = false
                    // Só se procura se houver onde procurar. O `descobrirBackend`
                    // já trata do caso de não haver candidatos.
                    if (!_aDescobrir.value) descobrirBackend()
                }
            refreshAll()
        }
        startPolling()
        startLiveStream()
    }

    // ----------------------------------------------------------- carregamento
    /**
     * Cria uma cobrança PayPal. Sem chaves o backend devolve dry-run e a
     * app mostra-o como aviso — nunca como sucesso silencioso.
     */
    fun criarCobranca(valorUsd: Double, descricao: String) {
        scope.launch {
            _busyAction.value = "cobranca_paypal"
            api.criarCobranca(valorUsd, descricao)
                .onSuccess { _cobranca.value = it }
                .onFailure { registerError("cobrança PayPal", it) }
            _busyAction.value = null
        }
    }

    fun limparCobranca() {
        _cobranca.value = null
    }

    fun refreshAll() {
        scope.launch {
            // Sem endereço não há o que pedir: cada chamada devolveria o mesmo
            // erro e o utilizador veria uma lista de «Falha ao carregar…» a
            // falar de coisas diferentes sobre a mesma causa. Um erro só, e
            // accionável, é melhor do que dez. O ecrã «Ligar» abre por causa
            // disto (ver HoldingApp).
            if (!api.temEndereco) {
                _loading.value = false
                _erroDeLigacao.value = true
                _error.value = "Sem servidor configurado. Toque em «Ligar» para escolher."
                return@launch
            }
            _loading.value = true
            _error.value = null

            api.getSystemStatus()
                .onSuccess { _status.value = it }
                .onFailure { registerError("estado do sistema", it) }
            api.getTreasury()
                .onSuccess { _treasury.value = it }
                .onFailure { registerError("tesouraria", it) }
            // O PayPal é opcional: sem chaves devolve `configurado=false` e
            // a app mostra o que falta. Não é um erro, é um estado.
            api.getPayPalStatus()
                .onSuccess { _paypal.value = it }
                .onFailure { _paypal.value = null }
            api.getApprovals()
                .onSuccess { _approvals.value = it.items }
                .onFailure { registerError("aprovações", it) }
            api.getPortfolio()
                .onSuccess { _portfolio.value = it }
                .onFailure { registerError("portefólio", it) }
            api.getGovernance()
                .onSuccess { _governance.value = it }
                .onFailure { registerError("governança", it) }
            api.getValidation()
                .onSuccess { _validation.value = it }
                .onFailure { registerError("validação", it) }
            // Catálogo de agentes e modo do motor de IA (CrewAI vs nativo).
            //
            // Primeiro pede-se a avaliação pelos portões, DEPOIS o catálogo:
            // o `/agents` só devolve o que estiver em cache, e sem esta
            // chamada o cartão «PORTÕES DE ELIMINAÇÃO» nunca teria dados.
            // Se a varredura falhar, o catálogo é lido na mesma — os
            // portões são informação, não pré-requisito.
            api.varrerPortoes()
            api.getAgents()
                .onSuccess { _ai.value = it }
                .onFailure { registerError("agentes de IA", it) }
            // O cérebro é informação, não pré-requisito: se falhar, o resto do
            // ecrã carrega na mesma. Uma rota pública em baixo não pode
            // impedir de ver as aprovações.
            api.getBrainStatus()
                .onSuccess { _brain.value = it }
                .onFailure { /* silencioso: o cartão mostra «sem resposta» */ }

            _loading.value = false
        }
    }

    /**
     * Um 401 em QUALQUER chamada significa «endereço e token desencontrados».
     *
     * O polling só olhava para falhas de rede. Um 401 não é falha de rede: é
     * uma resposta perfeitamente válida que diz «não te conheço». Por isso a
     * app ficava ligada, a ler tudo (a leitura não usa token) e a recusar tudo
     * o que escreve, para sempre — e a única saída era o utilizador adivinhar.
     *
     * Aqui, ao segundo 401 seguido, a app procura de novo endereço+token.
     * Uma vez por minuto no máximo: uma credencial errada não pode virar uma
     * tempestade de pedidos.
     */
    private fun talvezReautenticar(error: Throwable) {
        if (error !is ApiException || (error.code != 401 && error.code != 403)) return
        falhasDeToken++
        if (falhasDeToken < 2) return
        falhasDeToken = 0
        val agora = System.currentTimeMillis()
        if (agora - ultimaReautenticacao < 60_000L) return
        ultimaReautenticacao = agora
        if (_aDescobrir.value) return
        _diagnostico.value = "o servidor recusa o token — a procurar endereço/token actual"
        descobrirBackend()
    }

    /** 401/403 seguidos, desde a última re-autenticação. */
    private var falhasDeToken = 0

    /** Quando foi a última vez que se re-autenticou (para não entrar em ciclo). */
    private var ultimaReautenticacao = 0L

    private fun registerError(scope: String, error: Throwable) {
        _error.value = "Falha ao carregar $scope: ${describe(error)}"
        talvezReautenticar(error)
    }

    /** Traduz erros técnicos em mensagens acçãoáveis para o Presidente. */
    private fun describe(error: Throwable): String = when {
        // Código 0 = não chegámos a fazer pedido nenhum (sem endereço). Sem
        // este ramo, o ecrã dizia «HTTP 0», que não significa nada.
        //
        // Escrito como `when { }` com condições e não com «when guards»
        // (`is ApiException if …`): os guards são experimentais no Kotlin
        // deste projecto e o CI falhou com «The feature "when guards" is
        // experimental». Custou um run; fica registado.
        error is ApiException && error.code == 0 ->
            error.payload.ifBlank { "sem endereço configurado" }
        error is ApiException -> when (error.code) {
            401 -> "token do APK inválido (X-Automaton-Token)"
            404 -> "recurso não encontrado"
            428 -> "aprovação biométrica obrigatória"
            in 500..599 -> "backend indisponível (${error.code})"
            else -> "HTTP ${error.code}"
        }
        // Um UnknownHostException/SocketTimeout diz só "Unable to resolve host":
        // quem instala o APK precisa de saber que a URL foi fixada no build.
        error is java.net.UnknownHostException ||
            error is java.net.ConnectException ->
            "não consigo chegar a $baseUrl (toque no ícone de ligação " +
                "no topo para mudar o endereço)"
        error is java.net.SocketTimeoutException -> "o backend não respondeu a tempo"
        else -> error.message ?: "erro de rede"
    }

    /** Endereço em uso; lido de `api` porque pode mudar em execução. */
    private val baseUrl: String get() = api.baseUrl

    // ------------------------------------------------------- ligação ao backend
    /**
     * Testa o endereço **antes** de o adoptar.
     *
     * Guardar primeiro e descobrir depois que estava errado deixava o
     * utilizador sem backend e sem saber porquê. Aqui o teste é explícito:
     * `GET /health`, e só se responder é que se grava e se recomeça o stream.
     * Não grava nada em caso de falha.
     */
    fun testarELigar(endereco: String, token: String) {
        scope.launch {
            _testando.value = true
            _diagnostico.value = null
            _ligado.value = null

            val validacao = EndpointRules.validar(endereco)
            if (validacao is EndpointRules.Validacao.Erro) {
                _diagnostico.value = validacao.motivo
                _ligado.value = false
                _testando.value = false
                return@launch
            }
            val url = (validacao as EndpointRules.Validacao.Ok).url

            val sonda = ApiService(baseUrl = url, token = token)
            val inicio = System.currentTimeMillis()
            // Com 20 s de connectTimeout, um IP errado na mesma Wi-Fi ficava
            // 20 s a "testar…". Uma sonda de saúde deve desistir depressa; o
            // timeout normal do cliente serve para tráfego, não para isto.
            val resultado = withContext(Dispatchers.IO) {
                withTimeoutOrNull(8_000) { sonda.health() }
                    ?: Result.failure(
                        java.net.SocketTimeoutException("sonda de /health excedeu 8 s")
                    )
            }
            val ms = System.currentTimeMillis() - inicio

            resultado
                .onSuccess { saude ->
                    // Só agora se adopta o endereço — respondeu de facto.
                    EndpointSettings.gravar(contexto, url, token)
                    // Também entra no histórico: quem escreveu este endereço
                    // à mão fez-lo porque os outros não serviam. Perdê-lo
                    // quando o servidor mudar outra vez seria voltar a pedir
                    // o mesmo trabalho à mesma pessoa.
                    HistoricoDeEnderecos.lembrar(contexto, url)
                    api.reconfigurar(url, token)
                    _endpoint.value = api.endpointAtual()
                    _ligado.value = true
                    _diagnostico.value = buildString {
                        append("ligado em ${ms} ms")
                        if (!saude.status.isNullOrBlank()) append(" · ${saude.status}")
                        if (!saude.version.isNullOrBlank()) append(" · v${saude.version}")
                        if (token.isBlank()) append(" · sem token (só leitura)")
                    }
                    reiniciarTudo()
                }
                .onFailure {
                    _ligado.value = false
                    _diagnostico.value = explicarFalhaDeLigacao(url, it)
                }
            _testando.value = false
        }
    }

    // ======================================================================
    // Descoberta automática do backend
    //
    // O problema de raiz: o endereço morre (túnel expirado, contentor
    // reiniciado) e alguém tem de o reescrever no telemóvel. Aqui a app
    // procura sozinha — e DIZ de onde veio o endereço encontrado. Mudar de
    // servidor em silêncio seria indistinguível de um cliente comprometido.
    // ======================================================================

    private val _aDescobrir = MutableStateFlow(false)
    val aDescobrir: StateFlow<Boolean> = _aDescobrir.asStateFlow()

    /**
     * O token com que este APK saiu do CI, para o ecrã de Configurações poder
     * dizer se ele existe. Devolve só um booleano ao ecrã — nunca o valor: um
     * ecrã que mostra o token transforma um segredo num screenshot.
     */
    fun tokenDoBuild(): String = EndpointSettings.tokenDoBuild

    private val _origemDescoberta = MutableStateFlow<String?>(null)
    val origemDescoberta: StateFlow<String?> = _origemDescoberta.asStateFlow()

    /** Id de um Gist público onde o servidor publica o seu URL. */
    private val chaveGist = "gist_id"

    var gistId: String
        get() = contexto.getSharedPreferences("automaton_endpoint", Context.MODE_PRIVATE)
            .getString(chaveGist, "").orEmpty()
        set(valor) {
            contexto.getSharedPreferences("automaton_endpoint", Context.MODE_PRIVATE)
                .edit().putString(chaveGist, valor.trim()).apply()
        }

    /**
     * Procura o backend e, se encontrar um que responda, liga-se a ele.
     *
     * Não apaga a configuração manual: se nada responder, o que o utilizador
     * tinha fica como está e o ecrã de ligação continua disponível.
     */
    fun descobrirBackend() {
        if (_aDescobrir.value) return
        scope.launch {
            _aDescobrir.value = true
            _origemDescoberta.value = null
            try {
                val candidatos = withContext(Dispatchers.IO) {
                    EndpointDiscovery.candidatos(
                        gistId = gistId,
                        ultimoUrl = EndpointSettings.lerUrl(contexto),
                        sugestaoBuild = EndpointSettings.sugestaoDoBuild,
                        // Uma leitura má da publicação não pode apagar o que
                        // já funcionou: os últimos 3 bons continuam a ser
                        // tentados depois do actual e do build.
                        historico = HistoricoDeEnderecos.ler(contexto),
                    )
                }
                if (candidatos.isEmpty()) {
                    registerError("descoberta", IllegalStateException(
                        "sem candidatos: nem endereço do build, nem publicação, nem histórico"
                    ))
                    return@launch
                }
                val achado = withContext(Dispatchers.IO) {
                    EndpointDiscovery.descobrir(candidatos)
                }
                if (achado == null) {
                    registerError("descoberta", IllegalStateException(
                        "procurei em ${candidatos.size} endereço(s) e nenhum respondeu"
                    ))
                    return@launch
                }
                // Endereço e token andam juntos.
                //
                // Antes: o endereço era substituído pelo que o servidor
                // publicava e o token ficava o que já estava no telemóvel. O
                // `/health` não devolve token (não deve), portanto
                // `achado.token` vinha vazio e `lerToken()` devolvia o valor
                // guardado — de um arranque anterior do servidor. Endereço
                // novo + token velho = 401 em todas as escritas, com a app a
                // dizer-se ligada. Foi o defeito de 2026-12-08.
                //
                // Agora há uma lista de tokens possíveis, do mais credível
                // para o menos — o publicado com este endereço, o do build, o
                // guardado — e escolhe-se o que o servidor **aceita para
                // escrever**. Nenhum é guardado sem prova.
                // A impressão que o servidor anuncia (`tokenExigido`) só é
                // usada na MENSAGEM DE ERRO, quando nada é aceite: é o que
                // permite dizer «exige um token com impressão X» em vez de
                // «401». Não influencia a escolha — a única prova de que um
                // token serve é o servidor aceitá-lo para escrever.

                // Os tokens a experimentar, do mais credível para o menos. O
                // publicado com ESTE endereço vem primeiro (é o que o servidor
                // que acabou de responder anuncia), depois o do build, depois
                // o que está guardado no telefone.
                val aExperimentar = withContext(Dispatchers.IO) {
                    listOf(
                        achado.token,
                        EndpointSettings.tokenDoBuild,
                        EndpointSettings.lerToken(contexto),
                    ).filter { it.isNotBlank() }.distinct()
                }

                // Provar a escrita é a chamada mais lenta desta função: uma
                // por token e por endereço. Com 3 tokens e 6 candidatos são
                // 18 pedidos, e a app ficaria «a procurar» um minuto num
                // telemóvel em 4G. Aqui pára-se no primeiro par que passa.
                var aceite: String? = null
                var enderecoAceite: String? = null
                var origemAceite: String? = null
                var ultimoMotivo = "o servidor recusou todos os tokens que tenho"

                for (candidato in candidatos) {
                    val url = candidato.url
                    // O token que veio COM este candidato é tentado primeiro:
                    // é o que o servidor desse endereço publicou, e não custa
                    // nenhum pedido a mais. Os restantes vêm a seguir, pela
                    // ordem de credibilidade.
                    //
                    // Isto substitui uma sonda a `/health` por candidato só
                    // para ler a impressão anunciada: era um pedido extra por
                    // cada endereço, e a informação já estava no candidato.
                    val porTentar = (
                        listOf(candidato.token) + aExperimentar
                        ).filter { it.isNotBlank() }.distinct()
                    for (tk in porTentar) {
                        val sonda = api.comCredenciais(url, tk)
                        if (withContext(Dispatchers.IO) { sonda.tokenAceitoParaEscrita() }) {
                            aceite = tk
                            enderecoAceite = url
                            origemAceite = candidato.origem
                            break
                        }
                    }
                    if (aceite != null) break
                    ultimoMotivo = "tentei ${candidatos.size} endereço(s) e nenhum aceitou os tokens"
                }

                if (aceite == null || enderecoAceite == null) {
                    _diagnostico.value = "o servidor recusou todos os tokens que tenho — " +
                        "não fixo um endereço onde a app não pode trabalhar"
                    // A explicação vem do que o servidor ANUNCIA, quando
                    // anuncia. Se não anunciar, diz-se isso — não se inventa
                    // uma causa. É a diferença entre «não sei» e «sei, e é
                    // isto», que é a única que serve a quem está a decidir.
                    val explicacao = if (achado.tokenExigido.isBlank()) {
                        "o servidor não anuncia o token que exige (versão antiga)"
                    } else {
                        "o servidor exige um token com impressão ${achado.tokenExigido}, " +
                            "que nenhum dos que tenho corresponde"
                    }
                    registerError("descoberta", IllegalStateException(
                        "$ultimoMotivo ($explicacao). " +
                            "${aExperimentar.size} token(s) × ${candidatos.size} endereço(s), " +
                            "nenhum aceite. Instale a versão publicada pelo servidor."
                    ))
                    return@launch
                }
                val token = aceite

                EndpointSettings.gravar(contexto, enderecoAceite, token)
                // Só se memoriza o que passou a prova de ESCRITA. Um endereço
                // que responde a `/health` e recusa o token não serve esta
                // app, e guardá-lo desalojaria um que serve.
                HistoricoDeEnderecos.lembrar(contexto, enderecoAceite)
                api.reconfigurar(enderecoAceite, token)
                // A origem passa a dizer QUAL dos candidatos ganhou: «historico»
                // é diferente de «publicacao» e o utilizador tem o direito de
                // saber que a app caiu para um endereço antigo.
                _origemDescoberta.value = origemAceite ?: achado.origem
                _endpoint.value = api.endpointAtual()
                // A app já tem para onde ligar: o diálogo «Ligar ao backend»
                // deixa de fazer sentido e fecha-se sozinho. Sem esta linha,
                // `erroDeLigacao` ficava true para sempre e o ecrã continuava
                // a ser mostrado mesmo depois de ligado — foi o que o
                // utilizador viu, com o endereço descoberto JÁ preenchido no
                // campo e a app a pedir na mesma.
                _erroDeLigacao.value = false
                reiniciarTudo()
                refreshAll()
            } catch (e: Exception) {
                registerError("descoberta", e)
            } finally {
                _aDescobrir.value = false
            }
        }
    }

    /**
     * Falhas de ligação explicadas por causa provável, em vez de
     * «erro de rede». Cada caso corresponde a um problema real que o
     * utilizador pode resolver sozinho.
     */
    private fun explicarFalhaDeLigacao(url: String, erro: Throwable): String {
        val alvo = url.substringAfter("://")
        return when (erro) {
            is java.net.UnknownHostException ->
                // Mensagem anterior: «confirme o endereço e que o telemóvel
                // está na mesma rede Wi-Fi do computador». Falso em metade
                // dos casos: com um túnel https:// não há computador nem
                // Wi-Fi nenhuma, e o endereço pode simplesmente ter expirado
                // (trycloudflare dá um nome novo a cada arranque).
                "não encontro \"$alvo\". Se o endereço é um túnel (trycloudflare, " +
                    "ngrok, …), o servidor pode ter desligado — estes endereços " +
                    "morrem com o processo que os criou. Se é um IP de casa, " +
                    "confirme que o telemóvel está na mesma Wi-Fi."
            is java.net.ConnectException ->
                if (EndpointRules.eDaMaquinaDeDesenvolvimento(alvo)) {
                    "\"$alvo\" recusou a ligação. O backend está a correr? Está " +
                        "publicado com --host 0.0.0.0 (e não 127.0.0.1)?"
                } else {
                    "\"$alvo\" recusou a ligação. O servidor está no ar?"
                }
            is java.net.SocketTimeoutException ->
                // A mensagem anterior era «Firewall do computador a bloquear a
                // porta?» — dita a quem não tem computador. Apareceu no ecrã
                // do utilizador (screenshot de 2026-12-01) a apontar para
                // `10.0.2.2:8000`, um endereço que só existe dentro do
                // emulador. Os dois erros juntos: uma sugestão impossível para
                // um aparelho impossível.
                //
                // `10.0.2.2` é o endereço do emulador, e o APK saía a apontar
                // para lá por omissão. Num telemóvel real a ligação fica
                // pendurada até expirar, e o utilizador recebe conselhos sobre
                // firewalls de um computador que não tem.
                //
                // Uma mensagem de erro tem de ser accionável por quem a lê.
                if (EndpointRules.eDaMaquinaDeDesenvolvimento(alvo)) {
                    "\"$alvo\" é o endereço do emulador Android — só existe num " +
                        "computador com o emulador a correr. No telemóvel não " +
                        "responde nunca. Carregue em «Descobrir» para usar o " +
                        "servidor publicado."
                } else {
                    "\"$alvo\" não respondeu a tempo. Pode estar a arrancar, ou " +
                        "o servidor desligou-se. Tente «Descobrir» outra vez."
                }
            is ApiException -> when (erro.code) {
                401 -> "o backend respondeu, mas o token não serve (401)."
                404 -> "o backend respondeu, mas /health não existe (404). " +
                    "É o serviço certo?"
                else -> "o backend respondeu HTTP ${erro.code}."
            }
            else -> {
                val msg = erro.message.orEmpty()
                if (errPatternCleartext.containsMatchIn(msg)) {
                    "o Android bloqueou HTTP em claro para \"$alvo\". " +
                        "Use https:// ou um endereço da rede local."
                } else {
                    "falhou: ${msg.ifBlank { erro::class.simpleName ?: "erro" }}"
                }
            }
        }
    }

    private val errPatternCleartext =
        Regex("Cleartext|cleartext", RegexOption.IGNORE_CASE)

    /** Recomeça polling e stream com o endpoint actual. */
    private fun reiniciarTudo() {
        pollJob?.cancel()
        streamJob?.cancel()
        _events.value = emptyList()
        lastSequence = 0L
        refreshAll()
        startPolling()
        startLiveStream()
    }

    private fun startPolling() {
        pollJob?.cancel()
        pollJob = scope.launch {
            var falhasSeguidas = 0
            while (true) {
                delay(20_000)
                api.getSystemStatus()
                    .onSuccess {
                        _status.value = it
                        falhasSeguidas = 0
                    }
                    .onFailure {
                        // Um 401 não chega a somar falhas de rede: a resposta
                        // veio, o servidor é que não nos conhece. Vai por um
                        // caminho próprio (e mais rápido) para voltar a ligar.
                        talvezReautenticar(it)
                        falhasSeguidas++
                        // O servidor público muda de endereço quando o run que
                        // o serve termina. Nesse momento o APK não morre: fica
                        // a bater no endereço velho e o utilizador vê «não
                        // encontro…», com o endereço que veio do build e que
                        // já morreu.
                        //
                        // Aqui resolve-se sozinho: ao terceiro ciclo falhado
                        // (60 s), procura o endereço actual e liga-se. Só se
                        // essa procura também falhar é que aparece o ecrã.
                        if (falhasSeguidas >= 3) {
                            falhasSeguidas = 0
                            if (!_aDescobrir.value) descobrirBackend()
                        }
                    }
                api.getTreasury().onSuccess { _treasury.value = it }
                api.getApprovals().onSuccess { _approvals.value = it.items }
                // O catálogo de agentes também é renovado.
                //
                // Antes era carregado UMA vez, no arranque. Se essa chamada
                // falhasse — e falha, porque a app arranca antes de o
                // backend estar pronto — o `ai` ficava null para sempre e
                // dois cartões da Diretoria («Motor de IA» e «AGENTES DE IA
                // (n)») nunca apareciam. Não havia erro no ecrã, porque a
                // falha ficava registada num `_error` que a Diretoria não
                // mostra. O ecrã parecia simplesmente ter menos coisas.
                //
                // Detectado no emulador: 3 cartões de 7, sem mensagem de
                // erro. A app não mentia; apenas não voltava a tentar.
                api.getAgents().onSuccess { _ai.value = it }
            }
        }
    }

    private fun startLiveStream() {
        streamJob?.cancel()
        streamJob = scope.launch {
            var backoff = 1_000L
            while (true) {
                try {
                    api.liveEvents().collect { event ->
                        backoff = 1_000L
                        ingest(event)
                    }
                } catch (error: Exception) {
                    _error.value = "Stream em pausa: ${describe(error)}"
                }
                delay(backoff)
                backoff = (backoff * 2).coerceAtMost(30_000L)
            }
        }
    }

    /** O evento `snapshot` traz o backlog completo; os restantes são pontuais. */
    /**
     * O snapshot e o heartbeat trazem ambos o estado do kill switch em
     * `payload.kill_switch`. Aplica-o ao estado da UI, se legível.
     */
    private fun aplicarKillSwitchDoPayload(event: LiveEvent) {
        val bruto = (event.payload as? JsonObject)?.get("kill_switch") ?: return
        runCatching {
            kotlinx.serialization.json.Json.decodeFromString(
                KillSwitchState.serializer(), bruto.toString()
            )
        }.onSuccess { estado ->
            _status.value = _status.value?.copy(killSwitch = estado)
        }
    }

    private suspend fun ingest(event: LiveEvent) {
        when (event.type) {
            "snapshot" -> {
                _lastSignalAt.value = System.currentTimeMillis()
                // O backend manda o estado do kill switch no snapshot. Ignorá-lo
                // obrigava a esperar pelo polling (20 s) para o ecrã reflectir
                // que o sistema estava parado — precisamente o instante em que
                // essa informação mais importa.
                aplicarKillSwitchDoPayload(event)
                val backlog = api.parseSnapshotEvents(event)
                val known = _events.value.filter { it.sequence <= lastSequence }
                val merged = (known + backlog)
                    .distinctBy { it.sequence }
                    .sortedBy { it.sequence }
                _events.value = merged.takeLast(maxEvents)
                lastSequence = _events.value.maxOfOrNull { it.sequence } ?: lastSequence
                if (event.message.isNotBlank()) {
                    // O `sequence` tem de ser ÚNICO. Este aviso sintético
                    // herdava o `sequence` do envelope (frequentemente 0) e
                    // podia colidir com um evento do backlog — e o
                    // `LazyColumn` de eventos usa `key = { it.sequence }`.
                    // Duas chaves iguais = IllegalArgumentException e a app
                    // FECHA. Aconteceu mesmo no emulador (2026-11-28), ao
                    // premir «Ciclo»: "Key 0 was already used".
                    //
                    // Um aviso de ligação não é um evento do bus: dar-lhe um
                    // número negativo garante que nunca colide com o
                    // historico real, que começa em 1.
                    addEvent(
                        event.copy(
                            type = "connected",
                            sequence = -1L,
                            message = "Ligado ao backend · ${backlog.size} evento(s) em histórico"
                        )
                    )
                }
            }
            "heartbeat" -> {
                // Não aparece na lista (seria ruído), mas alimenta o indicador
                // de ligação e actualiza o kill switch: o heartbeat traz-no.
                _lastSignalAt.value = System.currentTimeMillis()
                aplicarKillSwitchDoPayload(event)
            }
            else -> {
                addEvent(event)
                lastSequence = maxOf(lastSequence, event.sequence)
                // Eventos críticos actualizam o estado imediatamente.
                // Este bloco corre dentro do collect do startLiveStream, que é
                // uma corrotina — daí a função ser `suspend`. Chamar
                // getSystemStatus() de uma função normal não compila
                // ("Suspend function should be called only from a coroutine").
                if (event.level == "critical" || event.level == "error") {
                    api.getSystemStatus().onSuccess { _status.value = it }
                }
            }
        }
    }

    private fun addEvent(event: LiveEvent) {
        val current = _events.value
        val updated = if (current.size >= maxEvents) {
            current.drop(current.size - maxEvents + 1) + event
        } else {
            current + event
        }
        _events.value = updated
    }

    fun clearEvents() {
        _events.value = emptyList()
        lastSequence = 0L
    }

    // ---------------------------------------------------------------- acções
    fun engageKillSwitch(reason: String) {
        scope.launch {
            _busyAction.value = "kill"
            api.engageKillSwitch(reason)
                .onSuccess {
                    _toast.value = "KILL SWITCH accionado — tudo congelado"
                    // `sequence` NEGATIVO, pela mesma razão do aviso de
                    // ligação: este evento é local, não veio do bus. Sem
                    // sequence próprio colidia com o aviso «connected» — os
                    // dois a 0 — e o LazyColumn rebentava com "Key 0 was
                    // already used". O crash do botão «Ciclo» era este mesmo
                    // defeito, num caminho vizinho.
                    addEvent(
                        LiveEvent(
                            sequence = -2L,
                            type = "kill_switch", agent = "security", level = "critical",
                            message = "Kill switch accionado pelo APK: $reason",
                        )
                    )
                    refreshAll()
                }
                .onFailure { _toast.value = "Falha ao accionar: ${describe(it)}" }
            _busyAction.value = null
        }
    }

    fun releaseKillSwitch() {
        scope.launch {
            _busyAction.value = "release"
            api.releaseKillSwitch()
                .onSuccess {
                    _toast.value = "Sistema libertado — operações retomadas"
                    refreshAll()
                }
                .onFailure { _toast.value = "Falha ao libertar: ${describe(it)}" }
            _busyAction.value = null
        }
    }

    fun decideApproval(
        approvalId: String,
        approve: Boolean,
        biometricVerified: Boolean,
        onDone: (Boolean) -> Unit = {},
    ) {
        scope.launch {
            _busyAction.value = approvalId
            api.decideApproval(approvalId, approve, biometricVerified)
                .onSuccess { response ->
                    val executed = extractExecutionStatus(response.execution?.toString())
                    _toast.value = when {
                        !approve -> "Decisão vetada e registada"
                        executed == "dry_run" ->
                            "Aprovado (dry-run: faltam credenciais do canal)"
                        executed != null && executed != "" -> "Aprovado e executado"
                        else -> "Aprovado"
                    }
                    refreshAll()
                    onDone(true)
                }
                .onFailure {
                    _toast.value = "Falha na decisão: ${describe(it)}"
                    onDone(false)
                }
            _busyAction.value = null
        }
    }

    /** Lê `execution.status` do JSON devolvido pelo backend (pode ser nulo). */
    private fun extractExecutionStatus(raw: String?): String? {
        if (raw.isNullOrBlank() || raw == "null") return null
        return try {
            JSONObject(raw).optString("status", "")
        } catch (error: Exception) {
            null
        }
    }

    fun killSquad(
        squadId: String,
        cause: String,
        biometricVerified: Boolean,
        onDone: (Boolean) -> Unit = {},
    ) {
        scope.launch {
            _busyAction.value = squadId
            api.killSquad(squadId, cause, biometricVerified)
                .onSuccess {
                    _toast.value = "Unidade abatida · lição gravada no cemitério"
                    refreshAll()
                    onDone(true)
                }
                .onFailure {
                    _toast.value = "Falha ao abater: ${describe(it)}"
                    onDone(false)
                }
            _busyAction.value = null
        }
    }

    fun requestPayout(amountUsd: Double, channel: String, onCreated: (String) -> Unit) {
        scope.launch {
            _busyAction.value = "payout_$channel"
            api.reservePayout(amountUsd, channel)
                .onSuccess {
                    _toast.value =
                        "Pedido criado · ${it.quote.mzn.let { mzn -> "%.2f MZN".format(mzn) }}" +
                            " — falta a tua biometria"
                    onCreated(it.approvalId)
                    refreshAll()
                }
                .onFailure { _toast.value = "Falha no saque: ${describe(it)}" }
            _busyAction.value = null
        }
    }

    fun runCycle(forceScan: Boolean = true) {
        scope.launch {
            _busyAction.value = "cycle"
            addEvent(
                LiveEvent(
                    // -3L: os eventos locais usam sequências negativas
                    // (-1 ligação, -2 kill switch, -3 comando) para nunca
                    // colidirem com o historico real do bus, que começa em 1.
                    sequence = -3L,
                    type = "command", agent = "ceo_orchestrator", level = "info",
                    message = "Ciclo pedido manualmente pelo APK"
                )
            )
            api.runCycle(forceScan = forceScan)
                .onSuccess { report ->
                    _toast.value = report.summary.ifBlank {
                        "Ciclo ${report.cycleId} — ${report.status}"
                    }
                    refreshAll()
                }
                .onFailure {
                    talvezReautenticar(it)
                    _toast.value = "Falha no ciclo: ${describe(it)}"
                    addEvent(
                        LiveEvent(
                            sequence = -4L,
                            type = "error", agent = "ceo_orchestrator", level = "error",
                            message = "Ciclo falhou: ${describe(it)}"
                        )
                    )
                }
            _busyAction.value = null
        }
    }

    fun consumeToast() {
        _toast.value = null
    }

    fun dismissError() {
        _error.value = null
    }

    override fun onCleared() {
        super.onCleared()
        pollJob?.cancel()
        streamJob?.cancel()
    }
}
