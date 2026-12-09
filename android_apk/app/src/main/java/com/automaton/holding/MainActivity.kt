package com.automaton.holding

import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AccountBalanceWallet
import androidx.compose.material.icons.filled.Dashboard
import androidx.compose.material.icons.filled.Gavel
import androidx.compose.material.icons.filled.HowToVote
import androidx.compose.material.icons.filled.PowerSettingsNew
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Wifi
import androidx.compose.material.icons.filled.WifiOff
import androidx.compose.material.icons.filled.Work
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.platform.LocalContext
import com.automaton.holding.data.TimelineViewModel
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.viewmodel.compose.viewModel
import com.automaton.holding.data.BiometricAuthManager
import com.automaton.holding.fundo.Canais
import com.automaton.holding.fundo.ServicoDaHolding
import com.automaton.holding.fundo.TrabalhoDeSincronizacao
import com.automaton.holding.ui.ConnectionDialog
import com.automaton.holding.ui.SettingsScreen
import com.automaton.holding.ui.versaoVisivel
import com.automaton.holding.ui.HoldingViewModel
import com.automaton.holding.ui.screens.ApprovalDeckScreen
import com.automaton.holding.ui.screens.GovernanceScreen
import com.automaton.holding.ui.screens.LiveOpsScreen
import com.automaton.holding.ui.screens.SquadsPortfolioScreen
import com.automaton.holding.ui.screens.TreasuryScreen
import com.automaton.holding.ui.theme.AutomatonHoldingTheme
import com.automaton.holding.ui.theme.HoldingsColors

/** Abas do APK (5 camadas de supervisão). */
enum class HoldingTab(val label: String, val icon: ImageVector) {
    LIVE_OPS("Ao Vivo", Icons.Filled.Dashboard),
    APPROVALS("Aprovar", Icons.Filled.HowToVote),
    TREASURY("Tesouro", Icons.Filled.AccountBalanceWallet),
    GOVERNANCE("Diretoria", Icons.Filled.Gavel),
    SQUADS("Esquadrões", Icons.Filled.Work),
}

/**
 * Um pedido que veio de uma notificação.
 *
 * `decisao` é `"aprovar"`, `"rejeitar"` ou `"abrir"`. A app usa-o para abrir
 * o cartão certo e (nos dois primeiros casos) pedir biometria de imediato. A
 * decisão em si continua a passar pelo mesmo caminho de sempre:
 * `viewModel.decideApproval(...)` com `biometricVerified`.
 *
 * Vive fora da Activity porque `HoldingApp` é uma função top-level e não
 * herdaria o tipo aninhado — o compilador diria «unresolved reference».
 */
data class DecisaoDeNotificacao(val approvalId: String, val decisao: String)

class MainActivity : FragmentActivity() {

    private lateinit var biometrics: BiometricAuthManager

    companion object {
        /**
         * Extra com a aba onde a app deve abrir.
         *
         * Existe por causa do widget: o botão «Levantar» não pode criar um
         * saque (um saque exige biometria e aprovação), por isso abre a app no
         * Tesouro. Sem isto, o utilize carregava em «Levantar» e caía em «Ao
         * Vivo», tendo de procurar o sítio à mão.
         */
        const val EXTRA_TAB = "com.automaton.holding.EXTRA_TAB"

        /** Valor de [EXTRA_TAB] para abrir no Tesouro. */
        const val TAB_TESOURO = "TESOURO"

        /**
         * Extras das notificações de decisão.
         *
         * Os nomes são os mesmos que `NotificadorDeDecisoes` escreve — se
         * mudarem num sítio e não no outro, o toque na notificação abre a app
         * e não faz nada, que é o pior desfecho possível: parece que funciona.
         */
        const val EXTRA_APPROVAL_ID = "approval_id"
        const val EXTRA_DECISAO_PEDIDA = "decisao"

        /** Traduz o Intent na aba onde a app deve abrir. */
        fun abaDoIntent(intent: android.content.Intent?): HoldingTab =
            when (intent?.getStringExtra(EXTRA_TAB)) {
                TAB_TESOURO -> HoldingTab.TREASURY
                else -> HoldingTab.LIVE_OPS
            }
    }

    /**
     * Aba pedida pelo exterior (widget).
     *
     * É estado do Activity e não do composable porque a Activity tem
     * `launchMode="singleTop"`: se já estiver aberta, o Android entrega o novo
     * Intent a `onNewIntent` e **não** recria o ecrã. Um `remember` no
     * composable ficava com o valor antigo e o botão «Levantar» do widget não
     * fazia nada a quem já tinha a app aberta.
     */
    private val abaPedida = mutableStateOf(HoldingTab.LIVE_OPS)

    /** Pedido que veio de uma notificação e ainda não foi tratado. */
    private val decisaoPedida = mutableStateOf<DecisaoDeNotificacao?>(null)



    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        biometrics = BiometricAuthManager(this)
        abaPedida.value = abaDoIntent(intent)

        // Os dois canais existem desde o primeiro arranque. Criá-los mais
        // tarde, à primeira notificação, deixava o Presidente sem sítio onde
        // escolher o que silenciar antes de a primeira decisão apitar.
        Canais.criar(this)
        // A rede de segurança agenda-se sempre: não pede nada ao utilizador e
        // é o que faz a app encontrar as decisões quando o push falha.
        TrabalhoDeSincronizacao.agendar(this)
        tratarConsentimentoDoServico()
        // A app pode ter sido *aberta* pela notificação, e não retomada: nesse
        // caso o Intent chega aqui e não a `onNewIntent`.
        tratarDecisaoPedida(intent)

        setContent {
            AutomatonHoldingTheme {
                val viewModel: HoldingViewModel = viewModel()
                val contexto = LocalContext.current
                // A timeline tem ViewModel próprio: o estado dela muda a cada
                // evento e não deve fazer recompor o ecrã inteiro da app.
                val timelineVm: TimelineViewModel = viewModel(
                    factory = TimelineViewModel.factory(
                        contexto, viewModel.apiPartilhado,
                    )
                )
                HoldingApp(
                    viewModel = viewModel,
                    timelineVm = timelineVm,
                    biometrics = biometrics,
                    activity = this,
                    abaPedida = abaPedida,
                    decisaoPedida = decisaoPedida,
                )
            }
        }
    }

    override fun onNewIntent(intent: android.content.Intent) {
        super.onNewIntent(intent)
        // `setIntent` é necessário: o resto da app lê `activity.intent`.
        setIntent(intent)
        abaPedida.value = abaDoIntent(intent)
        tratarDecisaoPedida(intent)
    }

    /**
     * Pergunta ao Presidente, uma única vez, se quer a holding sempre ligada.
     *
     * O pedido do utilizador foi «já vem ligada e nunca mais morre» — mas um
     * serviço em primeiro plano mostra uma notificação permanente, e uma
     * notificação que o dono do telefone não autorizou é o caminho mais curto
     * para uma desinstalação. Perguntar uma vez, no primeiro arranque, é o
     * que torna a promessa sustentável.
     *
     * A pergunta também inclui a permissão de notificações (Android 13+):
     * sem ela o serviço não se pode mostrar, e um serviço invisível é morto
     * pelo sistema sem aviso.
     */
    private fun tratarConsentimentoDoServico() {
        if (!ServicoDaHolding.devePerguntar(this)) {
            ServicoDaHolding.arrancar(this)
            return
        }
        // O diálogo NÃO pode ser mostrado aqui: estamos dentro de `onCreate`,
        // antes de a janela da Activity existir. Foi o que aconteceu no
        // emulador (run 48224702343, Android 11):
        //
        //   WindowLeaked: Activity ... has leaked window DecorView
        //     at android.app.AlertDialog$Builder.show(AlertDialog.java:1131)
        //
        // O diálogo não apareceu, a app ficou viva mas sem desenhar as abas,
        // e as cinco passagens do smoke falharam por «não encontrei a aba» —
        // um sintoma que parecia de layout e era de ordem de arranque.
        //
        // `decorView.post` corre depois de o primeiro frame estar montado e a
        // janela existir. É a diferença entre perguntar e bloquear o arranque.
        window.decorView.post { mostrarDialogoDeConsentimento() }
    }

    private fun mostrarDialogoDeConsentimento() {
        if (isFinishing || isDestroyed) return
        android.app.AlertDialog.Builder(this)
            .setTitle("Manter a holding ligada?")
            .setMessage(
                "Para receber as decisões mesmo com a app fechada, a holding " +
                    "fica ligada em segundo plano. Verá uma notificação discreta " +
                    "«Automaton Holding activa».\n\n" +
                    "Sem isto, só recebe decisões quando abrir a app."
            )
            .setPositiveButton("Sim, manter ligada") { _, _ ->
                ServicoDaHolding.marcarResposta(this, consentiu = true)
                pedirPermissaoDeNotificacoes()
                ServicoDaHolding.arrancar(this)
                // O token só é enviado depois do «sim»: um identificador de
                // dispositivo no servidor antes do consentimento seria
                // telemetria sem autorização.
                com.automaton.holding.fundo.Fcm.registarToken(this)
            }
            .setNegativeButton("Não") { _, _ ->
                // A escolha fica registada: perguntar de novo a cada arranque
                // seria insistir, e insistir é como se perde um utilizador.
                ServicoDaHolding.marcarResposta(this, consentiu = false)
            }
            .show()
    }

    private fun pedirPermissaoDeNotificacoes() {
        if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.TIRAMISU &&
            checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) !=
            android.content.pm.PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(
                arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 4102
            )
        }
    }

    /**
     * A notificação abriu a app num pedido concreto.
     *
     * Guarda a intenção para o ecrã de governação a consumir. Não decide
     * nada aqui: a decisão exige biometria, e a biometria é pedida no ecrã
     * com o pedido a vista — não num diálogo a esconder o contexto.
     */
    private fun tratarDecisaoPedida(intent: android.content.Intent?) {
        val id = intent?.getStringExtra(EXTRA_APPROVAL_ID) ?: return
        val decisao = intent.getStringExtra(EXTRA_DECISAO_PEDIDA) ?: "abrir"
        abaPedida.value = HoldingTab.APPROVALS
        // Uma notificação tratada não deve sobreviver a um segundo toque.
        intent.removeExtra(EXTRA_APPROVAL_ID)
        intent.removeExtra(EXTRA_DECISAO_PEDIDA)
        decisaoPedida.value = DecisaoDeNotificacao(id, decisao)
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HoldingApp(
    viewModel: HoldingViewModel,
    timelineVm: TimelineViewModel,
    biometrics: BiometricAuthManager,
    activity: FragmentActivity,
    abaPedida: androidx.compose.runtime.MutableState<HoldingTab>,
    decisaoPedida: androidx.compose.runtime.MutableState<DecisaoDeNotificacao?>,
) {
    // A timeline liga-se quando o ecrã aparece e desliga quando sai: uma
    // ligação WS esquecida em segundo plano gasta bateria sem ninguém ver.
    val missao by timelineVm.missao.collectAsState()
    val timelineLigada by timelineVm.ligado.collectAsState()
    val timelineErro by timelineVm.erro.collectAsState()
    val eventoExpandido by timelineVm.expandido.collectAsState()
    LaunchedEffect(Unit) { timelineVm.ligar() }
    val status by viewModel.status.collectAsState()
    val aDescobrir by viewModel.aDescobrir.collectAsState()
    val treasury by viewModel.treasury.collectAsState()
    val paypal by viewModel.paypal.collectAsState()
    val cobranca by viewModel.cobranca.collectAsState()
    val approvals by viewModel.approvals.collectAsState()
    val portfolio by viewModel.portfolio.collectAsState()
    val governance by viewModel.governance.collectAsState()
    val validation by viewModel.validation.collectAsState()
    val ai by viewModel.ai.collectAsState()
    val brain by viewModel.brain.collectAsState()
    val events by viewModel.events.collectAsState()
    val loading by viewModel.loading.collectAsState()
    val error by viewModel.error.collectAsState()
    val toast by viewModel.toast.collectAsState()
    val busyAction by viewModel.busyAction.collectAsState()

    val endpoint by viewModel.endpoint.collectAsState()
    val ligado by viewModel.ligado.collectAsState()
    val testando by viewModel.testando.collectAsState()
    val diagnostico by viewModel.diagnostico.collectAsState()
    val origemDescoberta by viewModel.origemDescoberta.collectAsState()

    // Abre sozinho quando o primeiro refresh falhou: um ecrã vazio sem
    // explicação é o pior resultado possível para quem instala o APK.
    //
    // Mas primeiro **procura**. Antes desta versão o ecrã abria logo e
    // pedia um endereço a quem não tem como o saber. Agora tenta a
    // descoberta uma vez, sozinho; o ecrã só aparece se ela não encontrar
    // nada. Pedir ao utilizador para colar um URL que a app pode ler
    // sozinha é trabalho que não devia existir.
    // O ecrã de ligação manual NUNCA abre sozinho: vive dentro das
    // Configurações, atrás de «Avançado», para quem precisar mesmo.
    var mostrarConfiguracoes by remember { mutableStateOf(false) }
    var mostrarLigacao by remember { mutableStateOf(false) }
    var procurouSozinho by remember { mutableStateOf(false) }
    // Sem servidor configurado o ecrã de ligação abre JÁ, sem esperar pela
    // descoberta. Antes, o APK compilado pelo CI (que sai com `url=""`)
    // abria a app, tentava dez chamadas a um endereço vazio e fechava-se
    // sozinho — o utilizador nunca via este ecrã nem percebia o que faltava.
    val semServidor by viewModel.erroDeLigacao.collectAsState()
    // Sem endereço não se abre um diálogo a pedir um URL a quem não tem como o
    // saber — PROCURA-SE primeiro, que é o que o servidor já publica no ramo
    // `estado-servidor`. O diálogo só aparece se a procura não encontrar nada.
    //
    // Antes isto abria o diálogo imediatamente e punha a procura a correr por
    // trás. Resultado no telemóvel do utilizador (2026-12-07): uma caixa a
    // pedir «indique o endereço do backend» sobre uma app que tinha um
    // servidor publicado e a funcionar. Pedir trabalho ao utilizador quando a
    // app o pode fazer sozinha é o defeito; o diálogo é só o sintoma.
    LaunchedEffect(semServidor) {
        if (semServidor && !procurouSozinho) {
            procurouSozinho = true
            // Procura, não pergunta. Se não encontrar, a app diz que não
            // encontrou — e o sítio para corrigir é Configurações → Avançado.
            // Pedir um URL a quem não tem como o saber é o defeito que a
            // Fase 3 existe para eliminar.
            viewModel.descobrirBackend()
        }
    }
    LaunchedEffect(status, loading, ligado) {
        val semDados = status == null && !loading
        if (semDados && ligado != true && !procurouSozinho) {
            procurouSozinho = true
            // Sem dados e sem ligação: procura-se. O ecrã de ligação NÃO se
            // abre — o critério 1 da Fase 3 é precisamente que ele não volte
            // ao arranque. Se a procura falhar, o aviso fica na barra e o
            // caminho para corrigir é Configurações → Avançado.
            viewModel.descobrirBackend()
        }
    }

    var tab by remember { mutableStateOf(abaPedida.value) }
    // O widget pode pedir uma aba com a app já aberta (singleTop): segue-se o
    // pedido em vez de ignorar.
    LaunchedEffect(abaPedida.value) { tab = abaPedida.value }
    var showKillDialog by remember { mutableStateOf(false) }
    var killReason by remember { mutableStateOf("") }

    // O botão «voltar» do Android fecha as Configurações em vez de sair da
    // app. Sem isto, quem entrar nas Configurações e carregar em «voltar» sai
    // da app inteira — um comportamento que ninguém espera num ecrã que se
    // abriu por cima das abas.
    androidx.activity.compose.BackHandler(enabled = mostrarConfiguracoes) {
        if (mostrarLigacao) mostrarLigacao = false else mostrarConfiguracoes = false
    }

    val snackbarHostState = remember { SnackbarHostState() }
    val killEngaged = status?.killSwitch?.engaged == true
    val pendingCount = status?.approvals?.pending ?: approvals.size
    val criticalCount = status?.approvals?.critical ?: 0

    LaunchedEffect(toast) {
        toast?.let {
            snackbarHostState.showSnackbar(it)
            viewModel.consumeToast()
        }
    }
    LaunchedEffect(error) {
        error?.let {
            snackbarHostState.showSnackbar(it)
            viewModel.dismissError()
        }
    }

    if (mostrarConfiguracoes) {
        // As Configurações ocupam o ecrã inteiro, sem abas nem barra do topo:
        // é um sítio onde se vai por vontade própria e de onde se sai com a
        // seta, não uma sexta aba que compete com o trabalho do dia-a-dia.
        SettingsScreen(
            endpointAtual = endpoint,
            ligado = ligado,
            origemDescoberta = origemDescoberta,
            versao = versaoVisivel(),
            tokenDoBuild = viewModel.tokenDoBuild(),
            onVoltar = { mostrarConfiguracoes = false },
            onAbrirLigacaoManual = { mostrarConfiguracoes = false; mostrarLigacao = true },
            onDescobrir = { viewModel.descobrirBackend() },
            aDescobrir = aDescobrir,
        )
    } else {

        Scaffold(
            snackbarHost = { SnackbarHost(snackbarHostState) },
            containerColor = HoldingsColors.Background,
            topBar = {
                TopAppBar(
                    colors = TopAppBarDefaults.topAppBarColors(
                        containerColor = HoldingsColors.Surface,
                        titleContentColor = HoldingsColors.TextPrimary,
                    ),
                    title = {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Surface(
                                shape = RoundedCornerShape(10.dp),
                                color = HoldingsColors.Accent.copy(alpha = 0.16f),
                                modifier = Modifier.size(36.dp),
                            ) {
                                Box(contentAlignment = Alignment.Center) {
                                    Icon(
                                        imageVector = Icons.Filled.PowerSettingsNew,
                                        contentDescription = null,
                                        tint = HoldingsColors.Accent,
                                        modifier = Modifier.size(20.dp),
                                    )
                                }
                            }
                            Spacer(Modifier.width(10.dp))
                            Column {
                                Text(
                                    "Automaton Holding",
                                    style = MaterialTheme.typography.titleMedium,
                                    fontWeight = FontWeight.Bold,
                                )
                                Text(
                                    if (killEngaged) "SISTEMA CONGELADO"
                                    else "Fase ${status?.treasury?.phase ?: 1} · " +
                                        "$pendingCount pendentes",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = if (killEngaged) HoldingsColors.Danger
                                    else HoldingsColors.TextMuted,
                                )
                                // A versão instalada, no ecrã, sempre visível.
                                //
                                // Porque: até 2026-12-07 o APK não dizia em lado
                                // nenhum que versão era. O utilizador instalava um
                                // ficheiro, o link no documento apontava para outro
                                // build, e não havia forma de saber — no telefone —
                                // se a actualização tinha entrado. «Já instalaste?»
                                // era uma pergunta sem resposta possível.
                                //
                                // O sufixo «debug» não é decoração: o PACOTE desta
                                // build termina em `.debug` e instala ao lado de um
                                // release, não por cima. Quem vir «1.0.0 debug» sabe
                                // exactamente o que tem na mão.
                                Text(
                                    "v${BuildConfig.VERSION_NAME}" +
                                        if (BuildConfig.DEBUG) " debug" else "",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = HoldingsColors.TextMuted,
                                )
                            }
                        }
                    },
                    actions = {
                        // Indicador de ligação: verde quando o backend respondeu,
                        // vermelho quando não, cinza quando por testar.
                        //
                        // JÁ NÃO ABRE O DIÁLOGO DE LIGAÇÃO. Um indicador de
                        // estado que, ao ser tocado, pede um URL é o ecrã «Ligar
                        // ao backend» a voltar pela porta do lado. O toque leva às
                        // Configurações, onde a ligação manual vive em «Avançado».
                        IconButton(onClick = { mostrarConfiguracoes = true }) {
                            Icon(
                                imageVector = if (ligado == false) Icons.Filled.WifiOff
                                else Icons.Filled.Wifi,
                                contentDescription = "Ligação ao backend: $endpoint",
                                tint = when (ligado) {
                                    true -> HoldingsColors.Accent
                                    false -> HoldingsColors.Danger
                                    null -> HoldingsColors.TextMuted
                                },
                            )
                        }
                        IconButton(onClick = { viewModel.refreshAll() }) {
                            if (loading) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(18.dp),
                                    color = HoldingsColors.Accent,
                                    strokeWidth = 2.dp,
                                )
                            } else {
                                Icon(
                                    Icons.Filled.Refresh,
                                    contentDescription = "Actualizar",
                                    tint = HoldingsColors.TextMuted,
                                )
                            }
                        }
                        // ====== BOTÃO VERMELHO: KILL SWITCH ======
                        Surface(
                            shape = RoundedCornerShape(12.dp),
                            color = if (killEngaged) HoldingsColors.Danger
                            else HoldingsColors.DangerDark,
                            border = BorderStroke(2.dp, HoldingsColors.Danger),
                            modifier = Modifier
                                .padding(end = 12.dp)
                                .size(46.dp)
                                .clickable {
                                    if (killEngaged) viewModel.releaseKillSwitch()
                                    else showKillDialog = true
                                },
                        ) {
                            Box(contentAlignment = Alignment.Center) {
                                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                                    Icon(
                                        Icons.Filled.PowerSettingsNew,
                                        contentDescription = "Kill switch",
                                        tint = Color.White,
                                        modifier = Modifier.size(20.dp),
                                    )
                                    Text(
                                        if (killEngaged) "LIVRE" else "STOP",
                                        style = MaterialTheme.typography.labelSmall,
                                        color = Color.White,
                                        fontSize = MaterialTheme.typography.labelSmall.fontSize,
                                    )
                                }
                            }
                        }
                    },
                )
            },
            bottomBar = {
                NavigationBar(
                    containerColor = HoldingsColors.Surface,
                    tonalElevation = 0.dp,
                ) {
                    HoldingTab.entries.forEach { item ->
                        val selected = tab == item
                        NavigationBarItem(
                            selected = selected,
                            onClick = { tab = item },
                            icon = {
                                if (item == HoldingTab.APPROVALS && pendingCount > 0) {
                                    BadgedBox(badge = {
                                        Badge(
                                            containerColor = if (criticalCount > 0)
                                                HoldingsColors.Danger else HoldingsColors.Accent
                                        ) { Text(pendingCount.toString()) }
                                    }) {
                                        Icon(item.icon, contentDescription = item.label)
                                    }
                                } else {
                                    Icon(item.icon, contentDescription = item.label)
                                }
                            },
                            // «Esquadrões» é a etiqueta mais longa e partia em
                            // duas linhas na barra de 5 abas (visto num screenshot
                            // do emulador: "Esquadrõe" / "s"), empurrando o ícone
                            // para cima. Uma linha, corpo menor.
                            label = {
                                Text(
                                    item.label,
                                    maxLines = 1,
                                    softWrap = false,
                                    overflow = TextOverflow.Ellipsis,
                                    textAlign = TextAlign.Center,
                                    fontSize = 10.sp,
                                )
                            },
                            colors = NavigationBarItemDefaults.colors(
                                selectedIconColor = HoldingsColors.Accent,
                                selectedTextColor = HoldingsColors.Accent,
                                unselectedIconColor = HoldingsColors.TextMuted,
                                unselectedTextColor = HoldingsColors.TextMuted,
                                indicatorColor = HoldingsColors.Accent.copy(alpha = 0.12f),
                            ),
                        )
                    }
                }
            },
        ) { padding ->
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(padding)
                    .background(HoldingsColors.Background)
            ) {
                when (tab) {
                    HoldingTab.LIVE_OPS -> LiveOpsScreen(
                        events = events,
                        status = status,
                        onClear = viewModel::clearEvents,
                        onRunCycle = viewModel::runCycle,
                        busy = busyAction == "cycle",
                        timeline = missao,
                        timelineLigada = timelineLigada,
                        timelineErro = timelineErro,
                        eventoExpandido = eventoExpandido,
                        onExpandirEvento = timelineVm::alternarExpansao,
                        onRefreshTimeline = timelineVm::refresh,
                        // O URL que a app já usa para falar com o backend — o
                        // mesmo que o EndpointDiscovery resolve. Não há um
                        // segundo endereço para o utilizador copiar.
                        baseUrl = endpoint,
                    )

                    HoldingTab.APPROVALS -> ApprovalDeckScreen(
                        approvals = approvals,
                        // Pedido vindo de uma notificação («Aprovar»/«Rejeitar»
                        // no ecrã de bloqueio). O ecrã destaca o cartão e pede
                        // biometria já — a decisão nunca é tomada a partir da
                        // notificação, só acelerada até ao diálogo certo.
                        // O ecrã espera `(id, decisao)`; o estado guarda o
                        // objecto. A conversão é aqui para o ecrã não ter de
                        // conhecer o tipo da Activity.
                        pedidoDaNotificacao = decisaoPedida.value?.let {
                            it.approvalId to it.decisao
                        },
                        onPedidoTratado = { decisaoPedida.value = null },
                        biometrics = biometrics,
                        activity = activity,
                        // Sem `?: 63.5`: sem taxa publicada, os montantes em
                        // meticais ficam «—» em vez de calculados com um câmbio
                        // inventado.
                        currencyRate = treasury?.channels?.fx?.usdMzn,
                        onDecide = { id, approve, bio ->
                            viewModel.decideApproval(id, approve, bio)
                        },
                        busyAction = busyAction,
                    )

                    HoldingTab.TREASURY -> TreasuryScreen(
                        treasury = treasury,
                        ownerPocketUsd = treasury?.channels?.ownerPocketUsd
                              ?: treasury?.snapshot?.distributableOwnerUsd,
                        onRequestPayout = { amount, channel, onCreated ->
                            viewModel.requestPayout(amount, channel, onCreated)
                        },
                        onOpenApprovals = { tab = HoldingTab.APPROVALS },
                        onRefreshQuote = viewModel::refreshAll,
                        busyAction = busyAction,
                        paypal = paypal,
                        cobranca = cobranca,
                        onCriarCobranca = viewModel::criarCobranca,
                        onLimparCobranca = viewModel::limparCobranca,
                    )

                    HoldingTab.GOVERNANCE -> GovernanceScreen(
                        governance = governance,
                        status = status,
                        validation = validation,
                        ai = ai,
                        brain = brain,
                        busy = loading,
                        // O erro global (inclui «Falha ao carregar agentes de
                        // IA»). Antes a Diretoria não o recebia e a falha
                        // traduzia-se em cartões ausentes, sem explicação.
                        erro = error,
                    )

                    HoldingTab.SQUADS -> SquadsPortfolioScreen(
                        portfolio = portfolio,
                        biometrics = biometrics,
                        activity = activity,
                        onKill = { id, cause, bio, onDone ->
                            viewModel.killSquad(id, cause, bio, onDone)
                        },
                        busyAction = busyAction,
                    )
                }
            }
        }

        // ---------------- Diálogo de confirmação do kill switch ----------------
        if (showKillDialog) {
            AlertDialog(
                onDismissRequest = { showKillDialog = false },
                containerColor = HoldingsColors.Surface,
                titleContentColor = HoldingsColors.TextPrimary,
                textContentColor = HoldingsColors.TextMuted,
                title = { Text("Accionar KILL SWITCH?") },
                text = {
                    Column {
                        Text(
                            "Congela todos os agentes, ciclos e gastos em menos de " +
                                "1 segundo. O sistema só retoma depois de libertares.",
                            style = MaterialTheme.typography.bodyMedium,
                        )
                        Spacer(Modifier.height(12.dp))
                        OutlinedTextField(
                            value = killReason,
                            onValueChange = { killReason = it },
                            label = { Text("Motivo (registado na auditoria)") },
                            modifier = Modifier.fillMaxWidth(),
                            singleLine = true,
                        )
                    }
                },
                confirmButton = {
                    Button(
                        onClick = {
                            viewModel.engageKillSwitch(
                                killReason.ifBlank { "paragem de emergência (APK)" }
                            )
                            killReason = ""
                            showKillDialog = false
                        },
                        colors = ButtonDefaults.buttonColors(
                            containerColor = HoldingsColors.Danger,
                            contentColor = Color.White,
                        ),
                    ) { Text("PARAR TUDO") }
                },
                dismissButton = {
                    TextButton(onClick = { showKillDialog = false }) {
                        Text("Cancelar", color = HoldingsColors.TextMuted)
                    }
                },
            )
        }

        // ---------------- Ecrã de ligação ao backend ----------------
        if (mostrarLigacao) {
            ConnectionDialog(
                endpointAtual = endpoint,
                tokenAtual = tokenAtualDoModelo(viewModel),
                ligado = ligado,
                testando = testando,
                diagnostico = diagnostico,
                onTestar = { url, tk -> viewModel.testarELigar(url, tk) },
                onFechar = { mostrarLigacao = false },
                onDescobrir = { viewModel.descobrirBackend() },
                aDescobrir = aDescobrir,
            )
        }

        // Aviso persistente quando o sistema está congelado.
        AnimatedVisibility(visible = killEngaged) {
            Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.TopCenter) {
                Surface(
                    color = HoldingsColors.Danger.copy(alpha = 0.92f),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 4.dp),
                ) {
                    Text(
                        "🔴 KILL SWITCH ACTIVO — ${status?.killSwitch?.reason ?: "paragem"}",
                        modifier = Modifier.padding(8.dp),
                        color = Color.White,
                        textAlign = TextAlign.Center,
                        style = MaterialTheme.typography.labelLarge,
                    )
                }
            }
        }
    }
}

/**
 * O token nunca é mostrado no ecrã de ligação por omissão: expô-lo num ecrã
 * que se abre no meio do trabalho é um risco desnecessário. O campo começa
 * vazio e só substitui o existente se o utilizador escrever algo.
 */
private fun tokenAtualDoModelo(viewModel: HoldingViewModel): String = ""
