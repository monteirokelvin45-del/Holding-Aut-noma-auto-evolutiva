package com.automaton.holding.widgeta

import com.automaton.holding.data.ApprovalsCounters
import com.automaton.holding.data.KillSwitchState
import com.automaton.holding.data.SystemStatusResponse
import com.automaton.holding.data.TreasuryCounters
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.TimeZone

/**
 * Testes do que o widget mostra.
 *
 * O que está a ser protegido aqui, em concreto: que o widget não invente um
 * saldo. É a única superfície da app que o dono vê sem a abrir, e um «US$ 0.00»
 * quando o servidor só está desligado seria a mentira mais fácil de escrever e
 * a mais cara de descobrir.
 */
class ResumoDoWidgetTest {

    private fun estado(
        owner: Double = 12.40,
        total: Double = 143.50,
        fase: Int = 2,
        nome: String = "Comprovado",
        pendentes: Int = 0,
        criticas: Int = 0,
        pendenteUsd: Double = 0.0,
        congelado: Boolean = false,
    ) = SystemStatusResponse(
        killSwitch = KillSwitchState(engaged = congelado, reason = if (congelado) "teste" else ""),
        treasury = TreasuryCounters(
            phase = fase,
            phaseName = nome,
            totalAssetsUsd = total,
            balancesUsd = com.automaton.holding.data.Balances(owner = owner),
        ),
        approvals = ApprovalsCounters(
            pending = pendentes,
            critical = criticas,
            pendingUsd = pendenteUsd,
        ),
    )

    // ------------------------------------------------------------------ vazio
    @Test
    fun `sem estado nao mostra zero mostra travessao`() {
        val linhas = ResumoDoWidget.de(null, agoraMs = 1_000_000, ultimoSucessoMs = null)

        assertEquals("—", linhas.saldo)
        assertEquals("—", linhas.patrimonio)
        assertFalse("sem dados, o botão não pode accionar nada", linhas.temDados)
        assertFalse(linhas.congelado)
        assertEquals("nunca ligou ao servidor", linhas.rodape)
    }

    @Test
    fun `falha depois de um sucesso diz que os dados sao velhos`() {
        val agora = 1_000_000_000L
        val linhas = ResumoDoWidget.de(null, agoraMs = agora, ultimoSucessoMs = agora - 42 * 60_000)

        assertFalse(linhas.temDados)
        assertTrue("tem de dizer a idade: ${linhas.rodape}", linhas.rodape.contains("42 min"))
        assertTrue(linhas.rodape.contains("sem ligação"))
    }

    // ------------------------------------------------------------------ saldo
    @Test
    fun `saldo formatado com duas casas e separador de milhares`() {
        val agora = 1_000_000L
        val linhas = ResumoDoWidget.de(estado(owner = 1234.5), agora, agora - 5_000)

        assertEquals("US$ 1,234.50", linhas.saldo)
        assertEquals("Disponível", linhas.rotuloSaldo)
        assertEquals("Fase 2 · Comprovado", linhas.fase)
        assertTrue(linhas.temDados)
    }

    @Test
    fun `valor pequeno nao aparece como zero`() {
        // 0.004 USD arredondado a 2 casas daria «US$ 0.00», que lê como cofre
        // vazio. Mostra-se que há algo, sem inventar precisão.
        assertEquals("<US$ 0.01", ResumoDoWidget.usd(0.004))
        assertEquals("US$ 0.00", ResumoDoWidget.usd(0.0))
        assertEquals("US$ 0.01", ResumoDoWidget.usd(0.006))
    }

    @Test
    fun `valor invalido nao vira numero`() {
        assertEquals("—", ResumoDoWidget.usd(Double.NaN))
        assertEquals("—", ResumoDoWidget.usd(Double.POSITIVE_INFINITY))
    }

    @Test
    fun `negativo mantem o sinal`() {
        assertEquals("US$ -12.30", ResumoDoWidget.usd(-12.3))
    }

    // ------------------------------------------------------------ kill switch
    @Test
    fun `congelado troca o rotulo e o selo`() {
        val agora = 1_000_000L
        val linhas = ResumoDoWidget.de(estado(congelado = true), agora, agora)

        assertTrue(linhas.congelado)
        assertTrue(linhas.seloPerigo)
        assertEquals("CONGELADO", linhas.selo)
        assertEquals("Congelado", linhas.rotuloSaldo)
        // O saldo continua visível: congelar pára operações, não esconde o
        // dinheiro. O dono tem de saber o que está parado.
        assertEquals("US$ 12.40", linhas.saldo)
    }

    @Test
    fun `livre nao pinta de vermelho`() {
        val linhas = ResumoDoWidget.de(estado(), 1_000_000L, 1_000_000L)
        assertFalse(linhas.seloPerigo)
        assertEquals("LIVRE", linhas.selo)
    }

    // ------------------------------------------------------------ aprovações
    @Test
    fun `sem aprovacoes diz nada a espera`() {
        val linhas = ResumoDoWidget.de(estado(pendentes = 0), 1_000_000L, 1_000_000L)
        assertEquals("nada à espera", linhas.aprovacoes)
    }

    @Test
    fun `aprovacoes com criticas e dinheiro`() {
        val linhas = ResumoDoWidget.de(
            estado(pendentes = 3, criticas = 1, pendenteUsd = 12.4),
            1_000_000L,
            1_000_000L,
        )
        assertEquals("3 à espera (1 críticas) · US$ 12.40", linhas.aprovacoes)
    }

    @Test
    fun `aprovacoes sem dinheiro nao acrescenta zero`() {
        val linhas = ResumoDoWidget.de(estado(pendentes = 2), 1_000_000L, 1_000_000L)
        assertEquals("2 à espera", linhas.aprovacoes)
    }

    // ---------------------------------------------------------------- rodape
    @Test
    fun `idade dos dados em segundos minutos horas e dias`() {
        val agora = 10_000_000_000L
        assertEquals("0 s", ResumoDoWidget.quando(agora, agora))
        assertEquals("59 s", ResumoDoWidget.quando(agora - 59_000, agora))
        assertEquals("1 min", ResumoDoWidget.quando(agora - 60_000, agora))
        assertEquals("59 min", ResumoDoWidget.quando(agora - 59 * 60_000, agora))
        assertEquals("1 h", ResumoDoWidget.quando(agora - 60 * 60_000, agora))
        assertEquals("1 d", ResumoDoWidget.quando(agora - 24 * 60 * 60_000, agora))
    }

    @Test
    fun `relogio atrasado nao da idade negativa`() {
        // O telefone pode estar uns segundos atrás do servidor; «-3 s» seria
        // absurdo no ecrã.
        assertEquals("0 s", ResumoDoWidget.quando(1_100_000, 1_000_000))
    }

    @Test
    fun `quando nao ha instante devolve nulo`() {
        assertNull(ResumoDoWidget.quando(null, 1_000_000))
    }

    @Test
    fun `com dados frescos o rodape diz ha quanto tempo`() {
        val agora = 1_000_000L
        val linhas = ResumoDoWidget.de(estado(), agora, agora - 12_000)
        assertEquals("ligado há 12 s", linhas.rodape)
    }

    @Test
    fun `hora respeita o fuso dado`() {
        // 1 de Janeiro de 2026, 00:00 UTC.
        val instante = 1767225600000L
        assertEquals("00:00", ResumoDoWidget.hora(instante, TimeZone.getTimeZone("UTC")))
        assertEquals("02:00", ResumoDoWidget.hora(instante, TimeZone.getTimeZone("Africa/Maputo")))
    }

    // -------------------------------------------------------------- progresso
    @Test
    fun `progresso limitado entre zero e um`() {
        assertEquals(0.5f, ResumoDoWidget.progresso(750.0, 1500.0)!!, 0.001f)
        assertEquals(1f, ResumoDoWidget.progresso(9_000.0, 1500.0)!!, 0.001f)
        assertEquals(0f, ResumoDoWidget.progresso(0.0, 1500.0)!!, 0.001f)
    }

    @Test
    fun `progresso sem limiar devolve nulo em vez de dividir por zero`() {
        assertNull(ResumoDoWidget.progresso(100.0, 0.0))
        assertNull(ResumoDoWidget.progresso(100.0, -5.0))
    }
}
