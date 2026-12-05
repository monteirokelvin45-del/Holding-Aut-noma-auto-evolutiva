package com.automaton.holding.ui.screens

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.automaton.holding.data.Mission
import com.automaton.holding.data.Phase
import com.automaton.holding.ui.components.PhaseStepper
import com.automaton.holding.ui.components.TimelineCard
import com.automaton.holding.ui.components.corDaFase
import com.automaton.holding.ui.theme.HoldingsColors

/**
 * A sub-aba ✨ Timeline da aba «Ao Vivo».
 *
 * Ordem visual: missão → onde está (stepper) → o que já aconteceu, do mais
 * antigo para o mais recente, com auto-scroll para o que está a correr.
 *
 * O auto-scroll só acontece se o utilizador não tiver mexido na lista nos
 * últimos segundos: puxar a lista debaixo do dedo de quem está a ler é pior
 * do que não fazer scroll nenhum.
 */
@Composable
fun AgentsTimelineScreen(
    missao: Mission,
    ligado: Boolean,
    erro: String?,
    expandido: String?,
    onExpandir: (String) -> Unit,
    onRefresh: () -> Unit,
    modifier: Modifier = Modifier,
    /** URL do backend já descoberto, para compor o link do artefacto. */
    baseUrl: String = "",
) {
    val contexto = LocalContext.current
    val estadoLista = rememberLazyListState()
    var utilizadorMexeu by remember { mutableStateOf(false) }

    val indiceActivo = remember(missao.eventos) {
        missao.eventos.indexOfLast { it.status == "running" }
    }

    LaunchedEffect(indiceActivo, utilizadorMexeu) {
        if (indiceActivo >= 0 && !utilizadorMexeu) {
            estadoLista.animateScrollToItem(indiceActivo.coerceAtLeast(0))
        }
    }

    // Se o utilizador mexer, respeitamos durante 8 s, depois voltamos a seguir.
    LaunchedEffect(estadoLista.isScrollInProgress) {
        if (estadoLista.isScrollInProgress) {
            utilizadorMexeu = true
            kotlinx.coroutines.delay(8000)
            utilizadorMexeu = false
        }
    }

    Column(
        modifier = modifier
            .fillMaxSize()
            .background(HoldingsColors.Background),
    ) {
        // ---------------------------------------------------- cabeçalho
        Column(modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = missao.titulo,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Bold,
                        color = HoldingsColors.TextPrimary,
                        maxLines = 2,
                    )
                    Text(
                        text = if (ligado) "● em directo" else "○ offline (cache)",
                        fontSize = 10.sp,
                        color = if (ligado) HoldingsColors.Success else HoldingsColors.Warning,
                    )
                }
                TextButton(onClick = onRefresh) {
                    Text("↻", fontSize = 18.sp, color = HoldingsColors.Accent)
                }
            }

            Spacer(Modifier.height(10.dp))

            if (missao.fases.isNotEmpty()) {
                PhaseStepper(
                    fases = missao.fases,
                    progresso = missao.progresso,
                    onAbrirArtefacto = { fase ->
                        // O link leva o caminho que o backend deu, codificado:
                        // o nome de um PDF pode ter espaços ou acentos.
                        val link = baseUrl.trimEnd('/') +
                            "/api/artifact?path=" +
                            Uri.encode(fase.artifactPath)
                        contexto.startActivity(
                            Intent(Intent.ACTION_VIEW, Uri.parse(link)).apply {
                                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            },
                        )
                    },
                )
            }

            Spacer(Modifier.height(10.dp))

            // chips de totais
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Chip("⏱️", "${missao.eventos.size} marcos")
                Chip("🪙", "${missao.tokensTotal}")
                Chip("💲", String.format("%.3f", missao.custoTotalUsd))
            }

            erro?.let {
                Spacer(Modifier.height(6.dp))
                Text(
                    text = it,
                    fontSize = 10.sp,
                    color = HoldingsColors.Danger,
                    maxLines = 2,
                )
            }
        }

        // ---------------------------------------------------- lista
        if (missao.vazia) {
            EmptyTimeline(onRefresh = onRefresh, modifier = Modifier.weight(1f))
            return@Column
        }

        val porFase: Map<String, Phase> = remember(missao.fases) {
            missao.fases.associateBy { it.id }
        }

        Box(modifier = Modifier.weight(1f)) {
            LazyColumn(
                state = estadoLista,
                modifier = Modifier.fillMaxSize(),
                contentPadding = androidx.compose.foundation.layout.PaddingValues(
                    start = 16.dp, end = 16.dp, top = 4.dp, bottom = 80.dp
                ),
            ) {
                itemsIndexed(
                    items = missao.eventos,
                    key = { _, evento -> evento.chave },
                ) { indice, evento ->
                    TimelineCard(
                        evento = evento,
                        fase = porFase[evento.phaseId],
                        expandido = expandido == evento.chave,
                        comLinhaAcima = indice > 0,
                        comLinhaAbaixo = indice < missao.eventos.lastIndex,
                        onTocar = { onExpandir(evento.chave) },
                    )
                }
            }

            // ------------------------------------------------- botão «Ir para actual»
            if (indiceActivo >= 0) {
                Surface(
                    color = HoldingsColors.Accent,
                    shape = RoundedCornerShape(20.dp),
                    modifier = Modifier
                        .align(Alignment.BottomCenter)
                        .padding(bottom = 16.dp)
                        .clickable(onClick = onRefresh),
                ) {
                    Text(
                        text = "⬇ Ir para actual",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = HoldingsColors.Background,
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
                    )
                }
            }
        }
    }
}

@Composable
private fun Chip(icone: String, valor: String) {
    Surface(
        color = HoldingsColors.SurfaceVariant,
        shape = RoundedCornerShape(10.dp),
    ) {
        Text(
            text = "$icone $valor",
            fontSize = 10.sp,
            color = HoldingsColors.TextMuted,
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
        )
    }
}

@Composable
private fun EmptyTimeline(onRefresh: () -> Unit, modifier: Modifier = Modifier) {
    Column(
        modifier = modifier
            .fillMaxWidth()
            .padding(32.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Text(text = "🤖", fontSize = 44.sp)
        Spacer(Modifier.height(14.dp))
        Text(
            text = "Nenhuma missão ainda.\nO Scout está a dormir...",
            fontSize = 14.sp,
            color = HoldingsColors.TextMuted,
            textAlign = TextAlign.Center,
            lineHeight = 20.sp,
        )
        Spacer(Modifier.height(18.dp))
        Surface(
            color = HoldingsColors.Accent.copy(alpha = 0.15f),
            shape = RoundedCornerShape(12.dp),
            modifier = Modifier.clickable(onClick = onRefresh),
        ) {
            Text(
                text = "↻ Actualizar",
                fontSize = 12.sp,
                color = HoldingsColors.Accent,
                modifier = Modifier.padding(horizontal = 18.dp, vertical = 9.dp),
            )
        }
    }
}
