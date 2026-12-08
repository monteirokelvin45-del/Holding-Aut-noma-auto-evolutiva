package com.automaton.holding.data

/**
 * A aritmética do histórico de endereços, sem Android.
 *
 * Vive separada de [HistoricoDeEnderecos] por uma razão prática: a lógica que
 * decide «o que se esquece e o que se guarda» é a parte que pode estar errada,
 * e tem de poder ser testada na JVM do CI sem `SharedPreferences`. Um teste
 * que precisa de um telemóvel não corre num pull request.
 *
 * A regra que tudo isto serve: **uma leitura má não pode apagar a única coisa
 * que estava a funcionar.**
 */
object HistoricoDeEnderecosRegras {

    /** Normaliza: sem espaços à volta, sem barra final. */
    fun limpar(url: String): String = url.trim().trimEnd('/')

    /**
     * Põe [url] à frente, sem duplicar e com um máximo.
     *
     * Um valor vazio não entra e devolve a lista como estava — um endereço em
     * branco não pode desalojar um bom.
     */
    fun ordenar(historico: List<String>, url: String, maximo: Int): List<String> {
        val limpo = limpar(url)
        if (limpo.isEmpty()) return historico.map(::limpar).filter { it.isNotEmpty() }.take(maximo)
        return (listOf(limpo) + historico.map(::limpar).filter { it.isNotEmpty() && it != limpo })
            .take(maximo)
    }

    /**
     * Candidatos a tentar: o actual, o do build, e depois o histórico.
     *
     * O actual vem primeiro porque é o que a app estava a usar. O do build é a
     * sugestão de quem compilou. Os antigos são a rede: se os dois primeiros
     * estiverem mortos, ainda há para onde voltar.
     */
    fun juntar(
        urlActual: String,
        doBuild: String,
        historico: List<String>,
    ): List<String> =
        (listOf(urlActual, doBuild) + historico)
            .map(::limpar)
            .filter { it.isNotEmpty() }
            .distinct()
}
