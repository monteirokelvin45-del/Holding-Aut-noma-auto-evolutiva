package com.automaton.holding.fundo

import android.content.Context
import android.util.Log
import com.automaton.holding.data.ApiService
import com.automaton.holding.data.EndpointSettings
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/**
 * Push instantâneo — quando configurado, e sem mentir quando não está.
 *
 * ## A verdade sobre este ficheiro
 *
 * O FCM exige um `google-services.json` gerado no Firebase Console para *este*
 * package (`com.automaton.holding`), e uma conta Google que ninguém neste
 * projecto autorizou. Não há forma honesta de o inventar: um
 * `google-services.json` falso faz o build falhar, e um serviço FCM sem
 * configuração não recebe nada.
 *
 * Este objecto existe para que a app **não finja** que tem push:
 *
 *  - se o Firebase *não* estiver ligado, `disponivel` é `false` e o painel diz
 *    «push por configurar — a sincronização de 15 min cobre»; nada falha;
 *  - se estiver, o token é registado no backend e o caminho fica completo.
 *
 * A pergunta «o push chegou?» tem de ter resposta visível. Um push que não
 * existe e não se anuncia é indistinguível de um push avariado.
 *
 * ## Como ligar (3 passos, sem tocar em código)
 *
 * 1. Firebase Console → novo projecto → app Android `com.automaton.holding`.
 * 2. Descarregar `google-services.json` para `android_apk/app/`.
 * 3. Acrescentar o plugin ao `build.gradle.kts` (o comentário lá dentro tem a
 *    linha exacta) e pôr `FCM_ACTIVO=true`.
 *
 * Com isso, `ServicoDeMensagens` recebe e publica. Sem isso, o WorkManager é
 * a via — 15 minutos, silencioso, já a funcionar.
 */
object Fcm {

    private const val TAG = "HoldingFcm"

    /**
     * O push está operacional?
     *
     * Verifica a classe em runtime em vez de uma flag de compilação: uma flag
     * pode dizer `true` num build onde a dependência não veio, e aí a app
     * esperaria por um push que nunca chega.
     */
    val disponivel: Boolean by lazy {
        try {
            Class.forName("com.google.firebase.messaging.FirebaseMessaging")
            true
        } catch (_: ClassNotFoundException) {
            false
        }
    }

    /**
     * Regista o token do dispositivo no backend.
     *
     * Chamado depois de o consentimento do serviço ser dado — nunca antes.
     * Um identificador de dispositivo enviado a um servidor sem o dono saber
     * é exactamente o tipo de coisa que não se faz por conveniência.
     */
    fun registarToken(context: Context) {
        if (!disponivel) {
            Log.i(
                TAG,
                "Push por configurar (sem Firebase). " +
                    "A sincronização de 15 minutos continua a trazer as decisões."
            )
            return
        }
        // Reflexão de propósito: a classe do Firebase pode não estar no
        // classpath, e referenciá-la directamente não compilaria.
        try {
            val classe = Class.forName("com.google.firebase.messaging.FirebaseMessaging")
            val instancia = classe.getMethod("getInstance").invoke(null)
            val obter = instancia.javaClass.getMethod(
                "getToken", Class.forName("com.google.android.gms.tasks.OnCompleteListener")
            )
            @Suppress("UNCHECKED_CAST")
            obter.invoke(instancia, { tarefa: Any ->
                val token = tarefa.javaClass.getMethod("getResult").invoke(tarefa) as? String
                if (token != null) enviar(context, token)
            })
        } catch (exc: Exception) {
            Log.w(TAG, "Não foi possível obter o token FCM: ${exc.message}")
        }
    }

    private fun enviar(context: Context, token: String) {
        val alcance = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        alcance.launch {
            ApiService(EndpointSettings.lerUrl(context), EndpointSettings.lerToken(context)).registarDispositivo(token)
                .onFailure { Log.w(TAG, "Token não registado no servidor: ${it.message}") }
        }
    }

    /** Uma linha para o painel: diz o que está, não o que se desejava. */
    fun estado(): String = if (disponivel)
        "Push instantâneo activo."
    else
        "Push por configurar. As decisões chegam pela sincronização de 15 min."
}
