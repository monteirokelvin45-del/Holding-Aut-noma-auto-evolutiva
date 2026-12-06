package com.automaton.holding.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.automaton.holding.ui.theme.HoldingsColors

/**
 * Cartão do servidor dedicado.
 *
 * ## Porque existe
 *
 * O painel dizia se o backend respondia — sim ou não. Não dizia *o que* estava
 * a acontecer lá dentro: se a fila estava a crescer, se a réplica do estado
 * estava a falhar, se o processo ia morrer por falta de memória. Sem isso, um
 * «não responde» obriga a abrir o GitHub e ler registos de CI no telemóvel.
 *
 * ## Registar o que não se sabe
 *
 * Todos os campos são `String?`. `null` desenha-se como «—», nunca como `0`.
 * Um servidor sem `/proc/meminfo` não tem «0 MB de RAM»: não tem a RAM medida, e
 * essas duas coisas são diferentes. O mesmo vale para a fila, para o uptime e
 * para a réplica.
 *
 * @param semaforo `"verde"`, `"amarelo"`, `"vermelho"` ou `null` se não se sabe.
 * @param problemas Lista curta do que está mal. Vazia = nada a assinalar.
 * @param aviso Frase do servidor sobre o que ele *não* promete.
 */
@Composable
fun DedicatedServerCard(
    semaforo: String?,
    uptimeTexto: String?,
    ramTexto: String?,
    filaTexto: String?,
    replicacaoTexto: String?,
    problemas: List<String> = emptyList(),
    aviso: String? = null,
    modifier: Modifier = Modifier,
) {
    val cor = when (semaforo?.lowercase()) {
        "verde" -> HoldingsColors.Success
        "amarelo" -> HoldingsColors.Warning
        "vermelho" -> HoldingsColors.Danger
        // Sem leitura não há cor: cinza é «não sei», não «está mal».
        else -> HoldingsColors.TextMuted
    }

    Surface(
        modifier = modifier.fillMaxWidth(),
        shape = RoundedCornerShape(16.dp),
        color = HoldingsColors.Surface,
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Spacer(
                    modifier = Modifier
                        .size(10.dp)
                        .background(cor, CircleShape)
                )
                Spacer(modifier = Modifier.size(8.dp))
                Text(
                    text = "SERVIDOR DEDICADO",
                    color = HoldingsColors.TextMuted,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.SemiBold,
                    letterSpacing = 1.2.sp,
                )
            }

            Spacer(modifier = Modifier.height(12.dp))

            LinhaServidor("Em funcionamento", uptimeTexto)
            LinhaServidor("Memória", ramTexto)
            LinhaServidor("Fila de trabalho", filaTexto)
            LinhaServidor("Réplica do estado", replicacaoTexto)

            if (problemas.isNotEmpty()) {
                Spacer(modifier = Modifier.height(10.dp))
                Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    problemas.take(3).forEach { problema ->
                        Text(
                            text = "· $problema",
                            color = HoldingsColors.Warning,
                            fontSize = 11.sp,
                        )
                    }
                }
            }

            if (!aviso.isNullOrBlank()) {
                Spacer(modifier = Modifier.height(10.dp))
                Text(
                    text = aviso,
                    color = HoldingsColors.TextMuted,
                    fontSize = 10.sp,
                    lineHeight = 14.sp,
                )
            }
        }
    }
}

/**
 * Uma linha etiqueta/valor. `null` ou vazio desenha «—».
 *
 * A regra do traço é a mesma do resto do painel: um campo sem leitura não pode
 * aparecer como zero, porque zero é um valor legítimo e o utilizador não tem
 * como distinguir os dois.
 */
@Composable
private fun LinhaServidor(etiqueta: String, valor: String?) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 3.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = etiqueta,
            color = HoldingsColors.TextMuted,
            fontSize = 12.sp,
        )
        Text(
            text = valor?.takeIf { it.isNotBlank() } ?: "—",
            color = if (valor.isNullOrBlank()) HoldingsColors.TextMuted else HoldingsColors.TextPrimary,
            fontSize = 12.sp,
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.Medium,
        )
    }
}

/**
 * Formata segundos de uptime em texto legível, ou `null` se não se sabe.
 *
 * Devolve `null` em vez de "0 s" quando o valor é negativo ou ausente: um
 * servidor que arrancou agora e um servidor que não reporta uptime não são a
 * mesma coisa.
 */
fun formatarUptime(segundos: Double?): String? {
    if (segundos == null || segundos < 0) return null
    val total = segundos.toLong()
    val dias = total / 86_400
    val horas = (total % 86_400) / 3_600
    val minutos = (total % 3_600) / 60
    return when {
        dias > 0 -> "${dias}d ${horas}h"
        horas > 0 -> "${horas}h ${minutos}m"
        else -> "${minutos}m"
    }
}

/**
 * Formata memória em MB para o cartão.
 *
 * `null` quando não há medição. `totalMb <= 0` também é `null`: um total de
 * zero bytes é impossível num sistema que está a correr isto, logo é leitura
 * falhada disfarçada de número.
 */
fun formatarRam(livreMb: Double?, totalMb: Double?): String? {
    if (livreMb == null || totalMb == null || totalMb <= 0.0) return null
    val usada = totalMb - livreMb
    val percentagem = (usada / totalMb * 100).toInt().coerceIn(0, 100)
    return "${usada.toInt()}/${totalMb.toInt()} MB · $percentagem%"
}
