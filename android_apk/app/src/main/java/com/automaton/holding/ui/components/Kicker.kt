package com.automaton.holding.ui.components

import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.automaton.holding.ui.theme.HoldingsColors

/**
 * A regra do «kicker», num sítio só.
 *
 * ## O que é
 *
 * Um kicker é a etiqueta pequena e maiúscula que diz de que assunto é o bloco
 * que vem a seguir: «PIPELINE», «LIGAÇÃO AO SERVIDOR», «SALDO». Não é
 * decoração — é a hierarquia do ecrã a funcionar sem se gastar tamanho de
 * letra em títulos grandes num telemóvel de 5 polegadas.
 *
 * ## Porque é que isto é código e não uma opinião
 *
 * Estava escrito à mão em cinco ecrãs, com três tamanhos diferentes (9, 10 e
 * 11 sp) e maiusculização feita em sítios uns e esquecida noutros. O resultado
 * lê-se como descuido: dois blocos do mesmo nível parecem de níveis
 * diferentes. Aqui a regra é uma só, verificada por
 * [com.automaton.holding.ui.components.KickerRegraTest], e mudá-la muda-a em
 * todo o lado.
 */
object KickerRegra {

    /** Tamanho, em sp. Pequeno de propósito: 10 sp é o mínimo legível. */
    const val TAMANHO_SP = 10

    /** Distância entre letras. Em maiúsculas pequenas, o texto junta-se. */
    const val ESPACO_ENTRE_LETRAS_SP = 0.6f

    /**
     * Os kickers são maiúsculos **no texto**, não por `textAllCaps`.
     *
     * `textAllCaps` deixa o `contentDescription` e a leitura por voz a dizer
     * «Pipeline» em maiúsculas letra a letra em alguns leitores de ecrã. Fazer
     * `uppercase()` no valor é previsível em qualquer versão do Android e não
     * depende de atributos de estilo.
     */
    fun texto(cru: String): String = cru.trim().uppercase()
}

/**
 * Etiqueta pequena, maiúscula, de baixa ênfase — a legenda de um bloco.
 *
 * Usa-se acima do conteúdo, nunca ao lado: ao lado compete com o valor, e o
 * olho lê primeiro o que devia ler depois.
 */
@Composable
fun Kicker(
    texto: String,
    modifier: Modifier = Modifier,
) {
    Text(
        text = KickerRegra.texto(texto),
        modifier = modifier.padding(vertical = 2.dp),
        color = HoldingsColors.TextMuted,
        fontSize = KickerRegra.TAMANHO_SP.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = KickerRegra.ESPACO_ENTRE_LETRAS_SP.sp,
    )
}
