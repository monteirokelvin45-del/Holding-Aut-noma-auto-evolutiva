package com.automaton.holding.ui.components

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.automaton.holding.data.Phase
import com.automaton.holding.ui.theme.HoldingsColors

/**
 * Círculo do agente: cor da fase, emoji, e anel pulsante se estiver a correr.
 *
 * A pulsação usa `rememberInfiniteTransition`, que o Compose compõe no mesmo
 * quadro do resto do ecrã — não é um `Animator` a acordar a CPU. Mesmo assim
 * só existe no card que está a correr: se seis animassem ao mesmo tempo, a
 * bateria notava.
 */
@Composable
fun AgentAvatar(
    fase: Phase,
    modifier: Modifier = Modifier,
    tamanho: Dp = 38.dp,
) {
    val cor = corDaFase(fase.cor)
    val aCorrer = fase.aCorrer
    val desvanecer = if (aCorrer) {
        val transicao = rememberInfiniteTransition(label = "pulso-${fase.id}")
        val valor by transicao.animateFloat(
            initialValue = 0.3f,
            targetValue = 1.0f,
            animationSpec = infiniteRepeatable(
                animation = tween(durationMillis = 1100),
                repeatMode = RepeatMode.Reverse,
            ),
            label = "alpha-${fase.id}",
        )
        valor
    } else {
        1f
    }

    Box(
        modifier = modifier
            .size(tamanho)
            .alpha(if (aCorrer) desvanecer else 1f)
            .background(cor.copy(alpha = 0.16f), CircleShape)
            .border(1.5.dp, cor.copy(alpha = if (aCorrer) 0.9f else 0.35f), CircleShape),
        contentAlignment = Alignment.Center,
    ) {
        Text(text = fase.icone, fontSize = (tamanho.value * 0.45f).sp)
    }
}

/** `#RRGGBB` do backend para [Color]. Cor inválida não pode rebentar a lista. */
fun corDaFase(hex: String): Color {
    val limpo = hex.removePrefix("#")
    if (limpo.length != 6) return HoldingsColors.TextMuted
    val valor = limpo.toLongOrNull(16) ?: return HoldingsColors.TextMuted
    return Color(0xFF000000 or valor)
}
