package com.automaton.holding.ui.theme

import androidx.compose.ui.graphics.Color
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A paleta tem contraste suficiente para se ler ao sol de Maputo?
 *
 * Porque é que isto é um teste e não uma opinião
 * ----------------------------------------------
 *
 * «O app está feio» não se testa. «O texto cinzento sobre o fundo escuro tem
 * contraste 4,5:1» testa-se — e é isso que decide se o dono consegue ler o
 * saldo ao sol, num telemóvel de gama baixa, com o ecrã riscado.
 *
 * A regra é a WCAG 2.1 AA: 4,5:1 para texto normal, 3:1 para texto grande e
 * para elementos gráficos que transportam informação. Não é uma preferência
 * estética; é o mínimo para não excluir quem tem pouca visão.
 *
 * Não foram adicionadas bibliotecas de UI para isto — nem Lottie, nem Vico,
 * nem Coil, que são Apache-2.0. A paleta já está no `Theme.kt` e a verificação
 * é aritmética pura a correr na JVM.
 */
class ContrasteDaPaletaTest {

    /** Luminância relativa, conforme a WCAG 2.1 (secção de contraste). */
    private fun luminancia(cor: Color): Double {
        fun canal(valor: Float): Double {
            val v = valor.toDouble()
            return if (v <= 0.03928) v / 12.92 else Math.pow((v + 0.055) / 1.055, 2.4)
        }
        return 0.2126 * canal(cor.red) + 0.7152 * canal(cor.green) + 0.0722 * canal(cor.blue)
    }

    private fun razao(a: Color, b: Color): Double {
        val la = luminancia(a)
        val lb = luminancia(b)
        val claro = maxOf(la, lb)
        val escuro = minOf(la, lb)
        return (claro + 0.05) / (escuro + 0.05)
    }

    private fun exigirAa(nome: String, frente: Color, fundo: Color) {
        val razao = razao(frente, fundo)
        assertTrue(
            "$nome tem contraste %.2f:1, abaixo do mínimo AA de 4.5:1".format(razao),
            razao >= 4.5,
        )
    }

    @Test
    fun `o texto principal le-se sobre todos os fundos`() {
        exigirAa("TextPrimary/Background", HoldingsColors.TextPrimary, HoldingsColors.Background)
        exigirAa("TextPrimary/Surface", HoldingsColors.TextPrimary, HoldingsColors.Surface)
        exigirAa(
            "TextPrimary/SurfaceVariant",
            HoldingsColors.TextPrimary,
            HoldingsColors.SurfaceVariant,
        )
    }

    @Test
    fun `o texto secundario le-se sobre todos os fundos`() {
        // Este é o que costuma falhar nas paletas escuras: o cinzento "muted"
        // é discreto por definição, e é fácil torná-lo ilegível.
        exigirAa("TextMuted/Background", HoldingsColors.TextMuted, HoldingsColors.Background)
        exigirAa("TextMuted/Surface", HoldingsColors.TextMuted, HoldingsColors.Surface)
        exigirAa(
            "TextMuted/SurfaceVariant",
            HoldingsColors.TextMuted,
            HoldingsColors.SurfaceVariant,
        )
    }

    @Test
    fun `as cores de estado leem-se como texto sobre o fundo`() {
        // «CONGELADO» a vermelho e «LIVRE» a verde são texto: têm de passar AA.
        exigirAa("Success/Background", HoldingsColors.Success, HoldingsColors.Background)
        exigirAa("Danger/Background", HoldingsColors.Danger, HoldingsColors.Background)
        exigirAa("Warning/Background", HoldingsColors.Warning, HoldingsColors.Background)
        exigirAa("Accent/Background", HoldingsColors.Accent, HoldingsColors.Background)
        exigirAa("Tax/Background", HoldingsColors.Tax, HoldingsColors.Background)
    }

    @Test
    fun `o ciano de accao contrasta com o texto escuro que leva em cima`() {
        // Os botões usam onPrimary = 0xFF04121C sobre Accent. Se isto falhar,
        // o rótulo do botão principal desaparece.
        exigirAa("onPrimary/Accent", Color(0xFF04121C), HoldingsColors.Accent)
    }

    @Test
    fun `a borda e discreta de proposito e nao precisa de AA`() {
        // Uma borda de 1 dp que separa cartões é decoração, não informação.
        // A WCAG não lhe exige 4,5:1 — exigiria se fosse o único sinal de um
        // estado. Aqui não é: o estado tem sempre texto e cor próprios.
        //
        // Este teste fixa a intenção para que ninguém "corrija" a borda para
        // um cinzento berrante e estrague a hierarquia visual do ecrã.
        val razao = razao(HoldingsColors.Border, HoldingsColors.Surface)
        assertTrue(
            "a borda (%.2f:1) deixou de ser discreta".format(razao),
            razao < 2.0,
        )
    }
}
