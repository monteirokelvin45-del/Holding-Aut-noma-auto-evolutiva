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

    /** Onde o servidor escreve. Caminho público, sem autenticação. */
    const val CAMINHO_PADRAO =
        "https://raw.githubusercontent.com/monteirokelvin45-del/" +
            "Holding-Aut-noma-auto-evolutiva/estado-servidor/ligacao.json"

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
