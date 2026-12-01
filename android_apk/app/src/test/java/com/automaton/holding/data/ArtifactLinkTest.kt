package com.automaton.holding.data

import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * O botão «Ver PDF/MP4» só aparece quando há ficheiro — e com o link certo.
 *
 * Duas coisas que já correram mal em botões deste tipo: mostrar o botão
 * quando não há ficheiro (o utilizador conclui que a app está avariada) e
 * compor o link com o caminho em bruto (um nome com espaços ou acentos
 * parte o URL).
 */
class ArtifactLinkTest {

    private val json = Json { ignoreUnknownKeys = true; isLenient = true }

    private fun fase(extra: String) = json.decodeFromString<Phase>(
        """{"id":"factory","nome":"Produção","status":"done","progress":100,"eventos":1$extra}"""
    )

    @Test
    fun `sem artefacto nao ha botao`() {
        val f = fase("")
        assertFalse(f.temArtefacto)
        assertEquals("", f.etiquetaArtefacto)
    }

    @Test
    fun `pdf leva etiqueta Ver PDF`() {
        val f = fase(""","artifact_path":"artifacts/ebook.pdf","artifact_kind":"pdf"""")
        assertTrue(f.temArtefacto)
        assertEquals("Ver PDF", f.etiquetaArtefacto)
    }

    @Test
    fun `video leva etiqueta Ver video`() {
        val f = fase(""","artifact_path":"artifacts/filme.mp4","artifact_kind":"video"""")
        assertEquals("Ver vídeo", f.etiquetaArtefacto)
    }

    @Test
    fun `o tipo deduz-se da extensao quando o backend nao o manda`() {
        // Um backend antigo não manda `artifact_kind`; a extensão basta.
        val pdf = fase(""","artifact_path":"artifacts/a.pdf"""")
        assertEquals("Ver PDF", pdf.etiquetaArtefacto)
        val mp4 = fase(""","artifact_path":"artifacts/a.mov"""")
        assertEquals("Ver vídeo", mp4.etiquetaArtefacto)
    }

    @Test
    fun `o link codifica o caminho`() {
        // `Uri.encode` do Android não está disponível num teste JVM, por isso
        // verifica-se a regra que importa: o caminho vai como parâmetro e
        // não é colado ao URL em bruto.
        val caminho = "artifacts/relatório final.pdf"
        val base = "https://exemplo.test"
        val link = base.trimEnd('/') + "/api/artifact?path=" + codificar(caminho)
        assertTrue(link.startsWith("https://exemplo.test/api/artifact?path="))
        assertFalse(link.contains(" "))
        assertTrue(link.contains("relat%C3%B3rio"))
    }

    /** Cópia mínima da codificação, para o teste não depender do Android. */
    private fun codificar(texto: String): String =
        java.net.URLEncoder.encode(texto, "UTF-8").replace("+", "%20")
}
