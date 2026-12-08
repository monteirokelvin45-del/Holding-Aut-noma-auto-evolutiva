package com.automaton.holding.ui.components

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * O kicker tem de ser igual em todo o lado.
 *
 * Estes testes existem por causa de um defeito concreto: a mesma etiqueta
 * aparecia a 9, 10 e 11 sp em ecrãs diferentes, e às vezes sem maiúsculas.
 * Nada disto parte a compilação nem falha um teste de lógica — vê-se, e só
 * quem olha com atenção. Uma regra que se repete passa a ser uma regra que se
 * testa.
 */
class KickerRegraTest {

    @Test
    fun `o tamanho e 10 sp`() {
        assertEquals(10, KickerRegra.TAMANHO_SP)
    }

    @Test
    fun `passa a maiusculas`() {
        assertEquals("PIPELINE", KickerRegra.texto("pipeline"))
        assertEquals("LIGAÇÃO AO SERVIDOR", KickerRegra.texto("Ligação ao servidor"))
    }

    @Test
    fun `nao deixa espacos nas pontas`() {
        assertEquals("SALDO", KickerRegra.texto("  saldo  "))
    }

    @Test
    fun `texto vazio continua vazio`() {
        assertEquals("", KickerRegra.texto("   "))
    }

    @Test
    fun `acentos e cedilhas sobrevivem`() {
        // Se isto falhar, «Aplicação» deixa de ser «APLICAÇÃO» — e a etiqueta
        // muda de aspecto conforme a palavra, que é exactamente o descuido
        // que esta regra existe para impedir.
        assertEquals("APLICAÇÃO", KickerRegra.texto("Aplicação"))
        assertEquals("ESQUADRÕES", KickerRegra.texto("esquadrões"))
    }

    @Test
    fun `o espaco entre letras e positivo`() {
        assertTrue(KickerRegra.ESPACO_ENTRE_LETRAS_SP > 0f)
    }
}
