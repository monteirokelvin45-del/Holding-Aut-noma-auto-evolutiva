package com.automaton.holding.widgeta

import android.content.Context
import android.content.ComponentName
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.GlanceId
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.LocalContext
import androidx.glance.action.ActionParameters
import androidx.glance.action.actionParametersOf
import androidx.glance.action.actionStartActivity
import androidx.glance.action.clickable
// NOTA: `ActionCallback` e `actionRunCallback` NÃO estão em androidx.glance.action
// (o `clickable` está). Vivem no artefacto glance-appwidget. A primeira versão
// importou-os do sítio errado e o compilador devolveu «Unresolved reference».
import androidx.glance.appwidget.action.ActionCallback
import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.GlanceAppWidget
import androidx.glance.appwidget.GlanceAppWidgetManager
import androidx.glance.appwidget.GlanceAppWidgetReceiver
import androidx.glance.appwidget.cornerRadius
import androidx.glance.appwidget.provideContent
import androidx.glance.background
import androidx.glance.layout.Alignment
import androidx.glance.layout.Column
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.width
import androidx.glance.state.PreferencesGlanceStateDefinition
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import androidx.work.WorkManager
import com.automaton.holding.MainActivity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * O widget: saldo, aprovações e kill switch — sem abrir a app.
 *
 * O que este widget **não** faz, e é de propósito: levantar dinheiro. Um saque
 * exige biometria e cria uma aprovação que tem de ser confirmada na Mesa de
 * Aprovações (ver o comentário em `TreasuryScreen`). Um botão de widget não tem
 * `BiometricPrompt`; pô-lo lá a criar um pedido sem biometria seria o atalho
 * que o próprio backend recusa. O botão «Levantar» abre o ecrã do Tesouro, onde
 * o fluxo a sério acontece.
 *
 * O que ele faz a sério:
 *  - «Congelar» → `POST /kill-switch/engage`, o mesmo caminho do botão
 *    vermelho da app. Reversível e não gasta nada, por isso é seguro a partir
 *    do ecrã de bloqueio;
 *  - «Retomar» → `POST /kill-switch/release`.
 *
 * Todo o texto vem de [ResumoDoWidget], que é testado em JVM. Aqui só se
 * desenha — e é por isso que este ficheiro pode falhar a compilar no CI sem que
 * a lógica (a parte que mente ou não mente) fique sem testes.
 */
class WidgetDaHolding : GlanceAppWidget() {

    override val stateDefinition = PreferencesGlanceStateDefinition

    override suspend fun provideGlance(context: Context, id: GlanceId) {
        // Lê o cache ANTES de desenhar: o ecrã nunca fica em branco à espera de
        // rede. Se houver dados frescos, o trabalho periódico substitui-os.
        val linhas = ResumoDoWidget.de(
            EstadoGuardado.ler(context),
            System.currentTimeMillis(),
            EstadoGuardado.ultimoSucessoMs(context),
        )
        provideContent {
            GlanceTheme {
                Cartao(linhas)
            }
        }
    }

    @Composable
    private fun Cartao(linhas: LinhasDoWidget) {
        val texto = Color(0xFFE6EDF3)
        val suave = texto.copy(alpha = 0.62f)
        val contexto = LocalContext.current

        Column(
            modifier = GlanceModifier
                .fillMaxSize()
                .background(Color(0xFF0E1116))
                .cornerRadius(20.dp)
                .padding(14.dp)
                .clickable(actionStartActivity<MainActivity>()),
        ) {
            Text(
                text = "AUTOMATON HOLDING",
                style = TextStyle(
                    color = ColorProvider(Color(0xFF7D8590)),
                    fontSize = 10.sp,
                    fontWeight = FontWeight.Bold,
                ),
                modifier = GlanceModifier.fillMaxWidth(),
            )
            Spacer(GlanceModifier.height(6.dp))
            Selo(linhas.selo, linhas.seloPerigo)
            Spacer(GlanceModifier.height(8.dp))
            Text(
                text = linhas.saldo,
                style = TextStyle(
                    color = ColorProvider(texto),
                    fontSize = 26.sp,
                    fontWeight = FontWeight.Bold,
                ),
            )
            Text(
                text = "${linhas.rotuloSaldo} · património ${linhas.patrimonio}",
                style = TextStyle(color = ColorProvider(suave), fontSize = 11.sp),
            )
            Spacer(GlanceModifier.height(6.dp))
            Text(
                text = linhas.fase,
                style = TextStyle(color = ColorProvider(suave), fontSize = 11.sp),
            )
            Text(
                text = linhas.aprovacoes,
                style = TextStyle(color = ColorProvider(texto), fontSize = 12.sp),
            )
            Spacer(GlanceModifier.height(10.dp))
            LinhaDeBotoes(linhas)
            Spacer(GlanceModifier.height(6.dp))
            Text(
                text = linhas.rodape,
                style = TextStyle(color = ColorProvider(suave), fontSize = 9.sp),
            )
        }
    }

    @Composable
    private fun LinhaDeBotoes(linhas: LinhasDoWidget) {
        val contexto = LocalContext.current
        Row(
            modifier = GlanceModifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (linhas.temDados) {
                // O mesmo callback serve os dois botões; o parâmetro diz qual.
                Botao(
                    rotulo = if (linhas.congelado) "Retomar" else "Congelar",
                    cor = if (linhas.congelado) Color(0xFF1F6FEB) else Color(0xFFDA3633),
                    congelar = !linhas.congelado,
                )
            } else {
                // Sem dados não se acciona nada: um kill switch às cegas é pior
                // que nenhum, porque não se sabe o que está a ser parado.
                Botao(rotulo = "Congelar", cor = Color(0xFF30363D), congelar = null)
            }
            Spacer(GlanceModifier.width(8.dp))
            Text(
                text = "Levantar",
                style = TextStyle(
                    color = ColorProvider(Color.White),
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold,
                ),
                modifier = GlanceModifier
                    .fillMaxWidth()
                    .background(Color(0xFF21262D))
                    .cornerRadius(10.dp)
                    .padding(8.dp)
                    .clickable(
                        actionStartActivity(
                            ComponentName(contexto, MainActivity::class.java),
                            actionParametersOf(
                                ActionParameters.Key<String>(MainActivity.EXTRA_TAB) to MainActivity.TAB_TESOURO,
                            ),
                        )
                    ),
            )
        }
    }

    /**
     * @param congelar `true` congela, `false` retoma, `null` desactiva o botão
     *   (sem dados não há o que congelar com sentido).
     */
    @Composable
    private fun Botao(rotulo: String, cor: Color, congelar: Boolean?) {
        val base = GlanceModifier
            .fillMaxWidth()
            .background(cor)
            .cornerRadius(10.dp)
            .padding(espaco(8))

        val modificador = if (congelar == null) {
            base
        } else {
            base.clickable(
                actionRunCallback(
                    AccaoCongelar::class.java,
                    actionParametersOf(PARAMETRO_CONGELAR to congelar),
                )
            )
        }

        Text(
            text = rotulo,
            style = TextStyle(
                color = ColorProvider(Color.White),
                fontSize = 12.sp,
                fontWeight = FontWeight.Bold,
            ),
            modifier = modificador,
        )
    }

    @Composable
    private fun Selo(texto: String, perigo: Boolean) {
        Row(modifier = GlanceModifier.fillMaxWidth()) {
            Text(
                text = "● $texto",
                style = TextStyle(
                    color = ColorProvider(Color.White),
                    fontSize = 9.sp,
                    fontWeight = FontWeight.Bold,
                ),
                modifier = GlanceModifier
                    .background(if (perigo) Color(0xFFDA3633) else Color(0xFF238636))
                    .cornerRadius(6.dp)
                    .padding(espaco(5)),
            )
        }
    }

    companion object {
        /** Parâmetro que distingue «Congelar» de «Retomar» no mesmo callback. */
        val PARAMETRO_CONGELAR = ActionParameters.Key<Boolean>("congelar")

        /** Redesenha todas as instâncias do widget a partir do cache. */
        suspend fun atualizarTudo(context: Context) {
            val ids = GlanceAppWidgetManager(context).getGlanceIds(WidgetDaHolding::class.java)
            ids.forEach { id -> WidgetDaHolding().update(context, id) }
        }
    }
}

/** Um Dp igual em todos os lados — só para as chamadas ficarem curtas. */
private fun espaco(valor: Int): Dp = valor.dp

/**
 * Acciona ou liberta o kill switch a partir do widget.
 *
 * É uma classe só (e não duas) porque o `actionRunCallback` do Glance exige um
 * tipo resolvido em tempo de execução. O parâmetro `congelar` distingue os
 * dois botões.
 */
class AccaoCongelar : ActionCallback {
    override suspend fun onAction(
        context: Context,
        glanceId: GlanceId,
        parameters: ActionParameters,
    ) {
        // `onAction` já é `suspend` e o Glance espera que termine, por isso não
        // é preciso lançar um Job próprio: devolver `Job?` (a assinatura que eu
        // tinha inventado) não compila — «'onAction' overrides nothing».
        val congelar = parameters[WidgetDaHolding.PARAMETRO_CONGELAR] ?: true
        // O Glance chama isto na thread principal; a rede vai para IO.
        withContext(Dispatchers.IO) {
            val cliente = ClienteDoWidget(context)
            val resultado = if (congelar) {
                cliente.accionarKillSwitch("congelado a partir do widget")
            } else {
                cliente.libertarKillSwitch()
            }
            resultado.fold(
                onSuccess = { resposta -> EstadoGuardado.aplicarKillSwitch(context, resposta.state) },
                // Rede em baixo: não se inventa estado. O selo mantém-se e o
                // rodapé envelhece, que é a verdade.
                onFailure = { erro -> android.util.Log.w("WidgetHolding", "kill switch: ${erro.message}") },
            )
            WidgetDaHolding.atualizarTudo(context)
        }
    }
}

/** Receiver: quem o Android chama quando o widget é criado ou actualizado. */
class ReceiverDoWidget : GlanceAppWidgetReceiver() {
    override val glanceAppWidget: GlanceAppWidget = WidgetDaHolding()

    override fun onEnabled(context: Context) {
        super.onEnabled(context)
        TrabalhoDoWidget.agendar(context)
        TrabalhoDoWidget.correrAgora(context)
    }

    override fun onUpdate(
        context: Context,
        appWidgetManager: android.appwidget.AppWidgetManager,
        appWidgetIds: IntArray,
    ) {
        super.onUpdate(context, appWidgetManager, appWidgetIds)
        // O `updatePeriodMillis` do XML é 0: quem manda é o WorkManager e o
        // toque. Dois mecanismos a competir davam dois pedidos.
        TrabalhoDoWidget.correrAgora(context)
    }

    override fun onDisabled(context: Context) {
        super.onDisabled(context)
        WorkManager.getInstance(context).cancelUniqueWork(TrabalhoDoWidget.nomeDoPeriodico())
    }
}
