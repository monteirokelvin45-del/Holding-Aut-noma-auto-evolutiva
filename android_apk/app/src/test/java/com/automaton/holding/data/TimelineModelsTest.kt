package com.automaton.holding.data

import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A timeline tem de sobreviver a um backend que muda.
 *
 * Os testes usam o MESMO `Json` que a app (ignoreUnknownKeys + lenient):
 * um teste com um parser mais tolerante do que o de produção esconde bugs.
 */
class TimelineModelsTest {

    // `json` é propriedade da instância (o APK muda de endpoint em runtime),
    // por isso o teste constrói um ApiService como a app faz.
    private val api = ApiService(baseUrl = "http://127.0.0.1:8000", token = "")
    private val json = api.json

    @Test
    fun `resposta completa do servidor descodifica`() {
        val cru = """
            {
              "mission_id": "m-1795972181",
              "titulo": "Ciclo da holding",
              "comecou_em": "2026-11-29T17:09:41+00:00",
              "activa": true,
              "progresso": 42,
              "fases": [
                {"id":"scout","nome":"Caça","agente":"scout_hunter",
                 "icone":"🔍","cor":"#38BDF8","status":"done",
                 "progress":100,"eventos":2},
                {"id":"factory","nome":"Produção","agente":"infoproducts_affiliate",
                 "icone":"🏭","cor":"#F59E0B","status":"running",
                 "progress":60,"eventos":1}
              ],
              "eventos": [
                {"mission_id":"m-1795972181","phase_id":"scout","agent":"scout_hunter",
                 "icon":"🔍","status":"done","progress":100,
                 "summary":"3 nichos encontrados","detail":"",
                 "tokens":150,"cost_usd":0.0,"duration_ms":1200,
                 "timestamp":"2026-11-29T17:09:41+00:00","sequence":1}
              ],
              "tokens_total": 150,
              "custo_total_usd": 0.0,
              "ultima_sequence": 1
            }
        """.trimIndent()

        val missao = json.decodeFromString(Mission.serializer(), cru)

        assertEquals("m-1795972181", missao.missionId)
        assertEquals(42, missao.progresso)
        assertEquals(2, missao.fases.size)
        assertEquals(1, missao.eventos.size)
        assertEquals("done", missao.fases[0].status)
        assertTrue(missao.fases[0].concluida)
        assertTrue(missao.fases[1].aCorrer)
        assertEquals(150, missao.eventos[0].tokens)
    }

    @Test
    fun `campos novos do servidor nao rebentam o APK antigo`() {
        // Um backend mais recente pode acrescentar campos. O APK instalado
        // não pode fazer crash por causa disso — é a regra do contrato.
        val comCamposNovos = """
            {"mission_id":"m-1","titulo":"x","progresso":10,
             "campo_que_nao_existe": {"aninhado": [1,2,3]},
             "fases":[{"id":"scout","nome":"Caça","status":"done","progress":100,
                       "cor_nova":"#fff"}],
             "eventos":[]}
        """.trimIndent()

        val missao = json.decodeFromString(Mission.serializer(), comCamposNovos)
        assertEquals("m-1", missao.missionId)
        assertEquals(1, missao.fases.size)
    }

    @Test
    fun `resposta vazia da o empty state em vez de crash`() {
        val vazia = json.decodeFromString(Mission.serializer(), "{}")
        assertTrue(vazia.vazia)
        assertEquals("Sem missão em curso", vazia.titulo)
        assertEquals(0, vazia.progresso)
    }

    @Test
    fun `chave do evento e estavel e unica`() {
        val a = TimelineEvent(phaseId = "scout", sequence = 1, timestamp = "t1")
        val aCopia = TimelineEvent(phaseId = "scout", sequence = 1, timestamp = "t1")
        val b = TimelineEvent(phaseId = "scout", sequence = 2, timestamp = "t1")
        assertEquals(a.chave, aCopia.chave)   // LazyColumn não recria sem motivo
        assertTrue(a.chave != b.chave)        // dois eventos distintos
    }

    @Test
    fun `cor invalida nao rebenta`() {
        assertEquals(
            com.automaton.holding.ui.theme.HoldingsColors.TextMuted,
            com.automaton.holding.ui.components.corDaFase("nao-e-cor"),
        )
        assertEquals(
            com.automaton.holding.ui.theme.HoldingsColors.TextMuted,
            com.automaton.holding.ui.components.corDaFase(""),
        )
    }

    @Test
    fun `cor hex valida e convertida`() {
        // `Color.value` é um ULong empacotado (espaço de cor + componentes),
        // não um ARGB directo. Comparar com 0xFF22D3EE seria comparar coisas
        // diferentes — o teste anterior fazia exactamente isso.
        val cor = com.automaton.holding.ui.components.corDaFase("#22D3EE")
        assertEquals(0xFF22D3EE.toInt(), (cor.value shr 32).toInt())
        // E as componentes individuais, que é o que se vê no ecrã.
        assertEquals(0x22, (cor.red * 255).toInt())
        assertEquals(0xD3, (cor.green * 255).toInt())
        assertEquals(0xEE, (cor.blue * 255).toInt())
    }

    @Test
    fun `mensagem de heartbeat nao traz payload e nao rebenta`() {
        val heartbeat = json.decodeFromString(
            TimelineMessage.serializer(),
            """{"type":"heartbeat","payload":{}}""",
        )
        assertEquals("heartbeat", heartbeat.type)
    }
}
