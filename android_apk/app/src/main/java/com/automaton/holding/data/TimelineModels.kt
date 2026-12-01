package com.automaton.holding.data

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement

// ==========================================================================
// Modelos da timeline — espelham `GET /api/timeline/current`.
//
// Regra que já vale para o resto do ficheiro ApiService: tudo com valor por
// omissão e `ignoreUnknownKeys`, para o backend poder evoluir sem quebrar
// APKs instalados. Um campo novo no servidor não pode ser um crash no
// telemóvel.
// ==========================================================================

@Serializable
data class Phase(
    val id: String = "",
    val nome: String = "",
    val agente: String = "",
    val icone: String = "•",
    val cor: String = "#94A3B8",
    /** running | done | failed | waiting */
    val status: String = "waiting",
    val progress: Int = 0,
    val eventos: Int = 0,
    /**
     * Caminho do PDF/MP4 gerado nesta fase, ou "" se não houve nenhum.
     *
     * A sub-aba Timeline só mostra «[Ver PDF/MP4]» quando isto vem
     * preenchido. Um botão que não abre nada é pior do que nenhum botão —
     * o utilizador carrega, não acontece nada, e conclui que a app está
     * avariada em vez de concluir que ainda não há ficheiro.
     */
    @SerialName("artifact_path") val artifactPath: String = "",
    @SerialName("artifact_kind") val artifactKind: String = "",
) {
    val concluida: Boolean get() = status == "done"
    val aCorrer: Boolean get() = status == "running"
    val falhou: Boolean get() = status == "failed"

    /** Há ficheiro para abrir? */
    val temArtefacto: Boolean get() = artifactPath.isNotBlank()

    /** Etiqueta do botão: «Ver PDF» ou «Ver vídeo», conforme o tipo. */
    val etiquetaArtefacto: String
        get() = when {
            !temArtefacto -> ""
            artifactKind == "pdf" || artifactPath.endsWith(".pdf", ignoreCase = true) -> "Ver PDF"
            // .mov e .webm contam como vídeo: o backend aceita-os em
            // `artifact_kind`, e a extensão é só a rede de segurança para um
            // backend antigo que não mande o tipo. O teste apanhou a
            // diferença entre Kotlin e Python aqui — no Python a lista era
            // maior, e uma lista mais curta no APK dava «Ver ficheiro» para
            // um vídeo.
            artifactKind == "video" ||
                artifactPath.endsWith(".mp4", ignoreCase = true) ||
                artifactPath.endsWith(".mov", ignoreCase = true) ||
                artifactPath.endsWith(".webm", ignoreCase = true) -> "Ver vídeo"
            else -> "Ver ficheiro"
        }
}

@Serializable
data class TimelineEvent(
    @SerialName("mission_id") val missionId: String = "",
    @SerialName("phase_id") val phaseId: String = "",
    val agent: String = "",
    val icon: String = "•",
    val status: String = "done",
    val progress: Int = 0,
    val summary: String = "",
    val detail: String = "",
    val tokens: Int = 0,
    @SerialName("cost_usd") val costUsd: Double = 0.0,
    @SerialName("duration_ms") val durationMs: Int = 0,
    val timestamp: String = "",
    val sequence: Int = 0,
    @SerialName("artifact_path") val artifactPath: String = "",
    @SerialName("artifact_kind") val artifactKind: String = "",
) {
    val temArtefacto: Boolean get() = artifactPath.isNotBlank()

    /** Identidade estável para a `LazyColumn` não recriar tudo a cada evento. */
    val chave: String get() = "$phaseId-$sequence-$timestamp"
}

@Serializable
data class Mission(
    @SerialName("mission_id") val missionId: String = "",
    val titulo: String = "Sem missão em curso",
    @SerialName("comecou_em") val comecouEm: String = "",
    @SerialName("actualizado_em") val actualizadoEm: String = "",
    val activa: Boolean = false,
    val progresso: Int = 0,
    val fases: List<Phase> = emptyList(),
    val eventos: List<TimelineEvent> = emptyList(),
    @SerialName("tokens_total") val tokensTotal: Int = 0,
    @SerialName("custo_total_usd") val custoTotalUsd: Double = 0.0,
    @SerialName("ultima_sequence") val ultimaSequence: Int = 0,
) {
    val vazia: Boolean get() = eventos.isEmpty() && fases.all { it.eventos == 0 }
}

/** Mensagem do `/ws/timeline`. Pode ser snapshot, evento ou heartbeat. */
@Serializable
data class TimelineMessage(
    val type: String = "",
    val payload: JsonElement? = null,
    val fases: List<Phase> = emptyList(),
    val progresso: Int = 0,
)

/** Resposta leve de `GET /api/timeline/fases`. */
@Serializable
data class TimelinePhasesResponse(
    @SerialName("mission_id") val missionId: String = "",
    val progresso: Int = 0,
    val fases: List<Phase> = emptyList(),
)
