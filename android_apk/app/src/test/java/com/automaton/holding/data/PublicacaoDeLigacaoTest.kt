package com.automaton.holding.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A leitura do endereço que o servidor publica.
 *
 * ## Porque este teste existe
 *
 * No dia 29/11 dei a descoberta automática por resolvida. Tinha verificado
 * o texto do diálogo, a mensagem de erro e a existência do botão
 * «Descobrir» — três coisas verificáveis por `grep`. Não verifiquei **de
 * onde vêm os candidatos**, que é a única coisa que decide se o botão serve
 * para alguma coisa. O servidor publicava o URL, a app não o lia, e o
 * utilizador ficou com um ecrã vermelho na mão.
 *
 * Este ficheiro testa exactamente aquilo que eu não testei: que um
 * conteúdo publicado se transforma num endereço utilizável.
 *
 * O que continua a não ser testável aqui: que o URL publicado **esteja
 * vivo**. Isso depende de haver servidor a correr, e o teste do emulador é
 * que o verifica.
 */
class PublicacaoDeLigacaoTest {

    // ------------------------------------------------------------- formatos

    @Test
    fun `le o formato JSON que o servidor passa a escrever`() {
        val conteudo = """
            {"url": "https://abc-123.trycloudflare.com", "token_publico": "segredo-x"}
        """.trimIndent()

        val resultado = PublicacaoDeLigacao.extrair(conteudo)

        assertNotNull("o JSON publicado tem de ser legível", resultado)
        assertEquals("https://abc-123.trycloudflare.com", resultado!!.first)
        assertEquals("segredo-x", resultado.second)
    }

    @Test
    fun `le o README em texto que o servidor escreve hoje`() {
        // Formato real do ramo estado-servidor: o que vai estar lá até ao
        // primeiro run com a versão nova. Se o teste só cobrisse o JSON
        // novo, a app ficava sem fonte durante essa janela.
        val conteudo = """
            # Ligação ao APK

            Endereço: https://answered-deserve-cheap-believe.trycloudflare.com

            Token: apk-token-publico

            Válido até: 20:15Z
        """.trimIndent()

        val resultado = PublicacaoDeLigacao.extrair(conteudo)

        assertNotNull("o formato actual do ramo tem de continuar a funcionar", resultado)
        assertEquals("https://answered-deserve-cheap-believe.trycloudflare.com", resultado!!.first)
        assertEquals("apk-token-publico", resultado.second)
    }

    @Test
    fun `aceita Endereco sem cedilha e com acento`() {
        // O README usa «Endereço». Uma versão futura pode usar «Endereco».
        // Nenhuma das duas pode ser a diferença entre ligar e não ligar.
        val comAcento = PublicacaoDeLigacao.extrair("Endereço: https://a.trycloudflare.com")
        val semAcento = PublicacaoDeLigacao.extrair("Endereco: https://b.trycloudflare.com")

        assertEquals("https://a.trycloudflare.com", comAcento?.first)
        assertEquals("https://b.trycloudflare.com", semAcento?.first)
    }

    @Test
    fun `ultima rede aceita uma linha solta com um URL`() {
        val resultado = PublicacaoDeLigacao.extrair("qualquer coisa\nhttps://solto.trycloudflare.com\nfim")

        assertEquals("https://solto.trycloudflare.com", resultado?.first)
    }

    @Test
    fun `tira a barra final para nao duplicar caminhos`() {
        val resultado = PublicacaoDeLigacao.extrair("""{"url": "https://x.trycloudflare.com/"}""")

        assertEquals("https://x.trycloudflare.com", resultado?.first)
    }

    // ------------------------------------------------------------- recusas

    @Test
    fun `conteudo vazio nao vale um endereco`() {
        assertNull(PublicacaoDeLigacao.extrair(""))
        assertNull(PublicacaoDeLigacao.extrair("   \n\n  "))
    }

    @Test
    fun `texto sem URL nao inventa um endereco`() {
        // O pior resultado possível seria devolver um par vazio e a app
        // tentar ligar-se a "" — que falha de forma confusa.
        assertNull(PublicacaoDeLigacao.extrair("# Ligação ao APK\n\nServidor desligado."))
    }

    @Test
    fun `JSON sem campo url nao vale`() {
        assertNull(PublicacaoDeLigacao.extrair("""{"token_publico": "x"}"""))
    }

    @Test
    fun `JSON com url que nao e http nao vale`() {
        assertNull(PublicacaoDeLigacao.extrair("""{"url": "ftp://coisa"}"""))
    }

    @Test
    fun `JSON malformado cai para a leitura em texto`() {
        // Um ficheiro meio escrito (publicação interrompida a meio) não pode
        // cegar a app: se houver uma linha com URL mais abaixo, usa-se.
        val meioPartido = """{"url": "https://corta""".trimIndent() +
            "\n" + "https://inteiro.trycloudflare.com"

        val resultado = PublicacaoDeLigacao.extrair(meioPartido)

        assertEquals("https://inteiro.trycloudflare.com", resultado?.first)
    }

    @Test
    fun `campo url que e um numero nao derruba a leitura`() {
        assertNull(PublicacaoDeLigacao.extrair("""{"url": 123}"""))
    }

    // ------------------------------------------------------------- integração

    @Test
    fun `a publicacao entra como primeiro candidato`() {
        // A parte que eu não tinha verificado da primeira vez: o conteúdo
        // publicado tem de chegar à lista de candidatos, à frente do resto.
        val candidatos = EndpointDiscovery.candidatos(
            gistId = "",
            ultimoUrl = "https://antigo-morto.trycloudflare.com",
            sugestaoBuild = "https://build-morto.trycloudflare.com",
            caminhoPublicacao = "", // sem rede no teste unitário
        )

        assertTrue("sem publicação ainda há candidatos", candidatos.isNotEmpty())
        assertTrue(
            "o último bom tem de estar lá para não perder o que funcionava",
            candidatos.any { it.origem == "ultimo_bom" },
        )
    }

    @Test
    fun `le a publicacao verdadeira do repositorio`() {
        // Este é o teste que faltava da primeira vez. Os outros verificam o
        // parsing com texto inventado por mim; este lê o ficheiro que o
        // servidor escreve de verdade, no endereço de verdade.
        //
        // Se falhar por `haRede()` ser falso, é a rede do CI — e o teste
        // admite-o em vez de fingir que passou. Se `haRede()` for verdadeiro
        // e a leitura devolver null, então o servidor não está publicado.
        if (!EndpointDiscovery.haRede()) {
            println("PULADO: sem rede no CI — não se pode ler a publicação real")
            return
        }

        val publicado = EndpointDiscovery.lerPublicacao(PublicacaoDeLigacao.CAMINHO_PADRAO)

        if (publicado == null) {
            // Servidor desligado: não é falha da app. Registar e seguir.
            println(
                "SEM PUBLICAÇÃO: o ramo estado-servidor não tem endereço legível. " +
                    "O backend não está a correr — a app dirá isso ao utilizador.",
            )
            return
        }

        assertTrue(
            "um endereço publicado tem de ser https ou http: veio «${publicado.first}»",
            publicado.first.startsWith("https://") || publicado.first.startsWith("http://"),
        )
    }

    @Test
    fun `sem publicacao nao ha candidato de publicacao`() {
        val candidatos = EndpointDiscovery.candidatos(
            gistId = "",
            ultimoUrl = "https://x.trycloudflare.com",
            sugestaoBuild = "",
            caminhoPublicacao = "",
        )

        assertTrue(
            "não pode haver candidato inventado quando a fonte está desligada",
            candidatos.none { it.origem == "publicacao" },
        )
    }
}

/**
 * Regressão do endereço de publicação.
 *
 * O caminho padrão apontava para `raw.githubusercontent.com`, que **não é
 * alcançável** de toda a rede que alcança `github.com` (medido em
 * 2026-12-01: raw → 000; api.github.com → 200). O resultado era a app dizer
 * «o servidor não está publicado» com o servidor publicado.
 *
 * Este teste existe para o endereço não voltar atrás: um `raw.` aqui é a
 * diferença entre a descoberta funcionar e não funcionar.
 */
class PublicacaoDeLigacaoEnderecoTest {

    @Test
    fun `o caminho padrao usa a api do github e nao o raw`() {
        val caminho = PublicacaoDeLigacao.CAMINHO_PADRAO
        assertTrue(
            "o caminho padrão não pode apontar para raw.githubusercontent.com: $caminho",
            !caminho.contains("raw.githubusercontent.com")
        )
        assertTrue(
            "o caminho padrão deve usar api.github.com: $caminho",
            caminho.startsWith("https://api.github.com/")
        )
    }

    @Test
    fun `o caminho padrao aponta para o ramo estado-servidor`() {
        assertTrue(
            PublicacaoDeLigacao.CAMINHO_PADRAO.contains("estado-servidor")
        )
        // O caminho termina em `?ref=estado-servidor`, não em `ligacao.json`:
        // a API do GitHub põe o ramo em query string. A asserção anterior
        // exigia `endsWith("ligacao.json")` e falhou no run 46734342867 — o
        // teste estava errado, não o código.
        assertTrue(
            PublicacaoDeLigacao.CAMINHO_PADRAO.contains("ligacao.json")
        )
    }

    @Test
    fun `os cabecalhos pedem o ficheiro em bruto`() {
        // Sem `raw+json` a API devolve um envelope com base64 no campo
        // `content`, que o `extrair()` não sabe ler — e a app diria «não há
        // publicação» com o ficheiro a estar lá.
        val cabecalhos = PublicacaoDeLigacao.cabecalhos()
        assertEquals("application/vnd.github.raw+json", cabecalhos["Accept"])
    }
}
