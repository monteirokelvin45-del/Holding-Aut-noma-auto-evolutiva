package com.automaton.holding.widgeta

import com.automaton.holding.data.SystemStatusResponse
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * As linhas de texto que o widget mostra — calculadas sem Android nenhum.
 *
 * Porquê uma classe separada: o Glance não corre na JVM (é Compose sobre
 * RemoteViews), por isso um widget escrito directamente em `@Composable` não
 * tem como ser testado fora de um telefone. Aqui fica tudo o que pode estar
 * errado — formatação de dinheiro, estado do kill switch, idade dos dados,
 * o que fazer com um estado vazio — e o Glance limita-se a desenhar o
 * resultado. Os testes cobrem este ficheiro; a compilação cobre o resto.
 *
 * Regra que vem de cima e não é negociável: **um número que não veio do
 * backend não se mostra**. Sem estado, os valores não são 0.00 — são «—»,
 * porque `0.00` leria como «tens zero dólares» quando a verdade é «ainda não
 * sei». No widget isso é ainda mais grave: é a única coisa que o utilizador
 * vê sem abrir a app.
 */
data class LinhasDoWidget(
    /** Rótulo do saldo (o valor que o dono pode levantar). */
    val rotuloSaldo: String,
    /** Valor já formatado, com «—» quando não há dados. */
    val saldo: String,
    /** Total de activos, para contexto. */
    val patrimonio: String,
    /** «Fase 2 · Comprovado» */
    val fase: String,
    /** «3 aprov. pendentes · US$ 12.40» ou «nada à espera» */
    val aprovacoes: String,
    /** Texto e cor do selo do kill switch. */
    val selo: String,
    val seloPerigo: Boolean,
    /** «ligado há 12 s» / «sem ligação desde 09:41» / «nunca ligou» */
    val rodape: String,
    /** Falso quando não há dados: os botões ficam desactivados. */
    val temDados: Boolean,
    val congelado: Boolean,
) {
    companion object {

        /** Sem estado nenhum: nunca ligou ao backend. */
        fun vazio(): LinhasDoWidget = LinhasDoWidget(
            rotuloSaldo = "Sem ligação",
            saldo = "—",
            patrimonio = "—",
            fase = "—",
            aprovacoes = "—",
            selo = "SEM DADOS",
            seloPerigo = false,
            rodape = "nunca ligou ao servidor",
            temDados = false,
            congelado = false,
        )

        /**
         * Traduz o `/system/status` em linhas.
         *
         * @param estado o que o backend devolveu (`null` = falhou a chamada)
         * @param agoraMs relógio do telefone, injectado para o teste poder fixar
         * @param ultimoSucessoMs quando é que uma chamada correu bem pela última vez
         */
        fun de(
            estado: SystemStatusResponse?,
            agoraMs: Long,
            ultimoSucessoMs: Long?,
        ): LinhasDoWidget {
            if (estado == null) {
                val base = vazio()
                return base.copy(
                    rodape = quando(ultimoSucessoMs, agoraMs)?.let { "sem ligação — últimos dados $it" }
                        ?: "nunca ligou ao servidor",
                )
            }

            val t = estado.treasury
            val saldo = t.balancesUsd.owner
            val kill = estado.killSwitch

            return LinhasDoWidget(
                rotuloSaldo = if (kill.engaged) "Congelado" else "Disponível",
                saldo = usd(saldo),
                patrimonio = usd(t.totalAssetsUsd),
                fase = "Fase ${t.phase}" + if (t.phaseName.isNotBlank()) " · ${t.phaseName}" else "",
                aprovacoes = aprovacoes(estado),
                selo = if (kill.engaged) "CONGELADO" else "LIVRE",
                seloPerigo = kill.engaged,
                rodape = quando(ultimoSucessoMs, agoraMs)?.let { "ligado há $it" } ?: "ligado agora",
                temDados = true,
                congelado = kill.engaged,
            )
        }

        /**
         * Dinheiro em USD com 2 casas — excepto que o widget não mente sobre
         * valores pequenos: 0.004 USD aparece como «<0.01», não como «0.00»,
         * porque «0.00» sugere um cofre vazio.
         */
        fun usd(valor: Double): String {
            if (valor.isNaN() || valor.isInfinite()) return "—"
            if (valor != 0.0 && abs(valor) < 0.005) {
                return if (valor > 0) "<US$ 0.01" else ">−US$ 0.01"
            }
            return "US$ " + String.format(Locale.US, "%,.2f", valor)
        }

        private fun aprovacoes(estado: SystemStatusResponse): String {
            val a = estado.approvals
            if (a.pending <= 0) return "nada à espera"
            val critico = if (a.critical > 0) " (${a.critical} críticas)" else ""
            val dinheiro = if (a.pendingUsd > 0) " · ${usd(a.pendingUsd)}" else ""
            return "${a.pending} à espera$critico$dinheiro"
        }

        /**
         * Diferença entre dois instantes, em texto curto.
         *
         * Devolve `null` quando não há instante de referência — quem chama
         * decide a frase, porque «ligado há null» não é português.
         */
        fun quando(desdeMs: Long?, agoraMs: Long): String? {
            if (desdeMs == null) return null
            val seg = ((agoraMs - desdeMs) / 1000).coerceAtLeast(0)
            return when {
                seg < 60 -> "$seg s"
                seg < 3600 -> "${seg / 60} min"
                seg < 86_400 -> "${seg / 3600} h"
                else -> "${seg / 86_400} d"
            }
        }

        /**
         * A hora a que os dados foram obtidos, no fuso do telefone.
         *
         * Existe para o rodapé poder dizer *quando* ficou velho. Não se usa
         * `java.time` porque o `minSdk` é 26 — aí já existe, mas o resto do
         * ficheiro é testado em JVM e o `SimpleDateFormat` é o que o
         * `TimelineModels` já usa; misturar os dois seria pior.
         */
        fun hora(ms: Long, fuso: TimeZone = TimeZone.getDefault()): String =
            SimpleDateFormat("HH:mm", Locale.getDefault()).apply {
                timeZone = fuso
            }.format(Date(ms))

        /**
         * Quanto do caminho para a fase seguinte já está feito [0..1].
         *
         * Serve para a barra fina debaixo do saldo. `null` quando o limiar é
         * zero ou inválido: uma barra a 100% por divisão por zero seria uma
         * mentira visual.
         */
        fun progresso(ativosUsd: Double, limiarUsd: Double): Float? {
            if (limiarUsd <= 0.0) return null
            if (ativosUsd <= 0.0) return 0f
            val fracao = ativosUsd / limiarUsd
            // Arredonda a 2 casas para o teste não depender de float exótico.
            return ((fracao * 100).roundToInt() / 100.0).toFloat().coerceIn(0f, 1f)
        }
    }
}
