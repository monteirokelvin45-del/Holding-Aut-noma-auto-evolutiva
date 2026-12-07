package com.automaton.holding.ui

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * `Dinheiro`: desconhecido não é zero.
 *
 * ## Porque este teste existe
 *
 * O ecrã do tesouro fazia:
 *
 * ```kotlin
 * "$${"%,.2f".format(snapshot?.totalAssetsUsd ?: 0.0)}"
 * ```
 *
 * Se o servidor não responde, `snapshot` é `null` e o `?: 0.0` transformava
 * «não sei» em «$0.00». A app dizia ao dono que a holding tinha zero dólares
 * — e ele agiria sobre isso: pediria um saque que não existe, ou pensaria que
 * o dinheiro desapareceu. O mesmo padrão estava em oito sítios: tesouro,
 * cofres, bolso do presidente, receita mensal, reserva de impostos, e a média
 * do juiz (onde um `null` pintava a barra de vermelho, a nota mais baixa).
 *
 * A regra do projecto já era explícita em Python — valor não medido aparece
 * como «—», nunca 0.00. Estes testes fixam a versão Kotlin da mesma regra.
 */
class DinheiroTest {

    // ---------------------------------------------------------------- o núcleo

    @Test
    fun `valor ausente vira travessao, nunca zero`() {
        assertEquals("—", Dinheiro.usd(null))
        assertEquals("—", Dinheiro.usdComSimbolo(null))
        assertEquals("—", Dinheiro.mzn(null))
        assertEquals("—", Dinheiro.contagem(null))
        assertEquals("—", Dinheiro.percentagem(null))
    }

    @Test
    fun `zero medido continua a ser zero`() {
        // Um saldo de zero é um facto legítimo: não entrou dinheiro. Tem de
        // continuar a aparecer com o dígito zero — o que não pode aparecer é
        // zero quando não houve medição. As duas situações têm de ser
        // distintas, e é isso que este teste guarda.
        //
        // Não se fixa o separador decimal: `String.format` usa o locale da
        // JVM e o teste falharia numa máquina com locale diferente. Fixa-se o
        // que é universal: o dígito está lá, e não é o travessão.
        assertTrue(Dinheiro.usd(0.0).startsWith("0"))
        assertNotEquals(Dinheiro.DESCONHECIDO, Dinheiro.usd(0.0))
        assertNotEquals(Dinheiro.DESCONHECIDO, Dinheiro.usdComSimbolo(0.0))
        assertTrue(Dinheiro.usdComSimbolo(0.0).startsWith("$"))
        assertEquals("0", Dinheiro.contagem(0))
    }

    @Test
    fun `valores reais sao formatados com separador de milhares`() {
        assertTrue(Dinheiro.usdComSimbolo(1234.5).startsWith("$"))
        // 1.234,50 em pt-PT ou 1,234.50 em en-US — o agrupamento de milhares
        // aparece nos dois. Não fixar o glifo evita um teste que só passa
        // numa máquina.
        assertTrue(Dinheiro.usdComSimbolo(1234.5).length > len("$1234"))
        assertEquals("500", Dinheiro.contagem(500))
    }

    @Test
    fun `valores nao finitos nao sao numeros`() {
        // NaN e infinito chegam de uma divisão por zero a montante. Imprimir
        // «$NaN» num ecrã de tesouro é pior que admitir que não se sabe.
        assertEquals("—", Dinheiro.usd(Double.NaN))
        assertEquals("—", Dinheiro.usd(Double.POSITIVE_INFINITY))
        assertEquals("—", Dinheiro.usdComSimbolo(Double.NEGATIVE_INFINITY))
    }

    // -------------------------------------------------------------- conversão

    @Test
    fun `conversao exige valor e taxa`() {
        assertTrue(Dinheiro.conversaoMzn(100.0, 63.5).contains("MZN"))
        assertEquals("—", Dinheiro.conversaoMzn(null, 63.5))
        assertEquals("—", Dinheiro.conversaoMzn(100.0, null))
        assertEquals("—", Dinheiro.conversaoMzn(null, null))
    }

    @Test
    fun `conversao com taxa inventada e recusada`() {
        // Uma taxa a zero daria «≈ MZN 0,00» para um saldo de 1.000 USD — uma
        // ficção com duas casas decimais. Zero é um número válido para uma
        // taxa? Não: uma taxa de câmbio zero não existe, e a app não deve
        // aceitá-la como se fosse uma medição.
        assertEquals("—", Dinheiro.conversaoMzn(1000.0, 0.0))
        // Coberto a mais na revisão de 2026-12-07: a verificação independente
        // (Kotlin compilado fora do Gradle) testou estes dois e passaram, mas o
        // teste do repositório só fixava o zero. Uma taxa NEGATIVA daria um
        // resultado com sinal trocado — «devo» em vez de «tenho» — e NaN
        // propagar-se-ia para a string sem aviso.
        assertEquals("—", Dinheiro.conversaoMzn(1000.0, -5.0))
        assertEquals("—", Dinheiro.conversaoMzn(1000.0, Double.NaN))
        assertEquals("—", Dinheiro.conversaoMzn(1000.0, Double.POSITIVE_INFINITY))
    }

    @Test
    fun `a constante de desconhecido e o travessao`() {
        assertEquals("—", Dinheiro.DESCONHECIDO)
        assertEquals(Dinheiro.DESCONHECIDO, Dinheiro.usd(null))
    }

    // ------------------------------------------------------------- utilitários

    private fun len(texto: String): Int = texto.length

    private fun assertTrue(condicao: Boolean) {
        org.junit.Assert.assertTrue(condicao)
    }

    private fun assertNotEquals(esperado: Any?, obtido: Any?) {
        org.junit.Assert.assertNotEquals(esperado, obtido)
    }
}
