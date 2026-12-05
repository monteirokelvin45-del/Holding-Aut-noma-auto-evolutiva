package com.automaton.holding.widgeta

import android.content.Context
import com.automaton.holding.data.ApiService
import com.automaton.holding.data.EndpointSettings
import com.automaton.holding.data.KillSwitchResponse
import com.automaton.holding.data.SystemStatusResponse
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout

/**
 * Cliente mínimo do widget.
 *
 * Porquê não reutilizar o [ApiService] tal e qual: ele constrói-se a partir de
 * `BuildConfig.BASE_URL` e do token compilado, o que está certo para a app mas
 * errado para um widget — o widget tem de ler o endereço que o utilizador
 * **configurou no telefone** ([EndpointSettings]), senão ficava a apontar para
 * o `10.0.2.2` do build enquanto a app já falava com outro servidor.
 *
 * O que se reaproveita é o que interessa e não tem estado: as `@Serializable`
 * e os métodos do ApiService, portanto um só contrato. O que muda é o tempo
 * limite: o ApiService espera até 90 s (o `/cycle/run` pode demorar), e um
 * widget não pode — o Android desiste do `onUpdate` muito antes disso e o
 * resultado seria um widget a piscar «sem dados». 20 s é o tecto aqui.
 */
class ClienteDoWidget(private val context: Context) {

    /**
     * Recria o ApiService a cada chamada de propósito: o utilizador pode mudar
     * de servidor no ecrã de ligação e o widget tem de apanhar isso sem
     * reinstalar — o mesmo motivo que levou o ApiService a ter
     * `reconfigurar()`. Uma chamada de widget é rara, o custo é irrelevante.
     */
    private fun servico(): ApiService = ApiService(
        baseUrl = EndpointSettings.lerUrl(context),
        token = EndpointSettings.lerToken(context),
    )

    suspend fun estado(): Result<SystemStatusResponse> = comLimite {
        servico().getSystemStatus()
    }

    suspend fun accionarKillSwitch(motivo: String): Result<KillSwitchResponse> = comLimite {
        servico().engageKillSwitch(motivo)
    }

    suspend fun libertarKillSwitch(): Result<KillSwitchResponse> = comLimite {
        servico().releaseKillSwitch()
    }

    /**
     * Aplica o tecto de 20 s ao Result, sem deixar a excepção escapar.
     *
     * `withTimeout` lança `TimeoutCancellationException` — que é uma
     * `CancellationException`, e engoli-la com `catch (e: Exception)` seria o
     * mesmo erro do worker de vídeo: reportar sucesso depois de desistir. Aqui
     * converte-se em `Result.failure`, que é o que o chamador já sabe tratar.
     */
    private suspend fun <T> comLimite(bloco: suspend () -> Result<T>): Result<T> =
        withContext(Dispatchers.IO) {
            try {
                withTimeout(20_000L) { bloco() }
            } catch (erro: Exception) {
                Result.failure(erro)
            }
        }

    companion object {
        /** Preferências onde o widget guarda o último estado bom. */
        const val PREFS = "automaton_widget"
        const val CHAVE_STATUS = "ultimo_status"
        const val CHAVE_SUCESSO_MS = "ultimo_sucesso_ms"
    }
}
