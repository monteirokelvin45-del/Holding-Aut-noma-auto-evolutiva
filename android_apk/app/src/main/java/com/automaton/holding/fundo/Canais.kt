package com.automaton.holding.fundo

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.os.Build
import androidx.core.app.NotificationManagerCompat

/**
 * Os dois canais de notificação da holding — e porque são dois.
 *
 * Misturar tudo num canal só é o erro clássico: o Presidente silencia o canal
 * porque lhe apitam decisões de negócio a meio da noite, e a partir daí
 * também deixa de ver as decisões que contam. Dois canais dão-lhe um
 * interruptor por *tipo* de assunto, que é o que ele quer controlar.
 *
 *  - `Decisões pendentes` — alta prioridade, som, heads-up. Um pedido de
 *    aprovação pára a holding até ser decidido; tem de interromper.
 *  - `Actividade em fundo` — mínima, silenciosa, sem som nem vibração. É o
 *    serviço a dizer «estou vivo». Nunca deve chamar a atenção.
 *
 * A `low importance` do canal de fundo não é timidez: no Android, importance
 * baixa é o que mantém a notificação persistente sem a tornar intrusiva, que
 * é exactamente o contrato de um serviço em primeiro plano.
 */
object Canais {

    const val DECISOES = "decisoes_pendentes"
    const val FUNDO = "actividade_fundo"

    /** Id fixo da notificação do serviço: uma só, sempre substituída. */
    const val ID_SERVICO = 4101

    fun criar(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val gestor = context.getSystemService(NotificationManager::class.java) ?: return

        val decisoes = NotificationChannel(
            DECISOES,
            "Decisões pendentes",
            NotificationManager.IMPORTANCE_HIGH,
        ).apply {
            description = "Pedidos que param a holding até o Presidente decidir."
            enableVibration(true)
            enableLights(true)
            // Sem `setSound(null)`: o som por omissão é o que faz o telefone
            // apitar no bolso. É o objectivo deste canal.
        }

        val fundo = NotificationChannel(
            FUNDO,
            "Actividade em fundo",
            NotificationManager.IMPORTANCE_LOW,
        ).apply {
            description = "A holding está ligada. Silencioso por desenho."
            setSound(null, null)
            enableVibration(false)
            setShowBadge(false)
        }

        gestor.createNotificationChannels(listOf(decisoes, fundo))
    }

    /**
     * O Presidente autorizou notificações?
     *
     * No Android 13+ sem esta permissão o serviço em primeiro plano não
     * aparece — e um serviço invisível é morto pelo sistema sem aviso. Por
     * isso é que a app pergunta antes de o arrancar.
     */
    fun permitidas(context: Context): Boolean =
        NotificationManagerCompat.from(context).areNotificationsEnabled()
}
