package com.automaton.holding.data

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive

/**
 * Onde o servidor publica o seu próprio endereço.
 *
 * ## Porquê este ficheiro existe
 *
 * O servidor de backend já escrevia o URL no ramo `estado-servidor` — e o
 * APK nunca o lia. O resultado foi o pior de dois mundos: havia um canal de
 * descoberta a funcionar de um lado, e do outro a app pedia ao utilizador
 * para copiar o endereço à mão de um sítio onde ele já estava publicado.
 *
 * Verifiquei o texto do diálogo, a mensagem de erro e o botão «Descobrir» e
 * dei o problema por resolvido. Não verifiquei **a que é que o «Descobrir»
 * vai buscar os endereços**. Corrigir os três primeiros não servia de nada
 * enquanto a fonte estivesse desligada.
 *
 * ## As fontes, por ordem de confiança
 *
 *  1. `estado-servidor` no próprio repositório — é o canal que o servidor
 *     já usa. Público, sem chave, sem Gist, sem configuração no telemóvel.
 *  2. Gist público — mantido para quem já o use; continua desligado por
 *     omissão, porque exige que o utilizador cole um id.
 *  3. Último endereço que funcionou.
 *  4. Sugestão do build.
 *  5. Variantes (http/https, portas 8000/8080).
 *
 * A ordem importa pouco: `descobrir()` testa todos e fica com o primeiro
 * que responder. Uma lista ordenada é só uma forma de poupar ligações.
 *
 * ## O que isto NÃO resolve
 *
 * O túnel do cloudflared morre com o processo. Publicar um nome novo não
 * impede o nome velho de morrer — só permite que a app encontre o actual.
 * O backend tem de estar a correr para haver o que encontrar.
 */
object PublicacaoDeLigacao {

    /**
     * Onde o servidor escreve. Público, sem autenticação.
     *
     * ## Porque não é `raw.githubusercontent.com`
     *
     * Era, e durante meses foi um endereço que ninguém testou do lado de
     * onde a app corre. Medido em 2026-12-01 a partir de uma rede que só
     * alcança github.com/api.github.com:
     *
     *   raw.githubusercontent.com/…  ->  000 (não resolve)
     *   github.com/…/raw/…           ->  302 (redirecciona para o raw)
     *   api.github.com/…/contents/…  ->  200 JSON limpo
     *
     * Um 302 não serve: o OkHttp segue-o e vai bater no mesmo raw que está
     * bloqueado. A API do GitHub é a única das três que devolve o conteúdo
     * sem passar pelo domínio de ficheiros estáticos — e é o mesmo domínio
     * que a app já usa para o Gist e para o `haRede()`, portanto não
     * acrescenta dependência nenhuma.
     *
     * O `Accept` é o que faz a API devolver o ficheiro em bruto em vez do
     * envelope `{name, path, content: "<base64>", …}`.
     */
    const val CAMINHO_PADRAO =
        "https://api.github.com/repos/monteirokelvin45-del/" +
            "Holding-Aut-noma-auto-evolutiva/contents/" +
            "ligacao.json?ref=estado-servidor"

    /**
     * Cabeçalhos que a API do GitHub precisa para entregar o ficheiro cru.
     *
     * Sem `raw+json` vem um envelope com o conteúdo em base64 — que o
     * `extrair()` não sabe ler. Ficaria a dizer «não há publicação» com o
     * ficheiro a estar lá.
     */
    fun cabecalhos(): Map<String, String> = mapOf(
        "Accept" to "application/vnd.github.raw+json",
        "X-GitHub-Api-Version" to "2022-11-28",
    )

    /** Quantas linhas de README.md se aceitam como fonte alternativa. */
    private const val MAX_LINHAS = 200

    /**
     * Extrai `url` e `token` do ficheiro publicado.
     *
     * Aceita três formatos, por esta ordem — e a ordem é por robustez, não
     * por preferência:
     *
     *  1. **JSON** (`{"url": "...", "token_publico": "..."}`) — o formato
     *     que o servidor passa a escrever. Estável: mudar o texto do README
     *     não o parte.
     *  2. **README com «Endereço: …»** — o formato actual do ramo. É o que
     *     vai estar lá até ao primeiro run com a versão nova, portanto
     *     ignorá-lo deixaria a app sem fonte durante uma janela inteira.
     *  3. **Qualquer linha que comece por http** — última rede. Não traz
     *     token, mas um endereço sem token ainda deixa a app pedir.
     *
     * Devolve `null` — e não um par vazio — quando não há nada de útil.
     * Distinguir «não há publicação» de «há publicação inválida» é o que
     * permite à app dizer «o servidor não está publicado» em vez de
     * «nenhum endereço respondeu».
     */
    fun extrair(conteudo: String): Pair<String, String>? {
        if (conteudo.isBlank()) return null

        // 1. JSON.
        val doJson = extrairDeJson(conteudo)
        if (doJson != null) return doJson

        // 2. README em texto: «Endereço: https://…» / «Token: …».
        val linhas = conteudo.lines().take(MAX_LINHAS)
        var url: String? = null
        var token = ""
        for (linha in linhas) {
            val limpa = linha.trim().removePrefix("-").trim()
            val minuscula = limpa.lowercase()
            when {
                minuscula.startsWith("endereço:") || minuscula.startsWith("endereco:") ||
                    minuscula.startsWith("url:") -> {
                    val valor = limpa.substringAfter(":").trim()
                    if (valor.startsWith("http")) url = valor
                }
                minuscula.startsWith("token:") -> {
                    token = limpa.substringAfter(":").trim()
                }
            }
        }
        if (url != null) return url.trimEnd('/') to token

        // 3. Qualquer linha que comece por http.
        val solta = linhas.firstOrNull { it.trim().startsWith("http") }
        if (solta != null) return solta.trim().trimEnd('/') to ""

        return null
    }

    private fun extrairDeJson(conteudo: String): Pair<String, String>? {
        val raiz = try {
            Json.parseToJsonElement(conteudo) as? JsonObject
        } catch (e: Exception) {
            null
        } ?: return null
        val url = raiz["url"]?.jsonPrimitive?.contentOrNullSafe() ?: return null
        if (!url.startsWith("http")) return null
        val token = raiz["token_publico"]?.jsonPrimitive?.contentOrNullSafe()
            ?: raiz["token"]?.jsonPrimitive?.contentOrNullSafe()
            ?: ""
        return url.trimEnd('/') to token.trim()
    }

    /**
     * `contentOrNull` rebenta se o campo não for uma string (número, null,
     * objeto). Uma publicação malformada não pode derrubar a descoberta
     * inteira — é só uma fonte a menos.
     */
    private fun kotlinx.serialization.json.JsonPrimitive.contentOrNullSafe(): String? =
        try {
            this.content
        } catch (e: Exception) {
            null
        }
}
