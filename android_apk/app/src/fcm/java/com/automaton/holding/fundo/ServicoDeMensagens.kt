package com.automaton.holding.fundo

import android.util.Log
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage

/**
 * Recebe o push do backend e transforma-o na notificação de decisão.
 *
 * ## Porque esta classe está num ficheiro fora do build normal
 *
 * Ela herda de `FirebaseMessagingService`, que só existe quando o plugin do
 * Google Services está aplicado. Num repositório sem `google-services.json`
 * (o estado actual) esta classe **não compila** — e por isso o
 * `build.gradle.kts` só a inclui quando `FCM_ACTIVO=true`. O código fica aqui,
 * pronto, em vez de ser inventado na hora em que alguém configurar o Firebase.
 *
 * ## O payload esperado do backend
 *
 * ```json
 * {
 *   "notification": {"title": "Decisão pendente", "body": "..."},
 *   "data": {"approval_id": "apr_...", "kind": "publication", "priority": "normal"}
 * }
 * ```
 *
 * Os dados levam o `approval_id` porque sem ele a notificação não consegue
 * abrir o cartão certo — e uma notificação que abre a app «no sítio nenhum» é
 * quase tão inútil como não ter notificação.
 */
class ServicoDeMensagens : FirebaseMessagingService() {

    override fun onMessageReceived(mensagem: RemoteMessage) {
        val dados = mensagem.data
        val id = dados["approval_id"]
        if (id.isNullOrBlank()) {
            // Push sem id não é accionável. Registar e sair em vez de mostrar
            // um aviso que o Presidente não pode resolver.
            Log.w(TAG, "Push sem approval_id ignorado.")
            return
        }
        // O Notificador espera um ApprovalItem; os campos vêm todos no data.
        val item = com.automaton.holding.data.ApprovalItem(
            id = id,
            title = dados["title"] ?: mensagem.notification?.title ?: "Decisão pendente",
            reason = dados["reason"] ?: mensagem.notification?.body ?: "",
            kind = dados["kind"] ?: "custom",
            priority = dados["priority"] ?: "normal",
            status = "pending",
        )
        NotificadorDeDecisoes.publicar(this, listOf(item))
    }

    override fun onNewToken(token: String) {
        // O token roda (reinstalação, limpeza de dados, rotação do próprio
        // Firebase). Falhar este registo deixa o telefone sem push até à
        // próxima abertura da app — por isso é feito aqui, não só no arranque.
        Fcm.registarToken(this)
        Log.i(TAG, "Token FCM renovado (${token.take(8)}…).")
    }

    private companion object {
        const val TAG = "HoldingMensagens"
    }
}
