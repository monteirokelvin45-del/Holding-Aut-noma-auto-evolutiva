package com.automaton.holding.ui.components

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.automaton.holding.data.Phase
import com.automaton.holding.ui.theme.HoldingsColors

/**
 * Seis bolinhas no topo: onde está a missão, e quanto falta.
 *
 * A linha entre bolinhas enche proporcionalmente ao progresso global. É a
 * única coisa animada no ecrã além do pulso do card que corre — de propósito.
 */
@Composable
fun PhaseStepper(
    fases: List<Phase>,
    progresso: Int,
    modifier: Modifier = Modifier,
    /**
     * Abre o PDF/MP4 de uma fase. Recebe o caminho que veio do backend.
     *
     * É um parâmetro e não uma chamada directa aqui dentro: o componente
     * não deve saber se o ficheiro se abre no browser, num `Intent` ou num
     * leitor interno. Assim também se testa sem Android.
     */
    onAbrirArtefacto: ((fase: Phase) -> Unit)? = null,
) {
    if (fases.isEmpty()) return

    Column(modifier = modifier.fillMaxWidth()) {
        // ---- bolinhas + linha
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.Top,
        ) {
            fases.forEachIndexed { indice, fase ->
                val cor = corDaFase(fase.cor)
                val activa = fase.aCorrer
                val feita = fase.concluida

                Box(
                    modifier = Modifier.weight(1f),
                    contentAlignment = Alignment.TopCenter,
                ) {
                    // A linha que liga à bolinha seguinte, desenhada atrás.
                    if (indice < fases.lastIndex) {
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(start = 18.dp)
                                .height(2.dp)
                                .align(Alignment.TopStart)
                                .background(
                                    if (feita) cor.copy(alpha = 0.55f)
                                    else HoldingsColors.Border
                                ),
                        )
                    }
                    Bolinha(
                        cor = cor,
                        feita = feita,
                        activa = activa,
                        falhou = fase.falhou,
                        icone = fase.icone,
                    )
                }
            }
        }

        // ---- nomes por baixo
        Row(modifier = Modifier.fillMaxWidth()) {
            fases.forEach { fase ->
                Text(
                    text = fase.nome,
                    fontSize = 9.sp,
                    maxLines = 1,
                    color = when {
                        fase.aCorrer -> corDaFase(fase.cor)
                        fase.concluida -> HoldingsColors.TextMuted
                        fase.falhou -> HoldingsColors.Danger
                        else -> HoldingsColors.TextMuted.copy(alpha = 0.5f)
                    },
                    fontWeight = if (fase.aCorrer) FontWeight.Bold else FontWeight.Normal,
                    modifier = Modifier.weight(1f),
                    textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                )
            }
        }

        // ---- barra de progresso global
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .padding(top = 8.dp)
                .height(4.dp)
                .clip(RoundedCornerShape(2.dp))
                .background(HoldingsColors.Border),
        ) {
            Box(
                modifier = Modifier
                    .fillMaxWidth((progresso.coerceIn(0, 100)) / 100f)
                    .height(4.dp)
                    .clip(RoundedCornerShape(2.dp))
                    .background(HoldingsColors.Accent),
            )
        }

        // ---- «[Ver PDF/MP4]» por fase que produziu ficheiro
        //
        // Só aparece quando `artifactPath` vem preenchido. Não pomos o botão
        // sempre visível e desactivado: o utilizador que carrega num botão
        // morto conclui que a app está avariada; sem botão, conclui (bem)
        // que ainda não há ficheiro.
        val comArtefacto = fases.filter { it.temArtefacto }
        if (comArtefacto.isNotEmpty() && onAbrirArtefacto != null) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                comArtefacto.forEach { fase ->
                    TextButton(
                        onClick = { onAbrirArtefacto.invoke(fase) },
                        modifier = Modifier.height(28.dp),
                        contentPadding = androidx.compose.foundation.layout.PaddingValues(
                            horizontal = 6.dp,
                        ),
                    ) {
                        Text(
                            text = "📄 ${fase.etiquetaArtefacto}",
                            fontSize = 10.sp,
                            color = HoldingsColors.Accent,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun Bolinha(
    cor: androidx.compose.ui.graphics.Color,
    feita: Boolean,
    activa: Boolean,
    falhou: Boolean,
    icone: String,
) {
    val alfa = if (activa) {
        val transicao = rememberInfiniteTransition(label = "stepper")
        val valor by transicao.animateFloat(
            initialValue = 0.35f,
            targetValue = 1f,
            animationSpec = infiniteRepeatable(
                animation = tween(900),
                repeatMode = RepeatMode.Reverse,
            ),
            label = "stepper-alpha",
        )
        valor
    } else {
        1f
    }

    val corFinal = when {
        falhou -> HoldingsColors.Danger
        feita || activa -> cor
        else -> HoldingsColors.Border
    }

    Box(
        modifier = Modifier
            .size(26.dp)
            .alpha(alfa)
            .background(corFinal.copy(alpha = if (feita) 0.9f else 0.18f), CircleShape)
            .border(1.5.dp, corFinal.copy(alpha = 0.8f), CircleShape),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text = if (feita) "✓" else icone,
            fontSize = 11.sp,
            color = if (feita) HoldingsColors.Background else HoldingsColors.TextPrimary,
        )
    }
}
