package com.automaton.holding.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowBack
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.automaton.holding.BuildConfig
import com.automaton.holding.ui.components.Kicker
import com.automaton.holding.ui.theme.HoldingsColors

/**
 * Configurações da app, com a ligação manual escondida em «Avançado».
 *
 * ## Porquê este ecrã existe (Fase 3 do blueprint)
 *
 * O ecrã «Ligar ao backend» era a primeira coisa que se via numa instalação
 * nova: pedia um endereço a quem não tinha como o saber. Foi resolvido em
 * parte — a app passou a **descobrir** o endereço em vez de o pedir — mas o
 * diálogo continuava a abrir sozinho quando a descoberta falhava, e o ícone
 * de ligação na barra reabria-o. Ou seja: o ecrã não desapareceu, só passou a
 * aparecer no pior momento (sem rede, servidor em baixo).
 *
 * Aqui a regra é outra:
 *  - a app **nunca** pergunta um endereço para arrancar;
 *  - o endereço vem do build e do histórico de endereços que já funcionaram;
 *  - quem quiser mudar alguma coisa vai a Configurações → Avançado.
 *
 * «Avançado» está fechado por omissão e fechado não pede nada a ninguém: quem
 * nunca o abrir nunca vê um campo de texto.
 */
@Composable
fun SettingsScreen(
    endpointAtual: String,
    ligado: Boolean?,
    origemDescoberta: String?,
    versao: String,
    tokenDoBuild: String,
    onVoltar: () -> Unit,
    onAbrirLigacaoManual: () -> Unit,
    onDescobrir: () -> Unit,
    aDescobrir: Boolean,
) {
    var avancadoAberto by remember { mutableStateOf(false) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(HoldingsColors.Background)
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onVoltar) {
                Icon(
                    Icons.Filled.ArrowBack,
                    contentDescription = "Voltar",
                    tint = HoldingsColors.TextPrimary,
                )
            }
            Text(
                "Configurações",
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
                color = HoldingsColors.TextPrimary,
            )
        }

        // ---------------------------------------------------------- ligação
        Cartao(titulo = "LIGAÇÃO AO SERVIDOR") {
            Linha("Endereço", endpointAtual.ifBlank { "a descobrir…" })
            Linha(
                "Estado",
                when (ligado) {
                    true -> "ligado"
                    false -> "sem resposta"
                    null -> "por testar"
                },
            )
            if (!origemDescoberta.isNullOrBlank()) {
                Linha(
                    "Encontrado por",
                    when (origemDescoberta) {
                        "publicacao" -> "publicação do servidor"
                        "historico" -> "um endereço que já funcionou"
                        "ultimo_bom" -> "o último que funcionou"
                        "build" -> "o que veio no APK"
                        "variante" -> "variante do endereço"
                        else -> origemDescoberta
                    },
                )
            }
            Spacer(Modifier.height(6.dp))
            TextButton(onClick = onDescobrir, enabled = !aDescobrir) {
                Text(
                    if (aDescobrir) "A procurar…" else "Procurar servidor agora",
                    color = HoldingsColors.Accent,
                )
            }
        }

        // ------------------------------------------------------- data/hora
        Cartao(titulo = "APLICAÇÃO") {
            Linha("Versão", versao)
            // Dizer só «token: definido» e nunca o valor: um ecrã que mostra o
            // token transforma um segredo num screenshot.
            Linha(
                "Token",
                if (tokenDoBuild.isBlank()) "não incluído neste APK" else "incluído neste APK",
            )
        }

        // ---------------------------------------------------------- avançado
        Surface(
            color = HoldingsColors.Surface,
            shape = RoundedCornerShape(12.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(Modifier.padding(12.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Box(Modifier.weight(1f)) {
                        Kicker("Avançado")
                    }
                    IconButton(onClick = { avancadoAberto = !avancadoAberto }) {
                        Icon(
                            imageVector = if (avancadoAberto) Icons.Filled.ExpandLess
                            else Icons.Filled.ExpandMore,
                            contentDescription = if (avancadoAberto) "Fechar avançado"
                            else "Abrir avançado",
                            tint = HoldingsColors.TextMuted,
                        )
                    }
                }
                if (avancadoAberto) {
                    Text(
                        "A app encontra o servidor sozinha. Use isto só se pedir um " +
                            "endereço que a descoberta não consegue ler.",
                        style = MaterialTheme.typography.bodySmall,
                        color = HoldingsColors.TextMuted,
                    )
                    Spacer(Modifier.height(8.dp))
                    TextButton(onClick = onAbrirLigacaoManual) {
                        Text("Escrever endereço e token", color = HoldingsColors.Accent)
                    }
                }
            }
        }
    }
}

@Composable
private fun Cartao(titulo: String, conteudo: @Composable () -> Unit) {
    Surface(
        color = HoldingsColors.Surface,
        shape = RoundedCornerShape(12.dp),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(12.dp)) {
            Kicker(titulo)
            Spacer(Modifier.height(8.dp))
            conteudo()
        }
    }
}

@Composable
private fun Linha(rotulo: String, valor: String) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 2.dp),
    ) {
        Text(
            rotulo,
            style = MaterialTheme.typography.bodySmall,
            color = HoldingsColors.TextMuted,
            modifier = Modifier.weight(1f),
        )
        Text(
            valor,
            style = MaterialTheme.typography.bodySmall,
            color = HoldingsColors.TextPrimary,
            modifier = Modifier.weight(1.4f),
        )
    }
}

/** Versão a mostrar: a do build, com o sufixo que diz que é debug. */
fun versaoVisivel(): String =
    "v${BuildConfig.VERSION_NAME}" + if (BuildConfig.DEBUG) " debug" else ""
