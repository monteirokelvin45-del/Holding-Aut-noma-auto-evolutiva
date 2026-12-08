package com.automaton.holding.fundo

import android.content.Context
import android.util.Log
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.automaton.holding.data.ApiService
import com.automaton.holding.data.EndpointSettings
import java.util.concurrent.TimeUnit

/**
 * A rede de segurança: se o push falhar, isto encontra as decisões.
 *
 * ## Porque 15 minutos e não menos
 *
 * 15 minutos é o mínimo que o WorkManager aceita para trabalho periódico. Não
 * é uma escolha de estilo: pedir menos é ignorado pelo sistema. E mesmo aos
 * 15 minutos o sistema **não garante** a hora — agrupa os trabalhos em janelas
 * (maintenance windows) para poupar bateria. Um `PeriodicWorkRequest` é uma
 * promessa de «eventualmente», não de «às 14:15 em ponto».
 *
 * ## Doze, sem força
 *
 * O trabalho declara `NetworkType.CONNECTED`: só corre com rede. Não se pede
 * `setExpedited`, não se usa um `AlarmManager` com `setExactAndAllowWhileIdle`,
 * e não há nenhum `while (true)`. Durante o Doze o sistema adia este trabalho,
 * e é isso que se quer — o push (FCM) é a via rápida e passa pelo Doze; o
 * WorkManager é a rede que apanha o que o push deixar cair.
 *
 * Forçar o despertar de 15 em 15 minutos seria a forma mais rápida de o
 * Android nos classificar como app abusiva e cortar tudo — incluindo o push.
 */
class TrabalhoDeSincronizacao(
    context: Context,
    parametros: WorkerParameters,
) : CoroutineWorker(context, parametros) {

    override suspend fun doWork(): Result {
        val api = ApiService(EndpointSettings.lerUrl(applicationContext), EndpointSettings.lerToken(applicationContext))
        return api.getApprovals().fold(
            onSuccess = { resposta ->
                val pendentes = resposta.items.filter { it.status == "pending" }
                NotificadorDeDecisoes.publicar(applicationContext, pendentes)
                Result.success()
            },
            onFailure = { erro ->
                // Sem rede não é erro do trabalho: é o estado normal de um
                // telefone no metro. `retry` faria o WorkManager acumular
                // tentativas; a próxima janela de 15 minutos já resolve.
                Log.d(TAG, "sincronização sem servidor: ${erro.message}")
                Result.success()
            },
        )
    }

    companion object {
        private const val TAG = "HoldingSync"
        private const val PERIODICO = "holding-sincronizacao"

        fun agendar(context: Context) {
            val pedido = PeriodicWorkRequestBuilder<TrabalhoDeSincronizacao>(
                15, TimeUnit.MINUTES,
            ).setConstraints(
                Constraints.Builder()
                    .setRequiredNetworkType(NetworkType.CONNECTED)
                    .build()
            ).build()

            WorkManager.getInstance(context).enqueueUniquePeriodicWork(
                PERIODICO,
                // `KEEP`: se já existe, não se mexe. `UPDATE` reagendaria a
                // janela a cada arranque da app e o trabalho nunca chegaria a
                // correr — cada arranque adiava-o 15 minutos.
                ExistingPeriodicWorkPolicy.KEEP,
                pedido,
            )
        }

        fun cancelar(context: Context) {
            WorkManager.getInstance(context).cancelUniqueWork(PERIODICO)
        }
    }
}
