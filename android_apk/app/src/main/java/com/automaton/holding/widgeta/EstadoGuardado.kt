package com.automaton.holding.widgeta

import android.content.Context
import com.automaton.holding.data.KillSwitchState
import com.automaton.holding.data.SystemStatusResponse
import kotlinx.serialization.json.Json

/**
 * O último `/system/status` que correu bem, guardado em disco.
 *
 * Porquê: o widget redesenha-se a cada 30 minutos (mínimo do Android) e depois
 * de cada `onUpdate`, mas quase sempre **sem rede** — o telefone está no bolso,
 * o servidor está num túnel que pode estar em baixo. Sem cache, o widget
 * acordava, falhava e ficava a «—» até ao próximo ciclo, ou seja, mostrava
 * nada a maior parte do tempo.
 *
 * Com cache mostra os últimos dados conhecidos **e diz que são velhos**: o
 * rodapé passa a «ligado há 42 min». Um número com idade é informação; o mesmo
 * número sem idade é uma armadilha. O guardado nunca substitui o fresco — quem
 * lê funciona sempre com o que veio agora, e só cai no cache quando a chamada
 * falha.
 */
object EstadoGuardado {

    private val json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
        explicitNulls = false
        isLenient = true
    }

    /** Devolve `null` se nunca houve sucesso ou se o guardado já não desserializa. */
    fun ler(context: Context): SystemStatusResponse? {
        val prefs = context.applicationContext
            .getSharedPreferences(ClienteDoWidget.PREFS, Context.MODE_PRIVATE)
        val texto = prefs.getString(ClienteDoWidget.CHAVE_STATUS, null) ?: return null
        return try {
            json.decodeFromString(SystemStatusResponse.serializer(), texto)
        } catch (erro: Exception) {
            // Um APK novo com um contrato novo pode não ler o que o antigo
            // escreveu. Apagar é melhor que mostrar lixo para sempre.
            prefs.edit().remove(ClienteDoWidget.CHAVE_STATUS).apply()
            null
        }
    }

    /** Instante do último sucesso, ou `null` se nunca houve. */
    fun ultimoSucessoMs(context: Context): Long? {
        val prefs = context.applicationContext
            .getSharedPreferences(ClienteDoWidget.PREFS, Context.MODE_PRIVATE)
        val valor = prefs.getLong(ClienteDoWidget.CHAVE_SUCESSO_MS, 0L)
        return if (valor > 0L) valor else null
    }

    /**
     * Aplica localmente o novo estado do kill switch, depois de o servidor o
     * ter aceitado.
     *
     * Porquê não esperar pela próxima leitura: o utilizador acabou de carregar
     * em «Congelar» e o widget tem de mostrar o selo vermelho **já**. Mas só se
     * actualiza o campo do kill switch — o resto do retrato continua a ser o
     * que veio do último `/system/status`, e o instante do último sucesso
     * mantém-se, senão a idade mostrada seria mentira.
     */
    fun aplicarKillSwitch(context: Context, estado: KillSwitchState) {
        val guardado = ler(context) ?: return
        gravar(context, guardado.copy(killSwitch = estado), ultimoSucessoMs(context) ?: 0L)
    }

    /**
     * @param agoraMs instante do sucesso; `<= 0` significa «não mexe no
     *   instante» — usado quando só se actualiza o kill switch e a idade dos
     *   dados tem de continuar a ser a verdadeira.
     */
    fun gravar(context: Context, estado: SystemStatusResponse, agoraMs: Long) {
        val editor = context.applicationContext
            .getSharedPreferences(ClienteDoWidget.PREFS, Context.MODE_PRIVATE)
            .edit()
            .putString(ClienteDoWidget.CHAVE_STATUS, json.encodeToString(SystemStatusResponse.serializer(), estado))
        if (agoraMs > 0L) editor.putLong(ClienteDoWidget.CHAVE_SUCESSO_MS, agoraMs)
        editor.apply()
    }
}
