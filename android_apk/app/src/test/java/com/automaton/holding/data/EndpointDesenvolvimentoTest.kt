package com.automaton.holding.data

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * O endereço do emulador não é «um servidor em baixo».
 *
 * O utilizador viu no ecrã, em 2026-12-01, o campo já preenchido com
 * `http://10.0.2.2:8000` e a mensagem «Firewall do computador a bloquear a
 * porta?». As duas coisas estão erradas para quem só tem telemóvel: o
 * endereço não pode existir fora do emulador, e o conselho é sobre uma
 * máquina que ele não tem.
 */
class EndpointDesenvolvimentoTest {

    @Test
    fun `10_0_2_2 e a maquina de desenvolvimento`() {
        assertTrue(EndpointRules.eDaMaquinaDeDesenvolvimento("http://10.0.2.2:8000"))
        assertTrue(EndpointRules.eDaMaquinaDeDesenvolvimento("http://10.0.2.2:8000/"))
        assertTrue(EndpointRules.eDaMaquinaDeDesenvolvimento("https://10.0.2.2"))
    }

    @Test
    fun `loopback e a maquina de desenvolvimento`() {
        assertTrue(EndpointRules.eDaMaquinaDeDesenvolvimento("http://localhost:8000"))
        assertTrue(EndpointRules.eDaMaquinaDeDesenvolvimento("http://127.0.0.1:8000"))
    }

    @Test
    fun `um endereco publico nao e da maquina de desenvolvimento`() {
        assertFalse(
            EndpointRules.eDaMaquinaDeDesenvolvimento(
                "https://getting-dow-sacramento-get.trycloudflare.com"
            )
        )
        assertFalse(EndpointRules.eDaMaquinaDeDesenvolvimento("https://api.exemplo.co.mz"))
    }

    @Test
    fun `um ip privado pode ser um servidor real e nao entra nesta regra`() {
        // 192.168.x.x na mesma Wi-Fi é um servidor verdadeiro, por isso tem
        // conselho próprio («mesma Wi-Fi»). Só o emulador e o loopback é que
        // não podem existir num telemóvel.
        assertFalse(EndpointRules.eDaMaquinaDeDesenvolvimento("http://192.168.1.10:8000"))
        assertFalse(EndpointRules.eDaMaquinaDeDesenvolvimento("http://10.0.0.5:8000"))
    }

    @Test
    fun `endereco malformado nao rebenta`() {
        assertFalse(EndpointRules.eDaMaquinaDeDesenvolvimento(""))
        assertFalse(EndpointRules.eDaMaquinaDeDesenvolvimento("nao e um url"))
        assertFalse(EndpointRules.eDaMaquinaDeDesenvolvimento("http://"))
    }

    @Test
    fun `maiusculas no anfitriao contam`() {
        assertTrue(EndpointRules.eDaMaquinaDeDesenvolvimento("http://LOCALHOST:8000"))
    }
}
