package com.automaton.holding.ui

/**
 * Formatação de valores monetários — com uma regra: **desconhecido não é zero**.
 *
 * ## O problema que isto resolve
 *
 * O ecrã do tesouro fazia:
 *
 * ```kotlin
 * "$${"%,.2f".format(snapshot?.totalAssetsUsd ?: 0.0)}"
 * ```
 *
 * Se o servidor não responde, `snapshot` é `null`, e o `?: 0.0` transforma
 * «não sei» em «**$0.00**». Quem abre a app lê que a holding tem zero dólares.
 * Isso não é um detalhe de apresentação: é uma afirmação financeira falsa
 * sobre o património do dono, e a app fazia-a em oito sítios.
 *
 * A regra do projecto já era explícita — valor não medido aparece como «—»,
 * nunca como 0.00 — mas só estava escrita em Python. Estas funções são a
 * versão Kotlin da mesma regra, num sítio só, para não haver duas opiniões.
 *
 * ## Porque não `0.0` como valor por omissão
 *
 * Um saldo de zero é um facto legítimo: significa que não entrou dinheiro, e
 * o ecrã deve poder dizê-lo. `null` significa outra coisa: o servidor não
 * respondeu. As duas situações têm de ser distinguíveis, ou o utilizador não
 * consegue saber se está falido ou se está desligado.
 */
object Dinheiro {

    /** O que se mostra quando o valor não foi medido. */
    const val DESCONHECIDO: String = "—"

    /**
     * Dólares com duas casas, sem símbolo. `null` → «—».
     *
     * @param valor o montante, ou `null` se não foi medido.
     */
    fun usd(valor: Double?): String =
        if (valor == null || !valor.isFinite()) DESCONHECIDO else "%,.2f".format(valor)

    /** Dólares com prefixo `$`. `null` → «—» (sem símbolo, porque não há valor). */
    fun usdComSimbolo(valor: Double?): String =
        if (valor == null || !valor.isFinite()) DESCONHECIDO else "$${"%,.2f".format(valor)}"

    /** Meticais com prefixo `MZN`. */
    fun mzn(valor: Double?): String =
        if (valor == null || !valor.isFinite()) DESCONHECIDO else "MZN ${"%,.2f".format(valor)}"

    /**
     * Conversão aproximada para meticais, a partir de um valor em dólares.
     *
     * Devolve «—» se o valor **ou a taxa** forem desconhecidos. Uma conversão
     * com uma taxa inventada é uma ficção com duas casas decimais — pior que
     * a ausência, porque parece calculada.
     */
    fun conversaoMzn(usd: Double?, taxa: Double?): String {
        if (usd == null || taxa == null || !usd.isFinite() || !taxa.isFinite()) return DESCONHECIDO
        // Uma taxa de câmbio a zero não é uma medição: é uma divisão que deu
        // zero, ou um campo que não veio. Converter com ela daria
        // «≈ MZN 0,00» para um saldo de mil dólares — uma ficção com duas
        // casas decimais, que é pior do que a ausência porque parece calculada.
        if (taxa <= 0.0) return DESCONHECIDO
        return "≈ MZN ${"%,.2f".format(usd * taxa)}"
    }

    /**
     * Inteiros (contagens) com a mesma regra.
     *
     * Uma contagem desconhecida também não é zero: «0 aprovações» e «não sei
     * quantas aprovações» levam a decisões diferentes.
     */
    fun contagem(valor: Int?): String = valor?.toString() ?: DESCONHECIDO

    /** Percentagem inteira. `null` → «—». */
    fun percentagem(valor: Double?): String =
        if (valor == null || !valor.isFinite()) DESCONHECIDO else "%.0f%%".format(valor)
}
