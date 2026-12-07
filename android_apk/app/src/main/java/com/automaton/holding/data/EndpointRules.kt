package com.automaton.holding.data

/**
 * Regras de endereço do backend, sem dependências de Android.
 *
 * Vive separado de [EndpointSettings] por uma razão prática: assim pode ser
 * testada em JVM (testes unitários rápidos, sem emulador nem Robolectric).
 * As duas barreiras — esta validação e o `network_security_config` — têm de
 * concordar sobre o que é "rede local".
 */
object EndpointRules {

    /**
     * Este endereço só existe numa máquina de desenvolvimento?
     *
     * É a pergunta que faltava nas mensagens de erro. O APK saía apontado para
     * `10.0.2.2:8000` — o endereço com que o emulador Android alcança o
     * `localhost` do computador anfitrião. Num telemóvel real isso não é «um
     * servidor em baixo»: é um endereço que **não pode** existir. E o
     * utilizador recebia «Firewall do computador a bloquear a porta?», que é
     * um conselho sobre uma máquina que ele não tem.
     *
     * `10.0.2.2` e `localhost` são os dois que aparecem por omissão num build
     * de debug. Um IP privado da RFC 1918 *pode* ser um servidor real na
     * mesma Wi-Fi, portanto não entra aqui — esse caso tem conselho próprio.
     */
    fun eDaMaquinaDeDesenvolvimento(url: String): Boolean {
        val anfitriao = try {
            java.net.URI(url.trim()).host.orEmpty().lowercase()
        } catch (e: Exception) {
            return false
        }
        return anfitriao == "10.0.2.2" ||
            anfitriao == "localhost" ||
            anfitriao == "127.0.0.1" ||
            anfitriao == "::1"
    }


    sealed class Validacao {
        data class Ok(val url: String) : Validacao()
        data class Erro(val motivo: String) : Validacao()
    }

    /**
     * Valida o que o utilizador escreveu.
     *
     * Aceita o que as pessoas escrevem na prática: `192.168.1.42:8000` sem
     * esquema, que se assume `http://`. Recusa o que não pode funcionar, com o
     * motivo em português — «erro de rede» não ensina nada a quem instala.
     */
    fun validar(entrada: String): Validacao {
        // Aspas e espaços à volta vêm de colar um valor de um ficheiro ou de
        // uma conversa. Medido na prática: o ecrã mostrou
        // `"answered-deserve-cheap-believe.trycloudflare.com"` com as aspas
        // incluídas — e o utilizador leu a mensagem de erro a dizer que não
        // encontrava um host com aspas no nome. O endereço estava certo.
        val bruto = entrada.trim().trim('"', '\'', ' ', '\n')
        if (bruto.isEmpty()) return Validacao.Erro("indique o endereço do backend")

        val comEsquema = when {
            bruto.startsWith("http://") || bruto.startsWith("https://") -> bruto
            "://" in bruto -> return Validacao.Erro("só http:// ou https:// são suportados")
            else -> "http://$bruto"
        }

        val url = try {
            java.net.URI(comEsquema)
        } catch (e: Exception) {
            return Validacao.Erro("endereço inválido: ${e.message}")
        }

        val anfitriao = url.host
            ?: return Validacao.Erro("falta o anfitrião (ex.: 192.168.1.42:8000)")
        if (url.port > 65535) return Validacao.Erro("porta inválida")

        val seguro = comEsquema.startsWith("https://")
        if (!seguro && !ehRedePrivada(anfitriao)) {
            return Validacao.Erro(
                "HTTP em claro só para a rede local. Para $anfitriao use https://"
            )
        }
        return Validacao.Ok(comEsquema.trimEnd('/'))
    }

    /**
     * `10.0.2.2` (emulador), loopback, as três gamas privadas da RFC 1918,
     * link-local de hotspot e nomes `.local` (mDNS).
     *
     * ATENÇÃO — as duas barreiras:
     *
     * Esta função decide o que o UTILIZADOR pode escrever. Quem decide se o
     * Android deixa passar o pacote é o `network_security_config.xml`, e ele
     * é outra coisa: autoriza cleartext para os nomes `10.0.2.2`, `localhost`,
     * `127.0.0.1` e `*.local`, e — no build de DEBUG — para IPs literais
     * através do `<base-config cleartextTrafficPermitted="true">`. O build de
     * RELEASE usa `src/release/res/xml/network_security_config.xml`, onde o
     * cleartext é proibido sem excepções.
     *
     * Estiveram em desacordo até 2026-12-07: aqui aceitava-se 192.168/16 e no
     * XML de debug não passava nada fora dos quatro nomes, portanto a app
     * validava um endereço com que não sabia falar. Agora concordam.
     */
    fun ehRedePrivada(anfitriao: String): Boolean {
        val h = anfitriao.trim().lowercase()
        if (h == "localhost" || h == "10.0.2.2") return true
        if (h.endsWith(".local")) return true
        val partes = h.split(".")
        if (partes.size != 4) return false
        val octetos = partes.map { it.toIntOrNull() ?: return false }
        if (octetos.any { it !in 0..255 }) return false
        val (a, b) = octetos
        return when {
            a == 127 -> true                      // loopback
            a == 10 -> true                       // 10/8
            a == 192 && b == 168 -> true          // 192.168/16
            a == 172 && b in 16..31 -> true       // 172.16/12
            a == 169 && b == 254 -> true          // link-local / hotspot
            else -> false
        }
    }
}
