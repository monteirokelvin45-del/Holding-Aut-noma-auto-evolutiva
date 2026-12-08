package com.automaton.holding.data

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.IOException
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLException

/**
 * Descobre sozinho qual backend está a responder — pela ordem que funciona.
 *
 * ## O problema que isto resolve
 *
 * O utilizador do APK não tem computador. A primeira solução foi pedir-lhe
 * para escrever o endereço à mão, e a segunda deu-lhe um túnel que morria
 * ao fim de uma hora: os dois caminhos acabavam no mesmo sítio — um ecrã
 * vermelho a dizer «não encontro» e uma pessoa a reescrever um URL.
 *
 * ## Como se resolve de raiz
 *
 * O problema deixa de ser «que endereço escrevo» e passa a ser «que
 * endereços podem existir». Três fontes, por ordem de qualidade:
 *
 *  0. **Publicação do servidor** (`estado-servidor`) — o servidor escreve o
 *     seu URL no próprio repositório quando arranca, e a app lê-o. É a
 *     fonte principal: pública, sem chave, sem configuração no telemóvel.
 *     (Antes desta versão o servidor publicava e a app não lia — o canal
 *     existia só de um lado.)
 *  1. **GitHub Gist** (se o utilizador colar um ID nas Definições) — o
 *     servidor publica lá o seu URL actual quando arranca. O endereço deixa
 *     de ser adivinhado: é lido. Se o contêiner reiniciar, o aparelho apanha
 *     o novo no arranque seguinte.
 *  2. **Último endereço bom** — guardado no telefone. Não custa nada e
 *     resolve o caso normal (o servidor não mudou).
 *  3. **Endereços derivados** — a partir do endereço actual, variantes que
 *     já se usaram neste projecto (o túnel novo quando o antigo morreu, a
 *     porta alternativa de um servidor que arrancou noutra).
 *
 * O que **não** se faz: procurar IPs na rede local. Num telemóvel em dados
 * móveis não há rede local, e um varrimento cega é a receita para um
 * anti-vírus de operadora bloquear a app.
 *
 * ## Regra de ouro
 *
 * Nada disto é chamado sem o utilizador ver. Se a descoberta muda o
 * endpoint, a app diz **de onde veio** («endereço novo publicado pelo
 * servidor»). Um cliente que muda de servidor em silêncio é indistinguível
 * de um cliente comprometido.
 */
object EndpointDiscovery {

    private const val TAG = "EndpointDiscovery"

    /** Quanto tempo cada candidato tem para responder ao `/health`. */
    private const val TIMEOUT_MS = 6_000L

    data class Candidato(
        val url: String,
        /** github_gist | ultimo_bom | variante | manual */
        val origem: String,
        val confianca: Int,
        /**
         * Token que veio **com este endereço** (do `ligacao.json`), não o que
         * estava guardado no telemóvel.
         *
         * O campo existe por um defeito medido: a descoberta substituía o
         * endereço e mantinha o token antigo. Como o `/health` não devolve
         * token nenhum, `achado.token` vinha vazio e a app ia buscar o valor
         * guardado — de um servidor anterior. Resultado: endereço novo, token
         * velho, 401 em tudo o que escreve, e a app a dizer-se «ligada».
         *
         * Endereço e token são publicados juntos; têm de viajar juntos.
         */
        val token: String = "",
    )

    data class Resultado(
        val url: String,
        val origem: String,
        val token: String,
        /**
         * De onde veio o token que ficou em [token]: `publicacao`, `build`,
         * `guardado`… A app mostra-o quando muda de servidor.
         */
        val origemToken: String = "",
        /**
         * Impressão do token que o servidor deste endereço exige. Vazio se o
         * servidor não anuncia nenhuma (sem token, ou versão antiga).
         */
        val tokenExigido: String = "",
        /** Candidatos que responderam, do melhor para o pior. */
        val tentados: List<String>,
        val falhas: Map<String, String>,
    )

    private val cliente: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(TIMEOUT_MS, TimeUnit.MILLISECONDS)
        .readTimeout(TIMEOUT_MS, TimeUnit.MILLISECONDS)
        // Sem limite total, uma ligação que abre e nunca responde (túnel
        // morto a meio) segurava a descoberta por tempo indefinido. O
        // connectTimeout não cobre o caso «ligou, mas não fala».
        .callTimeout(TIMEOUT_MS * 2, TimeUnit.MILLISECONDS)
        .build()

    /**
     * Constrói a lista de candidatos, do mais fiável para o menos.
     *
     * @param gistId id de um Gist público onde o servidor publica o URL;
     *               vazio desliga esta fonte.
     * @param ultimoUrl último endereço que funcionou (vem de EndpointSettings).
     * @param sugestaoBuild endereço por omissão do build.
     */
    fun candidatos(
        gistId: String,
        ultimoUrl: String,
        sugestaoBuild: String,
        caminhoPublicacao: String = PublicacaoDeLigacao.CAMINHO_PADRAO,
        /**
         * Endereços que funcionaram antes, do mais recente para o mais antigo
         * (ver [HistoricoDeEnderecos]).
         *
         * Existe porque havia **uma** posição para o «último bom»: uma leitura
         * má da publicação — o ramo a meio de uma reescrita, um servidor que
         * acabou de morrer — substituía o único endereço que servia por um
         * morto, e a app ficava sem nada. Com o histórico, cair para o
         * penúltimo é uma tentativa, não um desastre.
         */
        historico: List<String> = emptyList(),
    ): List<Candidato> {
        val lista = mutableListOf<Candidato>()

        // Fonte 0: o que o servidor publica. Vem antes do Gist porque não
        // exige nada do utilizador — nem um id colado, nem um ecrã visitado.
        val publicacao = if (caminhoPublicacao.isNotBlank()) {
            lerPublicacao(caminhoPublicacao)
        } else {
            null
        }
        if (publicacao != null) {
            lista += Candidato(publicacao.first, "publicacao", 120, publicacao.second)
        }

        val doGist = if (gistId.isNotBlank()) lerGist(gistId) else null
        if (doGist != null) {
            lista += Candidato(doGist.first, "github_gist", 100, doGist.second)
        }

        if (ultimoUrl.isNotBlank() && ultimoUrl != doGist?.first) {
            lista += Candidato(ultimoUrl.trimEnd('/'), "ultimo_bom", 80)
        }

        // Histórico: os que já serviram, por ordem de recência. Confiança
        // decrescente mas sempre acima das variantes — um endereço que
        // respondeu ontem é melhor palpite do que um host com outra porta.
        historico.forEachIndexed { indice, url ->
            if (url.isNotBlank() && url != ultimoUrl) {
                lista += Candidato(url.trimEnd('/'), "historico", 70 - indice)
            }
        }

        // Variantes: o mesmo host noutro esquema/porta. Serve para o caso em
        // que o servidor passou de http para https (ou o contrário) e para
        // o endereço antigo do túnel quando há um novo no gist.
        val base = publicacao?.first
            ?: doGist?.first
            ?: ultimoUrl.ifBlank { sugestaoBuild }
        lista += variantes(base).map { Candidato(it, "variante", 40) }

        if (sugestaoBuild.isNotBlank()) {
            lista += Candidato(sugestaoBuild.trimEnd('/'), "build", 20)
        }

        return lista
            .distinctBy { it.url }
            .filter { it.url.isNotBlank() }
            .sortedByDescending { it.confianca }
    }

    /**
     * Variantes plausíveis de um endereço.
     *
     * Deliberadamente poucas: cada tentativa é uma ligação de rede, e num
     * telemóvel em 4G isso conta. Aqui só entram mudanças que este projecto
     * já viu acontecer na prática.
     */
    fun variantes(url: String): List<String> {
        if (url.isBlank()) return emptyList()
        val limpo = url.trim().trimEnd('/')
        val saida = mutableListOf<String>()
        when {
            limpo.startsWith("http://") -> saida += limpo.replaceFirst("http://", "https://")
            limpo.startsWith("https://") -> saida += limpo.replaceFirst("https://", "http://")
        }
        // O backend já correu na 8000 e na 8080 neste projecto.
        listOf("8000", "8080").forEach { porta ->
            val semPorta = limpo.replace(Regex(":(\\d+)$"), "")
            if (semPorta != limpo) saida += "$semPorta:$porta"
        }
        return saida.filter { it != limpo }
    }

    /**
     * Lê o endereço que o servidor publicou e devolve (url, token).
     *
     * `null` significa «não há publicação legível» — o servidor está
     * desligado, ou nunca publicou. Não é um erro fatal: a descoberta
     * continua com as fontes seguintes. Mas é a diferença entre «o servidor
     * não está publicado» e «o servidor está publicado e não responde», e a
     * app deve poder dizer qual das duas é.
     */
    fun lerPublicacao(caminho: String): Pair<String, String>? {
        val construtor = Request.Builder().url(caminho)
        // O endereço padrão é a API do GitHub, que só devolve o ficheiro cru
        // com `Accept: application/vnd.github.raw+json`. Um caminho que não
        // seja a API ignora estes cabeçalhos sem prejuízo.
        for ((nome, valor) in PublicacaoDeLigacao.cabecalhos()) {
            construtor.header(nome, valor)
        }
        val pedido = construtor.build()
        return try {
            cliente.newCall(pedido).execute().use { resposta ->
                if (!resposta.isSuccessful) return null
                PublicacaoDeLigacao.extrair(resposta.body?.string().orEmpty())
            }
        } catch (e: Exception) {
            null
        }
    }

    /**
     * A rede do aparelho responde? Usado para distinguir «o servidor não
     * publicou nada» de «este telemóvel não tem rede».
     *
     * Os testes unitários correm na JVM do CI, onde a rede é restringida de
     * propósito: sem esta distinção, um teste que falha por falta de rede
     * seria lido como «a app não lê a publicação», quando na verdade não
     * houve rede para ler.
     */
    fun haRede(): Boolean = try {
        val pedido = Request.Builder()
            .url("https://api.github.com/zen")
            .header("Accept", "text/plain")
            .build()
        cliente.newBuilder()
            .callTimeout(3_000L, TimeUnit.MILLISECONDS)
            .build()
            .newCall(pedido).execute().use { it.isSuccessful }
    } catch (e: Exception) {
        false
    }

    /**
     * Lê o Gist e devolve (url, token) — ou `null` se não houver nada útil.
     *
     * O Gist é público, por isso o token que lá pode estar é o **token
     * público** (`token_publico`), não o de escrita. Se o serviço não tiver
     * esse conceito, o campo vem vazio e o utilizador mantém o que já tinha.
     */
    fun lerGist(gistId: String): Pair<String, String>? {
        val id = gistId.trim().substringAfterLast('/')
        if (id.isBlank()) return null
        val pedido = Request.Builder()
            .url("https://api.github.com/gists/$id")
            .header("Accept", "application/vnd.github+json")
            .build()
        return try {
            cliente.newCall(pedido).execute().use { resposta ->
                if (!resposta.isSuccessful) return null
                val corpo = resposta.body?.string().orEmpty()
                extrairDoGist(corpo)
            }
        } catch (e: Exception) {
            // Rede, DNS, TLS: todas significam «não há nada aqui», não
            // «a app deve rebentar». Um Gist inacessível é só uma fonte a
            // menos.
            null
        }
    }

    /**
     * Extrai `url` e `token` do JSON de um Gist.
     *
     * Separado da rede para poder ser testado sem internet — e porque o
     * formato de um Gist (ficheiros aninhados) é a parte que se parte.
     */
    fun extrairDoGist(corpoJson: String): Pair<String, String>? {
        val raiz = try {
            Json.parseToJsonElement(corpoJson) as? JsonObject
        } catch (e: Exception) {
            null
        } ?: return null
        val ficheiros = raiz["files"] as? JsonObject ?: return null
        for ((_, valor) in ficheiros) {
            val ficheiro = valor as? JsonObject ?: continue
            val conteudo = ficheiro["content"]?.jsonPrimitive?.contentOrNull ?: continue
            val interno = try {
                Json.parseToJsonElement(conteudo) as? JsonObject
            } catch (e: Exception) {
                null
            }
            if (interno != null) {
                val url = interno["url"]?.jsonPrimitive?.contentOrNull ?: continue
                val token = interno["token_publico"]?.jsonPrimitive?.contentOrNull
                    ?: interno["token"]?.jsonPrimitive?.contentOrNull
                    ?: ""
                if (url.startsWith("http")) return url.trimEnd('/') to token
            } else {
                // Ficheiro com uma linha só, o URL em texto puro.
                val linha = conteudo.lines().firstOrNull { it.trim().startsWith("http") }
                if (linha != null) return linha.trim().trimEnd('/') to ""
            }
        }
        return null
    }

    /**
     * Procura o primeiro candidato que responde a `/health` com 200 e
     * devolve-o com a fonte. `null` se nenhum responder — e nesse caso a
     * app mostra o ecrã de ligação manual, que continua a existir.
     */
    fun descobrir(candidatos: List<Candidato>): Resultado? {
        val falhas = mutableMapOf<String, String>()
        val tentados = mutableListOf<String>()
        for (c in candidatos) {
            tentados += "${c.origem}:${c.url}"
            when (val estado = testar(c.url)) {
                is EstadoSaude.Ok -> {
                    // O token publicado só serve se o servidor o confirmar.
                    // Se o `/health` devolveu um token, é esse que vale: o
                    // do ficheiro pode estar desactualizado (publicado por
                    // um arranque anterior).
                    return Resultado(
                        url = c.url,
                        origem = c.origem,
                        token = estado.token,
                        origemToken = if (c.token.isNotBlank()) c.origem else "",
                        tokenExigido = estado.tokenExigido,
                        tentados = tentados,
                        falhas = falhas,
                    )
                }
                is EstadoSaude.Falha -> falhas[c.url] = estado.motivo
            }
        }
        return null
    }

    /**
     * O `/health` devolve `token_exigido`: os primeiros 12 caracteres do
     * sha256 do token que o servidor exige. NUNCA o token. É o que permite
     * comparar «o token que tenho» com «o token que este servidor aceita» sem
     * ter de descobrir por tentativa e erro num 401.
     *
     * Vazio = servidor sem token configurado (escrita aberta) ou servidor
     * antigo que ainda não publica este campo. Nos dois casos não se compara.
     */
    sealed interface EstadoSaude {
        data class Ok(val token: String, val tokenExigido: String = "") : EstadoSaude
        data class Falha(val motivo: String) : EstadoSaude
    }

    /**
     * Testa um endpoint. Além de saber se responde, guarda o token que o
     * backend anuncia no `/health` — assim o utilizador não tem de o copiar
     * de um sítio nenhum.
     */
    fun testar(url: String): EstadoSaude {
        val pedido = Request.Builder().url("$url/health").get().build()
        return try {
            cliente.newCall(pedido).execute().use { resposta ->
                if (!resposta.isSuccessful) {
                    return EstadoSaude.Falha("HTTP ${resposta.code}")
                }
                val corpo = resposta.body?.string().orEmpty()
                val obj = try {
                    Json.parseToJsonElement(corpo) as? JsonObject
                } catch (e: Exception) {
                    null
                }
                // NOTA: `/health` não devolve o token, e nunca deve devolver.
                // Devolve a *impressão* do que exige. O token em claro chega
                // pelo `ligacao.json` (fonte) e viaja no [Candidato].
                val exigido = try {
                    obj?.get("token_exigido")?.jsonPrimitive?.contentOrNull ?: ""
                } catch (e: Exception) {
                    ""
                }
                EstadoSaude.Ok("", exigido)
            }
        } catch (e: SSLException) {
            EstadoSaude.Falha("TLS: ${e.message ?: "certificado"}")
        } catch (e: IOException) {
            EstadoSaude.Falha("rede: ${e.message ?: "sem resposta"}")
        } catch (e: Exception) {
            EstadoSaude.Falha("erro: ${e.message ?: e::class.simpleName}")
        }
    }
}

