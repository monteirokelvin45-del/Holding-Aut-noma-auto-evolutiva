package com.automaton.holding.fundo

import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import com.automaton.holding.MainActivity
import com.automaton.holding.R

/**
 * «Automaton Holding activa» — o serviço que mantém a app viva.
 *
 * ## Porque é preciso
 *
 * Um `ViewModel` não sobrevive ao ecrã desligado, e um `CoroutineScope` da
 * activity morre com ela. Sem um serviço em primeiro plano, a app que «já vem
 * ligada» desliga-se assim que o Presidente guarda o telefone no bolso — e o
 * pedido era exactamente o contrário: ficar ligada e não morrer.
 *
 * ## O que faz, e o que não faz
 *
 * Faz: mantém o processo em primeiro plano com uma notificação discreta no
 * canal `Actividade em fundo`, e diz ao sistema que está a fazer algo que
 * justifica a existência (`dataSync`).
 *
 * **Não** faz polling. Não há ciclo a bater no servidor a cada N segundos —
 * isso é a receita para a bateria desaparecer e para o Android matar o
 * serviço por abuso. As aprovações chegam por push (FCM) quando configurado,
 * e o `TrabalhoDeSincronizacao` cobre a falha desse caminho. Este serviço
 * existe para o processo não ser congelado entre um e outro.
 *
 * ## O consentimento
 *
 * `devePerguntar` / `marcarResposta`: no primeiro arranque a app pergunta
 * ao Presidente se quer a holding sempre ligada, e guarda a resposta. Arrancar um serviço
 * persistente sem perguntar seria tomar uma decisão que não é nossa — e um
 * utilizador que não sabe porque tem uma notificação permanente desinstala.
 */
class ServicoDaHolding : Service() {

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        Canais.criar(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val notificacao = construirNotificacao()
        try {
            // O tipo `dataSync` é obrigatório a partir do Android 14: sem ele
            // o sistema lança `MissingForegroundServiceTypeException` e a app
            // *rebenta* ao arrancar. É o tipo certo para «sincronizar estado
            // com o servidor da holding».
            ServiceCompat.startForeground(
                this,
                Canais.ID_SERVICO,
                notificacao,
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q)
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
                else 0,
            )
        } catch (exc: Exception) {
            // Um serviço que não consegue subir não pode derrubar a app.
            // O WorkManager continua a sincronizar: perde-se a persistência,
            // não a funcionalidade.
            Log.w(TAG, "Serviço em primeiro plano recusado: ${exc.message}")
            stopSelf()
            return START_NOT_STICKY
        }
        // `START_STICKY`: se o sistema matar o processo por memória, volta a
        // arrancá-lo. É a diferença entre «a app morreu» e «a app esteve
        // adormecida».
        return START_STICKY
    }

    /**
     * O sistema pediu para parar: o `dataSync` tem um limite de tempo.
     *
     * ## O limite que quase passou despercebido
     *
     * A partir do Android 15 (API 35 — o `targetSdk` deste APK), um serviço
     * em primeiro plano do tipo `dataSync` **não pode correr mais de 6 horas
     * em cada janela de 24**. Não é uma sugestão: o sistema chama este método
     * e, se o serviço não parar, mata-o de qualquer forma.
     *
     * Um serviço que promete «nunca morre» e morre todos os dias às 6 horas
     * seria pior do que não existir: quebra a promessa em silêncio e o
     * Presidente só descobre quando perde uma decisão.
     *
     * A resposta honesta: parar quando o sistema manda, e contar com o
     * `ArranqueNoBoot` + WorkManager para voltar. O WorkManager de 15 minutos
     * é a via que **não tem este limite** — é por isso que ele existe, e não
     * apenas como plano B do push.
     */
    override fun onTimeout(startId: Int) {
        Log.i(TAG, "Limite de 6h do dataSync atingido: a parar o serviço.")
        pararLimpo()
    }

    @Deprecated("Assinatura antiga, mantida porque o Android < 15 a chama.")
    override fun onTimeout(startId: Int, fgsType: Int) {
        onTimeout(startId)
    }

    private fun pararLimpo() {
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun construirNotificacao(): Notification {
        val abrir = PendingIntent.getActivity(
            this, 0,
            Intent(this, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            },
            PendingIntent.FLAG_IMMUTABLE,
        )

        return NotificationCompat.Builder(this, Canais.FUNDO)
            .setContentTitle("Automaton Holding activa")
            .setContentText("Ligada ao servidor. Toque para abrir.")
            .setSmallIcon(R.drawable.ic_stat_holding)
            .setContentIntent(abrir)
            // `setOngoing(true)` é o que impede o gesto de deslizar para
            // fechar: a notificação representa um serviço a correr, não um
            // aviso. Sem isto, deslizar matava o serviço em silêncio.
            .setOngoing(true)
            .setSilent(true)
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setShowWhen(false)
            .build()
    }

    companion object {
        private const val TAG = "HoldingServico"
        private const val PREFS = "holding_fundo"
        private const val CHAVE_PERGUNTADO = "servico_perguntado"
        private const val CHAVE_CONSENTIU = "servico_consentido"

        fun arrancar(context: Context) {
            // Recusa registada = não se arranca, venha o pedido de onde vier.
            // Um serviço persistente que o dono recusou é a definição de
            // abuso, mesmo que o código o peça por engano.
            if (!devePerguntar(context) && !consentiu(context)) {
                Log.i(TAG, "Serviço não arranca: o Presidente recusou.")
                return
            }
            val intencao = Intent(context, ServicoDaHolding::class.java)
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intencao)
                } else {
                    context.startService(intencao)
                }
            } catch (exc: Exception) {
                // Em Android 12+ arrancar um serviço em segundo plano a partir
                // do fundo é proibido e lança `ForegroundServiceStartNotAllowed`.
                Log.w(TAG, "Não foi possível arrancar o serviço: ${exc.message}")
            }
        }

        fun parar(context: Context) {
            context.stopService(Intent(context, ServicoDaHolding::class.java))
        }

        /**
         * O Presidente já respondeu à pergunta do serviço?
         *
         * `false` significa «ainda não perguntámos», e é isso que
         * `devePerguntar` devolve. Distinguir «não perguntado» de «disse não»
         * exige uma segunda chave — e a diferença importa:
         *
         *  - **não perguntado** → não arrancar nada; perguntar no arranque;
         *  - **disse não** → não arrancar NUNCA, nem no boot nem depois de
         *    uma actualização. Uma recusa não expira.
         *
         * Sem esta distinção, `MY_PACKAGE_REPLACED` (que dispara a cada
         * instalação) combinado com `!devePerguntar` arrancava o serviço a
         * quem tinha dito «Não» — bastava actualizar a app. O teste do
         * emulador faz `pm clear` seguido de instalação; era exactamente
         * esta a sequência que o disparava.
         */
        fun consentiu(context: Context): Boolean {
            val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            return prefs.getBoolean(CHAVE_PERGUNTADO, false) &&
                prefs.getBoolean(CHAVE_CONSENTIU, false)
        }

        fun marcarResposta(context: Context, consentiu: Boolean) {
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit()
                .putBoolean(CHAVE_PERGUNTADO, true)
                .putBoolean(CHAVE_CONSENTIU, consentiu)
                .apply()
        }

        fun devePerguntar(context: Context): Boolean =
            !context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .getBoolean(CHAVE_PERGUNTADO, false)


    }
}
