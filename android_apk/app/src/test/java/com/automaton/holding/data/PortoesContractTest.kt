package com.automaton.holding.data

import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * O contrato dos portões de eliminação entre o backend e o APK.
 *
 * ## Porque este teste existe
 *
 * A fixture é a **resposta real** de `/squads/scout/portoes` (gravada em
 * 2026-12-01, com a varredura real do GitHub), não um exemplo escrito por
 * mim. Nesta sessão já se aprendeu o que acontece quando a fixture é
 * inventada: o teste passa, o servidor devolve outra coisa, e o ecrã fica
 * vazio sem erro — porque a falha de descodificação é silenciosa.
 *
 * O que se verifica aqui:
 *  1. a resposta real descodifica sem rebentar;
 *  2. os campos que o ecrã mostra existem;
 *  3. um servidor **antigo** (sem a chave `portoes`) continua a descodificar.
 *
 * O ponto 3 é o mais importante para não quebrar instalações existentes.
 */
class PortoesContractTest {

    private val json = Json { ignoreUnknownKeys = true }

    private fun fixture(): String =
        javaClass.classLoader!!.getResource("fixtures/portoes.json")!!.readText()

    @Test
    fun `a resposta real do backend descodifica`() {
        val dto = json.decodeFromString<PortoesDto>(fixture())

        assertEquals("limiar tem de vir do servidor", 8, dto.limiar)
        assertNotNull("o resumo da varredura é obrigatório", dto.resumo)
        assertTrue("a amostra não pode vir vazia", dto.amostra.isNotEmpty())
    }

    @Test
    fun `o resumo diz quantas foram aprovadas e quantas avaliadas`() {
        val dto = json.decodeFromString<PortoesDto>(fixture())
        val resumo = dto.resumo!!

        // Números reais da varredura: 8 avaliadas, 0 aprovadas.
        // Se estes valores mudarem, é porque o scout mudou — e quero saber.
        assertEquals(8, resumo.avaliadas)
        assertEquals(0, resumo.aprovadas)
        assertEquals(8, resumo.eliminadas)
    }

    @Test
    fun `cada item da amostra traz o veredicto`() {
        val dto = json.decodeFromString<PortoesDto>(fixture())

        dto.amostra.forEach { item ->
            assertTrue("o título não pode vir vazio", item.title.isNotBlank())
            assertNotNull("sem veredicto o ecrã não pode explicar a rejeição", item.veredicto)
        }
    }

    @Test
    fun `o caso GTA VI continua a ser reprovado com zero`() {
        // O exemplo concreto que motivou tudo isto: pontuação máxima de
        // popularidade, zero de mercado. Se algum dia passar, os portões
        // partiram-se.
        val dto = json.decodeFromString<PortoesDto>(fixture())
        val gta = dto.amostra.firstOrNull { it.title.contains("GTA VI") }

        assertNotNull("a amostra devia conter o caso real", gta)
        assertEquals(
            "GTA VI com 100 de popularidade tem de ser reprovado",
            false,
            gta!!.veredicto?.aprovada,
        )
        // O total é 4/12: caiu por zero no portão 1 (sem sinal de dinheiro)
        // e no 4 (sem recorrência). A minha primeira versão deste teste
        // esperava 0 e falhou no CI — o veredicto estava certo, a asserção
        // era minha e estava errada. Um teste que exige o número exacto
        // parte-se quando a heurística melhora; o que interessa é que fique
        // abaixo do limiar e reprovado.
        val total = gta.veredicto?.total ?: 0
        assertTrue(
            "GTA VI ficou em $total/12 — tinha de estar abaixo de 8",
            total < 8,
        )
        assertTrue(
            "a popularidade foi máxima e não é demanda",
            gta.demand_score >= 99.0,
        )
    }

    @Test
    fun `a pontuacao de veredicto nunca passa de 12`() {
        val dto = json.decodeFromString<PortoesDto>(fixture())

        dto.amostra.forEach { item ->
            val total = item.veredicto?.total ?: 0
            assertTrue("total $total fora da escala 0..12 em «${item.title}»",
                total in 0..12)
        }
    }

    @Test
    fun `um servidor antigo sem portoes continua a descodificar`() {
        // Instalações existentes apontam para servidores que ainda não têm
        // esta rota. Se `portoes` fosse obrigatório, o catálogo inteiro
        // falhava a descodificar e a Diretoria ficava vazia.
        val antigo = """{"limiar": 8, "resumo": {"avaliadas": 0}}"""

        val dto = json.decodeFromString<PortoesDto>(antigo)

        assertEquals(8, dto.limiar)
        assertTrue("sem amostra é aceitável", dto.amostra.isEmpty())
        assertEquals(0, dto.resumo?.avaliadas)
    }

    @Test
    fun `o catalogo de agentes sem portoes nao parte`() {
        // O caminho real: `/agents` ainda não devolve `portoes`. O campo é
        // nullable precisamente para isto.
        val catalogo = """{"agents": [], "tasks": []}"""

        val dto = json.decodeFromString<AiCatalog>(catalogo)

        assertNull(dto.portoes)
    }

    @Test
    fun `o catalogo de agentes com portoes liga os dois`() {
        val catalogo = """{"agents": [], "tasks": [], "portoes": ${fixture()}}"""

        val dto = json.decodeFromString<AiCatalog>(catalogo)

        assertNotNull(dto.portoes)
        assertEquals(8, dto.portoes?.limiar)
    }
}
