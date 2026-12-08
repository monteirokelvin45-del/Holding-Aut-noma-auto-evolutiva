package com.automaton.holding.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * O histórico de endereços é a rede de segurança da descoberta.
 *
 * A regra que estes testes protegem: **uma leitura má não pode apagar a única
 * coisa que estava a funcionar**. Era exactamente isso que acontecia com uma
 * única posição para o «último bom»: bastava o servidor publicar um endereço
 * morto (ou a app lê-lo a meio de uma reescrita) para ficar sem nada.
 *
 * A lógica pura está em [HistoricoDeEnderecos.ordenar], para poder ser testada
 * na JVM sem Android. `ler`/`lembrar` são só SharedPreferences à volta dela.
 */
class HistoricoDeEnderecosTest {

    @Test
    fun `um endereco novo entra a frente`() {
        val r = HistoricoDeEnderecosRegras.ordenar(listOf("https://a"), "https://b", maximo = 3)
        assertEquals(listOf("https://b", "https://a"), r)
    }

    @Test
    fun `um endereco que volta sobe e nao duplica`() {
        val r = HistoricoDeEnderecosRegras.ordenar(
            listOf("https://b", "https://a"),
            "https://a",
            maximo = 3,
        )
        assertEquals(listOf("https://a", "https://b"), r)
    }

    @Test
    fun `nunca passa do maximo`() {
        var lista = listOf<String>()
        for (i in 1..10) {
            lista = HistoricoDeEnderecosRegras.ordenar(lista, "https://s$i", maximo = 3)
        }
        assertEquals(3, lista.size)
        assertEquals("https://s10", lista.first())
    }

    @Test
    fun `endereco vazio ou em branco nao entra`() {
        val antes = listOf("https://a")
        assertEquals(antes, HistoricoDeEnderecosRegras.ordenar(antes, "   ", maximo = 3))
        assertEquals(antes, HistoricoDeEnderecosRegras.ordenar(antes, "", maximo = 3))
    }

    @Test
    fun `a barra final nao cria duplicados`() {
        val r = HistoricoDeEnderecosRegras.ordenar(listOf("https://a"), "https://a/", maximo = 3)
        assertEquals(listOf("https://a"), r)
    }

    @Test
    fun `perder o endereco actual nao perde os antigos`() {
        // O cenário real: a app estava em C, C morreu, e a publicação diz D
        // (que também não responde). Os candidatos ainda têm de incluir C.
        val historico = HistoricoDeEnderecosRegras.ordenar(
            HistoricoDeEnderecosRegras.ordenar(listOf("https://a"), "https://b", maximo = 3),
            "https://c",
            maximo = 3,
        )
        val candidatos = HistoricoDeEnderecosRegras.juntar(
            urlActual = "https://d",
            doBuild = "https://a",
            historico = historico,
        )
        assertTrue("o último bom tem de continuar a ser tentado", candidatos.contains("https://c"))
        assertEquals("https://d", candidatos.first())
        assertEquals(candidatos.size, candidatos.distinct().size)
    }
}
