package com.automaton.holding.ui.components

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.automaton.holding.data.Phase
import com.automaton.holding.data.TimelineEvent
import com.automaton.holding.ui.theme.HoldingsColors

/**
 * Um marco da missão. Toca para expandir e ver o detalhe.
 *
 * O `detail` é monoespaçado de propósito: muitas vezes é um traceback ou um
 * JSON, e alinhamento ajuda mais do que tipografia bonita.
 */
@Composable
fun TimelineCard(
    evento: TimelineEvent,
    fase: Phase?,
    expandido: Boolean,
    comLinhaAcima: Boolean,
    comLinhaAbaixo: Boolean,
    onTocar: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val cor = corDaFase(fase?.cor ?: "#94A3B8")
    Row(modifier = modifier.fillMaxWidth()) {
        // ---- coluna da linha vertical + bolinha
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            modifier = Modifier.width(34.dp),
        ) {
            Box(
                modifier = Modifier
                    .width(2.dp)
                    .height(18.dp)
                    .background(
                        if (comLinhaAcima) cor.copy(alpha = 0.3f) else Color.Transparent
                    ),
            )
            BolinhaEstado(status = evento.status, cor = cor)
            Box(
                modifier = Modifier
                    .width(2.dp)
                    .height(if (expandido) 0.dp else 26.dp)
                    .background(
                        if (comLinhaAbaixo) cor.copy(alpha = 0.3f) else Color.Transparent
                    ),
            )
        }

        // ---- card
        Surface(
            color = HoldingsColors.Surface,
            shape = RoundedCornerShape(16.dp),
            shadowElevation = 2.dp,
            modifier = Modifier
                .weight(1f)
                .padding(bottom = 10.dp)
                .clickable { onTocar() },
        ) {
            Column(modifier = Modifier.padding(14.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (fase != null) {
                        AgentAvatar(fase = fase, tamanho = 30.dp)
                        Spacer(Modifier.width(10.dp))
                    }
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = evento.summary.ifBlank { "(sem descrição)" },
                            fontSize = 13.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = HoldingsColors.TextPrimary,
                            maxLines = if (expandido) 6 else 2,
                        )
                        Text(
                            text = "${evento.agent} · ${evento.timestamp.take(19).replace('T', ' ')}",
                            fontSize = 10.sp,
                            color = HoldingsColors.TextMuted,
                            maxLines = 1,
                        )
                    }
                    Text(
                        text = if (evento.status == "failed") "✕" else if (evento.status == "running") "…" else "✓",
                        fontSize = 15.sp,
                        color = when (evento.status) {
                            "failed" -> HoldingsColors.Danger
                            "running" -> HoldingsColors.Warning
                            else -> HoldingsColors.Success
                        },
                    )
                }

                AnimatedVisibility(
                    visible = expandido,
                    enter = fadeIn() + expandVertically(),
                    exit = fadeOut() + shrinkVertically(),
                ) {
                    Column(modifier = Modifier.padding(top = 10.dp)) {
                        if (evento.detail.isNotBlank()) {
                            Surface(
                                color = HoldingsColors.SurfaceVariant,
                                shape = RoundedCornerShape(8.dp),
                                modifier = Modifier.fillMaxWidth(),
                            ) {
                                Text(
                                    text = evento.detail,
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 11.sp,
                                    color = HoldingsColors.TextMuted,
                                    modifier = Modifier.padding(10.dp),
                                )
                            }
                            Spacer(Modifier.height(8.dp))
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                            Metrica("⏱️", "${evento.durationMs} ms")
                            Metrica("🪙", "${evento.tokens}")
                            Metrica("💲", String.format("%.4f", evento.costUsd))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun Metrica(icone: String, valor: String) {
    Text(
        text = "$icone $valor",
        fontSize = 10.sp,
        color = HoldingsColors.TextMuted,
    )
}

/** Bolinha do estado; pulsa só quando está a correr. */
@Composable
private fun BolinhaEstado(status: String, cor: Color) {
    val aCorrer = status == "running"
    val alfa = if (aCorrer) {
        val transicao = rememberInfiniteTransition(label = "card-bolinha")
        val valor by transicao.animateFloat(
            initialValue = 0.3f,
            targetValue = 1f,
            animationSpec = infiniteRepeatable(
                animation = tween(1100),
                repeatMode = RepeatMode.Reverse,
            ),
            label = "card-bolinha-alpha",
        )
        valor
    } else {
        1f
    }
    val corFinal = when (status) {
        "failed" -> HoldingsColors.Danger
        "running" -> HoldingsColors.Warning
        "waiting" -> HoldingsColors.TextMuted
        else -> cor
    }
    Box(
        modifier = Modifier
            .size(12.dp)
            .alpha(alfa)
            .background(corFinal, CircleShape),
    )
}
