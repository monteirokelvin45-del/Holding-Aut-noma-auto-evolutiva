package com.automaton.holding.fundo

import android.Manifest
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.automaton.holding.MainActivity
import com.automaton.holding.R
import com.automaton.holding.data.ApprovalItem

/**
 * As notificações de decisão: Aprovar / Rejeitar / Abrir.
 *
 * ## O que a notificação NÃO faz
 *
 * **Não aprova nada.** Um botão de notificação não pode pedir biometria — o
 * `BiometricPrompt` precisa de uma `FragmentActivity` em primeiro plano. Um
 * botão que decidisse directamente contornava a biometria, que é requisito
 * desde a fase anterior e é o que impede alguém que encontre o telefone
 * desbloqueado de publicar em nome do Presidente.
 *
 * Por isso os botões de Aprovar e Rejeitar **abrem a app no pedido certo, com
 * a intenção já registada**, e a app pede a biometria antes de enviar a
 * decisão. O caminho é mais longo por um toque e é o único honesto: a
 * alternância entre «notificação decide» e «notificação pede biometria» não
 * existe no Android.
 *
 * ## Porque uma notificação por pedido, e não uma resumo
 *
 * Uma notificação-resumo obriga a abrir a app para saber o que é. O Presidente
 * decide no momento ou não decide; o título e a razão têm de estar no ecrã de
 * bloqueio. Cada pedido pendente tem a sua notificação, com id derivado do
 * `approval_id` — assim a mesma não se duplica a cada sincronização.
 */
object NotificadorDeDecisoes {

    private const val TAG = "HoldingNotificador"

    private const val ACCAO_APROVAR = "com.automaton.holding.APROVAR"
    private const val ACCAO_REJEITAR = "com.automaton.holding.REJEITAR"
    private const val EXTRA_ID = "approval_id"
    private const val EXTRA_DECISAO = "decisao"

    /**
     * Publica uma notificação por cada pedido pendente.
     *
     * Idempotente: chamar duas vezes com os mesmos pendentes substitui as
     * notificações em vez de as multiplicar. Pedidos já decididos desaparecem
     * — a notificação de um pedido que já não existe é pior do que nenhuma.
     */
    fun publicar(context: Context, pendentes: List<ApprovalItem>) {
        if (!podeNotificar(context)) {
            Log.d(TAG, "Sem permissão de notificações: nada publicado.")
            return
        }
        Canais.criar(context)
        val gestor = NotificationManagerCompat.from(context)

        pendentes.forEach { item ->
            try {
                gestor.notify(idDe(item.id), construir(context, item))
            } catch (exc: SecurityException) {
                // A permissão pode ser revogada entre a verificação e o envio.
                Log.w(TAG, "Notificação recusada: ${exc.message}")
            }
        }

        // Limpar as que já não estão pendentes: sem isto, um pedido aprovado
        // no APK continuava a apitar no ecrã de bloqueio e a pedir uma decisão
        // que já foi tomada.
        idsConhecidos(context).forEach { id ->
            if (pendentes.none { idDe(it.id) == id }) {
                gestor.cancel(id)
            }
        }
        guardarIds(context, pendentes.map { idDe(it.id) })
    }

    private fun construir(context: Context, item: ApprovalItem): android.app.Notification {
        val aprovar = PendingIntent.getActivity(
            context, idDe(item.id) * 10 + 1, intencaoAbrir(context, item, aprovar = true),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val rejeitar = PendingIntent.getActivity(
            context, idDe(item.id) * 10 + 2, intencaoAbrir(context, item, aprovar = false),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val abrir = PendingIntent.getActivity(
            context, idDe(item.id) * 10 + 3, intencaoAbrir(context, item, aprovar = null),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        val urgente = item.priority == "critical"

        return NotificationCompat.Builder(context, Canais.DECISOES)
            .setSmallIcon(R.drawable.ic_stat_holding)
            .setContentTitle(item.title.take(60))
            .setContentText(item.reason.take(110).ifBlank { "Decisão do Presidente necessária" })
            .setStyle(
                NotificationCompat.BigTextStyle().bigText(
                    buildString {
                        append(item.reason.ifBlank { "Sem razão registada." })
                        if (item.amountUsd > 0) append("\nValor: $${"%.2f".format(item.amountUsd)}")
                    }
                )
            )
            // Auto-cancelar: depois de aberta, a notificação sai do ecrã. A
            // decisão continua a existir na app até ser tomada — a
            // notificação é um aviso, não o registo.
            .setAutoCancel(true)
            .setContentIntent(abrir)
            .setPriority(
                if (urgente) NotificationCompat.PRIORITY_MAX else NotificationCompat.PRIORITY_HIGH
            )
            .setCategory(NotificationCompat.CATEGORY_MESSAGE)
            // Só se pede biometria onde ela existe; a acção é a mesma.
            .addAction(0, "Aprovar", aprovar)
            .addAction(0, "Rejeitar", rejeitar)
            .addAction(0, "Abrir", abrir)
            .build()
    }

    private fun intencaoAbrir(
        context: Context,
        item: ApprovalItem,
        aprovar: Boolean?,
    ): Intent = Intent(context, MainActivity::class.java).apply {
        flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
        putExtra(EXTRA_ID, item.id)
        putExtra(EXTRA_DECISAO, quando(aprovar))
    }

    private fun quando(aprovar: Boolean?): String = when (aprovar) {
        true -> "aprovar"
        false -> "rejeitar"
        null -> "abrir"
    }

    fun idDaNotificacao(approvalId: String): String = approvalId

    /** Id estável e positivo a partir do `approval_id` (que é texto). */
    private fun idDe(approvalId: String): Int =
        (approvalId.hashCode() and 0x7FFFFFFF) % 100_000 + 1000

    private fun podeNotificar(context: Context): Boolean {
        val semPermissao =
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
                ContextCompat.checkSelfPermission(
                    context, Manifest.permission.POST_NOTIFICATIONS
                ) != PackageManager.PERMISSION_GRANTED
        return !semPermissao && Canais.permitidas(context)
    }

    private fun guardarIds(context: Context, ids: List<Int>) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .edit().putString(CHAVE, ids.joinToString(",")).apply()
    }

    private fun idsConhecidos(context: Context): List<Int> =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(CHAVE, "")
            ?.split(",")
            ?.mapNotNull { it.trim().toIntOrNull() }
            ?: emptyList()

    private const val PREFS = "holding_notificacoes"
    private const val CHAVE = "ids"
}
