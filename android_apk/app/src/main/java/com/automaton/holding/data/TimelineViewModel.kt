package com.automaton.holding.data

import android.content.Context
import android.util.Log
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.plus
import kotlinx.serialization.json.Json
import java.io.File

private const val TAG = "TimelineViewModel"

/**
 * Estado da timeline na app.
 *
 * Estratégia, por ordem de preferência:
 *
 *  1. **Cache em disco** — aparece imediatamente, mesmo no metro sem rede.
 *     Um ecrã vazio é pior do que um ecrã de ontem com a data certa.
 *  2. **WebSocket** `/ws/timeline` — eventos ao vivo, com throttle no servidor.
 *  3. **Polling REST de 3 s** — só quando o WS cai. Duas fontes concorrentes
 *     a escrever o mesmo estado é a receita para saltos na UI.
 *
 * O cache usa um ficheiro em `filesDir` em vez de DataStore: DataStore exige
 * uma dependência e um contexto de corrotina para um único JSON, e o que
 * precisamos é de ler 40 KB no arranque. Se um dia forem várias chaves,
 * DataStore passa a compensar.
 */
class TimelineViewModel(
    private val api: ApiService,
    private val cacheFile: File,
    // Sem valor por omissão: em Kotlin, um default de outra classe no
    // construtor não compila quando o objecto é criado pelo factory.
    private val json: Json,
) : ViewModel() {

    private val _missao = MutableStateFlow(Mission())
    val missao: StateFlow<Mission> = _missao.asStateFlow()

    private val _ligado = MutableStateFlow(false)
    val ligado: StateFlow<Boolean> = _ligado.asStateFlow()

    private val _erro = MutableStateFlow<String?>(null)
    val erro: StateFlow<String?> = _erro.asStateFlow()

    /** Expansível por evento: guardamos a chave, não o objecto inteiro. */
    private val _expandido = MutableStateFlow<String?>(null)
    val expandido: StateFlow<String?> = _expandido.asStateFlow()

    private var jobWs: Job? = null
    private var jobPoll: Job? = null

    /**
     * O `viewModelScope` com uma rede de segurança.
     *
     * Mesma razão que no [com.automaton.holding.ui.HoldingViewModel]: uma
     * excepção não apanhada numa corrotina do `viewModelScope` mata o
     * processo. Aqui o risco era maior, porque o stream reconecta em ciclo —
     * uma falha que só acontece na 2.ª volta aparecia «de vez em quando» e
     * ninguém a ligava ao arranque.
     */
    private val scope = viewModelScope + SupervisorJob() +
        CoroutineExceptionHandler { _, erro ->
            Log.e(TAG, "falha não tratada na timeline", erro)
            _erro.value = "Timeline: ${erro.message ?: "falha inesperada"}"
            _ligado.value = false
        }

    init {
        carregarCache()
    }

    // ------------------------------------------------------------------ cache
    private fun carregarCache() {
        try {
            if (!cacheFile.exists()) return
            val texto = cacheFile.readText()
            if (texto.isBlank()) return
            val guardada = json.decodeFromString(Mission.serializer(), texto)
            // Só aceitamos o cache se for coerente. Um JSON de uma versão
            // anterior pode descodificar sem excepção e estar errado.
            if (guardada.fases.isNotEmpty()) {
                _missao.value = guardada
                Log.i(TAG, "Cache carregado: ${guardada.eventos.size} eventos")
            }
        } catch (e: Exception) {
            Log.w(TAG, "Cache ilegível, a ignorar: ${e.message}")
        }
    }

    private fun gravarCache(missao: Mission) {
        try {
            // Escrita atómica: um kill a meio de um write deixaria o ficheiro
            // truncado e a app abriria vazia para sempre.
            val temporario = File(cacheFile.parentFile, cacheFile.name + ".tmp")
            temporario.writeText(json.encodeToString(Mission.serializer(), missao))
            if (!temporario.renameTo(cacheFile)) {
                cacheFile.writeText(temporario.readText())
                temporario.delete()
            }
        } catch (e: Exception) {
            Log.w(TAG, "Não consegui gravar o cache: ${e.message}")
        }
    }

    // ------------------------------------------------------------------ ciclo
    fun ligar() {
        jobWs?.cancel()
        jobPoll?.cancel()

        jobWs = scope.launch {
            while (isActive) {
                try {
                    api.timelineStream().collect { mensagem ->
                        _ligado.value = true
                        _erro.value = null
                        aplicar(mensagem)
                    }
                    // O fluxo fechou sem excepção: o servidor encerrou.
                    _ligado.value = false
                } catch (e: Exception) {
                    _ligado.value = false
                    // `ApiException` formata-se como «HTTP 0: …», que é ruído
                    // para quem lê o ecrã. Aqui usa-se a mensagem humana.
                    _erro.value = "Sem stream: " + when (e) {
                        is ApiException -> e.payload.ifBlank { "sem endereço configurado" }
                        else -> e.message ?: "ligação perdida"
                    }
                    Log.w(TAG, "WS da timeline caiu: ${e.message}")
                }
                // Polling de recurso enquanto o WS não volta. Barato: a rota
                // /api/timeline/fases devolve só o stepper.
                pollingDeRecurso()
                delay(3000)
            }
        }
    }

    private suspend fun pollingDeRecurso() {
        try {
            val resposta = api.timelineFases()
            val actual = _missao.value
            _missao.value = actual.copy(
                missionId = resposta.missionId.ifBlank { actual.missionId },
                progresso = resposta.progresso,
                fases = resposta.fases.ifEmpty { actual.fases },
            )
            _ligado.value = resposta.fases.isNotEmpty()
        } catch (e: Exception) {
            Log.d(TAG, "Polling de recurso falhou: ${e.message}")
        }
    }

    /** Recarrega tudo por REST — para o botão Refresh e o pull-to-refresh. */
    fun refresh() {
        scope.launch {
            try {
                val completa = api.timelineCurrent()
                _missao.value = completa
                _erro.value = null
                gravarCache(completa)
            } catch (e: Exception) {
                _erro.value = "Não consegui actualizar: ${e.message ?: "sem rede"}"
            }
        }
    }

    fun alternarExpansao(chave: String) {
        _expandido.value = if (_expandido.value == chave) null else chave
    }

    private fun aplicar(mensagem: TimelineMessage) {
        when (mensagem.type) {
            "timeline_snapshot" -> {
                val corpo = mensagem.payload ?: return
                try {
                    val nova = json.decodeFromJsonElement(Mission.serializer(), corpo)
                    _missao.value = nova
                    gravarCache(nova)
                } catch (e: Exception) {
                    Log.w(TAG, "Snapshot ilegível: ${e.message}")
                }
            }
            "timeline_event" -> {
                val corpo = mensagem.payload ?: return
                val evento = try {
                    json.decodeFromJsonElement(TimelineEvent.serializer(), corpo)
                } catch (e: Exception) {
                    Log.w(TAG, "Evento ilegível: ${e.message}")
                    return
                }
                val actual = _missao.value
                // Deduplicação por sequence: a reconexão reenvia backlog.
                if (evento.sequence > 0 && actual.eventos.any { it.sequence == evento.sequence && it.phaseId == evento.phaseId }) {
                    return
                }
                val eventos = (actual.eventos + evento).takeLast(LIMITE_EVENTOS)
                val nova = actual.copy(
                    eventos = eventos,
                    fases = mensagem.fases.ifEmpty { actual.fases },
                    progresso = if (mensagem.progresso > 0) mensagem.progresso else actual.progresso,
                    tokensTotal = actual.tokensTotal + evento.tokens,
                    custoTotalUsd = actual.custoTotalUsd + evento.costUsd,
                )
                _missao.value = nova
                gravarCache(nova)
            }
            // heartbeat: nada a fazer, mantém a ligação viva.
        }
    }

    override fun onCleared() {
        jobWs?.cancel()
        jobPoll?.cancel()
        super.onCleared()
    }

    companion object {
        /** O servidor guarda 200; a app mostra os mesmos para bater certo. */
        const val LIMITE_EVENTOS = 200

        fun factory(context: Context, api: ApiService): ViewModelProvider.Factory =
            object : ViewModelProvider.Factory {
                @Suppress("UNCHECKED_CAST")
                override fun <T : ViewModel> create(modelClass: Class<T>): T {
                    val ficheiro = File(context.filesDir, "timeline_cache.json")
                    return TimelineViewModel(api, ficheiro, api.json) as T
                }
            }
    }
}
