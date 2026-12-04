package com.automaton.holding.widgeta

import android.content.Context
import android.util.Log
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit

/**
 * Quem vai buscar os dados e manda o widget redesenhar.
 *
 * O `updatePeriodMillis` do AppWidgetProvider tem um mínimo de 30 minutos e,
 * mesmo assim, é tratado pelo sistema como «quando lhe apetecer». Um widget de
 * dinheiro que só olha para o servidor de meia em meia hora serve para pouco.
 * O WorkManager corre com rede garantida (`NetworkType.CONNECTED`) e é o
 * mecanismo recomendado.
 *
 * O trabalho faz duas coisas, por esta ordem:
 *  1. tenta o `/system/status` — se correr bem, grava em cache;
 *  2. pede o redesenho.
 * Se falhar, **não apaga o que estava**: mostra o último estado conhecido com
 * o rodapé a dizer há quanto tempo. Um erro de rede não é motivo para apagar
 * o saldo do ecrã.
 */
class TrabalhoDoWidget(
    context: Context,
    parametros: WorkerParameters,
) : CoroutineWorker(context, parametros) {

    override suspend fun doWork(): Result {
        val agora = System.currentTimeMillis()
        val resultado = ClienteDoWidget(applicationContext).estado()

        resultado.fold(
            onSuccess = { estado -> EstadoGuardado.gravar(applicationContext, estado, agora) },
            onFailure = { erro -> Log.w(TAG, "widget sem ligação: ${erro.message}") },
        )

        TrabalhoDoWidget.pedirRedesenho(applicationContext)
        // Sempre `success`: um trabalho periódico que devolve `retry` com rede
        // em baixo fica numa fila de tentativas que nunca acaba e gasta bateria.
        // O dado velho já está a ser mostrado com a idade dele.
        return Result.success()
    }

    companion object {
        private const val TAG = "WidgetHolding"
        private const val PERIODICO = "widget-holding-periodico"

        /** Agenda o ciclo de 15 minutos (o mínimo do WorkManager). */
        fun agendar(context: Context) {
            val pedido = PeriodicWorkRequestBuilder<TrabalhoDoWidget>(
                15, TimeUnit.MINUTES,
            ).build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork(
                PERIODICO,
                // KEEP e não UPDATE: sem isto, cada arranque da app reagendava
                // o ciclo e o widget nunca chegava a correr em paz.
                ExistingPeriodicWorkPolicy.KEEP,
                pedido,
            )
        }

        /** Uma actualização imediata (arranque, reboot, botão de refresh). */
        fun correrAgora(context: Context) {
            WorkManager.getInstance(context).enqueue(
                OneTimeWorkRequestBuilder<TrabalhoDoWidget>().build()
            )
        }

        /** Desenha o widget a partir do que está em cache. */
        suspend fun pedirRedesenho(context: Context) {
            try {
                WidgetDaHolding.atualizarTudo(context.applicationContext)
            } catch (erro: Exception) {
                Log.w(TAG, "redesenho falhou: ${erro.message}")
            }
        }

        /** O nome do trabalho periódico, para o teste o poder identificar. */
        fun nomeDoPeriodico(): String = PERIODICO
    }
}
