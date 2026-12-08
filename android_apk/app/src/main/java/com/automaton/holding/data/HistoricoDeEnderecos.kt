package com.automaton.holding.data

import android.content.Context
import android.util.Log
import com.automaton.holding.BuildConfig

/**
 * Memória dos últimos endereços que funcionaram.
 *
 * ## Porquê
 *
 * O endereço do backend muda. Enquanto o servidor vive num túnel (plano free),
 * cada reinício do processo é um endereço novo; e mesmo com um host fixo, o
 * caminho pode mudar (Render → outro host, domínio próprio, etc.).
 *
 * Havia **uma** posição para o endereço anterior. Se o servidor publicasse um
 * endereço que não respondesse — ou se a publicação estivesse a meio de ser
 * reescrita quando a app leu —, a app ficava com o último bom substituído por
 * um morto e não tinha para onde voltar. Com três posições, uma leitura má não
 * apaga a única coisa que estava a funcionar.
 *
 * ## Regras
 *
 *  - só entra aqui um endereço que **respondeu** (quem chama garante-o);
 *  - o mais recente é o primeiro;
 *  - não há duplicados: um endereço que volta a funcionar sobe para o topo em
 *    vez de aparecer duas vezes;
 *  - o histórico **nunca** é mostrado ao utilizador como coisa a decorar — é
 *    uma rede de segurança, não uma configuração. O ecrã de ligação manual
 *    está escondido em Configurações → Avançado (ver Fase 3 do blueprint).
 */
object HistoricoDeEnderecos {

    private const val TAG = "HistoricoEnderecos"
    private const val PREFS = "automaton_historico"
    private const val CHAVE = "enderecos"

    /** Quantos endereços antigos se guardam. Três chega e não cresce sem fim. */
    const val MAXIMO = 3

    private fun prefs(context: Context) =
        context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** Lê a lista, do mais recente para o mais antigo. */
    fun ler(context: Context): List<String> {
        val cru = prefs(context).getString(CHAVE, "") ?: ""
        return cru.split("\n")
            .map(HistoricoDeEnderecosRegras::limpar)
            .filter { it.isNotEmpty() }
            .distinct()
            .take(MAXIMO)
    }

    /**
     * Memoriza um endereço que respondeu. Devolve a lista resultante.
     *
     * Chamado depois de a app **provar** que o endereço serve (não só que
     * responde a `/health`): um endereço que só serve para ler não é útil para
     * esta app e não deve desalojar um que serve para trabalhar.
     */
    fun lembrar(context: Context, url: String): List<String> {
        val nova = HistoricoDeEnderecosRegras.ordenar(ler(context), url, MAXIMO)
        prefs(context).edit().putString(CHAVE, nova.joinToString("\n")).apply()
        Log.i(TAG, "endereço memorizado; histórico com ${nova.size}")
        return nova
    }

    /**
     * Todos os candidatos a tentar, sem repetições e pela ordem certa:
     * o do build primeiro (é a sugestão), depois o histórico.
     *
     * Note-se que o **endereço guardado actualmente** não entra aqui: quem
     * chama já o tem e passa-o explicitamente, para não se tentar o mesmo
     * duas vezes.
     */
    fun candidatos(context: Context, urlActual: String): List<String> =
        HistoricoDeEnderecosRegras.juntar(
            urlActual = urlActual,
            doBuild = BuildConfig.BASE_URL,
            historico = ler(context),
        )

    /** Esquece tudo. Só existe para o botão «Repor» de Configurações → Avançado. */
    fun esquecer(context: Context) {
        prefs(context).edit().remove(CHAVE).apply()
        Log.i(TAG, "histórico de endereços apagado")
    }
}
