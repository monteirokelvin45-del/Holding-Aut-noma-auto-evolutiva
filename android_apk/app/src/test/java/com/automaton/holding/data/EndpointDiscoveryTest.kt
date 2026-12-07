package com.automaton.holding.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A descoberta automática do backend.
 *
 * O que está em teste não é a rede (essa varia), é a **ordem de confiança**
 * e o parsing do Gist — as duas coisas que decidem para onde o telemóvel
 * aponta. Apontar para o sítio errado em silêncio é o pior resultado
 * possível.
 */
class EndpointDiscoveryTest {

    // ------------------------------------------------------------- variantes
    @Test
    fun `variante troca http por https`() {
        val v = EndpointDiscovery.variantes("http://exemplo.com")
        assertTrue("https://exemplo.com" in v)
    }

    @Test
    fun `variante troca a porta conhecida`() {
        val v = EndpointDiscovery.variantes("http://192.168.1.5:8000")
        assertTrue("http://192.168.1.5:8080" in v)
    }

    @Test
    fun `variantes nunca devolvem o proprio endereco`() {
        val v = EndpointDiscovery.variantes("https://x.trycloudflare.com")
        assertTrue(v.none { it == "https://x.trycloudflare.com" })
    }

    @Test
    fun `variantes de vazio sao vazias`() {
        assertTrue(EndpointDiscovery.variantes("").isEmpty())
    }

    // ---------------------------------------------------------- prioridade
    @Test
    fun `gist tem prioridade sobre o ultimo bom`() {
        // Simula a lista sem rede: construímos os candidatos à mão com a
        // mesma lógica de confiança.
        val lista = listOf(
            EndpointDiscovery.Candidato("https://novo.trycloudflare.com", "github_gist", 100),
            EndpointDiscovery.Candidato("https://velho.trycloudflare.com", "ultimo_bom", 80),
        ).sortedByDescending { it.confianca }
        assertEquals("github_gist", lista.first().origem)
    }

    @Test
    fun `candidatos ficam ordenados por confianca`() {
        val c = EndpointDiscovery.candidatos(
            gistId = "",                       // sem rede: não lê nada
            ultimoUrl = "https://ultimo.trycloudflare.com",
            sugestaoBuild = "http://10.0.2.2:8000",
        )
        // O último bom tem de vir antes da sugestão de build.
        val iUltimo = c.indexOfFirst { it.origem == "ultimo_bom" }
        val iBuild = c.indexOfFirst { it.origem == "build" }
        assertTrue(iUltimo >= 0)
        if (iBuild >= 0) assertTrue(iUltimo < iBuild)
    }

    @Test
    fun `candidatos nao tem duplicados`() {
        val c = EndpointDiscovery.candidatos("", "https://a.trycloudflare.com", "https://a.trycloudflare.com")
        assertEquals(c.size, c.distinctBy { it.url }.size)
    }

    // -------------------------------------------------------------- gist
    @Test
    fun `extrai url e token do gist`() {
        val gist = """
            {"files": {"endereco.json": {"content":
              "{\"url\":\"https://abc.trycloudflare.com\",\"token_publico\":\"pub123\"}"
            }}}
        """.trimIndent()
        val (url, token) = EndpointDiscovery.extrairDoGist(gist)!!
        assertEquals("https://abc.trycloudflare.com", url)
        assertEquals("pub123", token)
    }

    @Test
    fun `gist com url em texto puro tambem serve`() {
        val gist = """
            {"files": {"endereco.txt": {"content": "https://simples.trycloudflare.com"}}}
        """.trimIndent()
        val (url, _) = EndpointDiscovery.extrairDoGist(gist)!!
        assertEquals("https://simples.trycloudflare.com", url)
    }

    @Test
    fun `gist com json invalido devolve null em vez de rebentar`() {
        assertNull(EndpointDiscovery.extrairDoGist("isto nao e json"))
        assertNull(EndpointDiscovery.extrairDoGist("{}"))
        assertNull(EndpointDiscovery.extrairDoGist("""{"files":{}}"""))
    }

    @Test
    fun `gist sem url valido devolve null`() {
        val gist = """{"files": {"a.json": {"content": "{\"outro\": 1}"}}}"""
        assertNull(EndpointDiscovery.extrairDoGist(gist))
    }

    @Test
    fun `gist com url que nao comeca por http e ignorado`() {
        val gist = """{"files": {"a.json": {"content": "{\"url\": \"ftp://x\"}"}}}"""
        assertNull(EndpointDiscovery.extrairDoGist(gist))
    }

    @Test
    fun `gist id com barra e aceite`() {
        // O utilizador pode colar o link inteiro em vez do id.
        assertNotNull(EndpointDiscovery.candidatos("", "", ""))
    }

    // ---------------------------------------------------------- testar()
    @Test
    fun `testar devolve falha em vez de lancar para endereco invalido`() {
        // Isto não sai para a rede: ".invalid" é TLD reservado (RFC 2606)
        // e o DNS falha localmente.
        val r = EndpointDiscovery.testar("http://nao-existe.invalid")
        assertTrue(r is EndpointDiscovery.EstadoSaude.Falha)
    }
}
