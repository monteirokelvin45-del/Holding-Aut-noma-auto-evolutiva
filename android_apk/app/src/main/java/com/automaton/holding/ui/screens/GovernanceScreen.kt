package com.automaton.holding.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AccountBalance
import androidx.compose.material.icons.filled.Gavel
import androidx.compose.material.icons.filled.Groups
import androidx.compose.material.icons.filled.Memory
import androidx.compose.material.icons.filled.Rule
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.automaton.holding.ui.Dinheiro
import androidx.compose.ui.unit.sp
import com.automaton.holding.data.AiCatalog
import com.automaton.holding.data.BrainStatus
import com.automaton.holding.data.GovernanceResponse
import com.automaton.holding.data.SystemStatusResponse
import com.automaton.holding.data.ValidationReport
import com.automaton.holding.ui.theme.HoldingsColors

/**
 * Aba 4 — Governance: painel da Diretoria.
 *
 * Quatro blocos: RH de IA (ROI dos agentes), Contabilidade (impostos e fase),
 * Jurídico (licenças/ToS) e Juiz Eval (qualidade média e taxa de aprovação).
 */
@Composable
fun GovernanceScreen(
    governance: GovernanceResponse?,
    status: SystemStatusResponse?,
    validation: ValidationReport?,
    ai: AiCatalog?,
    /** Cérebro resiliente (`/api/brain/status`). `null` = ainda sem resposta. */
    brain: BrainStatus?,
    busy: Boolean,
    /**
     * Erro de carregamento, se houver.
     *
     * Antes a Diretoria não o recebia: quando `/agents` falhava, dois cartões
     * simplesmente não apareciam. O utilizador via uma página mais curta e
     * nenhuma explicação — e eu também, durante três runs de CI. Um ecrã que
     * esconde uma falha de carregamento é indistinguível de um ecrã que tem
     * menos funcionalidades.
     */
    erro: String? = null,
) {
    val scroll = rememberScrollState()
    val hr = governance?.hr
    // AccountingPayload já É o objecto com os números (monthly_revenue_usd,
    // tax_reserve_usd, phase). Havia aqui um `.report` que não existe em
    // nenhum lado do modelo — herança de uma versão anterior do contrato.
    val accounting = governance?.accounting
    val legal = governance?.legal
    val judge = governance?.judge

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(scroll)
            .padding(horizontal = 14.dp),
    ) {
        Spacer(Modifier.height(12.dp))
        Text(
            "DIRETORIA",
            style = MaterialTheme.typography.labelSmall,
            color = HoldingsColors.TextMuted,
        )
        Spacer(Modifier.height(10.dp))

        // Uma falha de carregamento tem de ser visível AQUI.
        // Sem isto, `/agents` falhava, dois cartões desapareciam, e o ecrã
        // parecia apenas mais curto. O erro ficava num fluxo que esta
        // página não lia.
        if (erro != null) {
            Text(
                "⚠️ $erro",
                fontSize = 10.sp,
                color = HoldingsColors.Danger,
                modifier = Modifier.padding(bottom = 8.dp),
            )
        }

        // ------------------------------- RH -------------------------------
        GovernanceCard(
            icon = Icons.Filled.Groups,
            title = "RH de IA",
            accent = HoldingsColors.Accent,
        ) {
            Row(modifier = Modifier.fillMaxWidth()) {
                StatBlock(
                    label = "Agentes",
                    value = Dinheiro.contagem(hr?.summary?.totalAgents),
                    modifier = Modifier.weight(1f),
                )
                StatBlock(
                    label = "A rever",
                    value = Dinheiro.contagem(hr?.summary?.needingAttention),
                    accent = if ((hr?.summary?.needingAttention ?: 0) > 0)
                        HoldingsColors.Warning else HoldingsColors.Success,
                    modifier = Modifier.weight(1f),
                )
            }
            Spacer(Modifier.height(10.dp))
            hr?.agents?.take(6)?.forEach { agent ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        agent.id.replace("_", " "),
                        style = MaterialTheme.typography.bodyMedium,
                        modifier = Modifier.weight(1f),
                    )
                    Text(
                        "v${agent.promptVersion}",
                        style = MaterialTheme.typography.labelSmall,
                        color = HoldingsColors.TextMuted,
                    )
                    Spacer(Modifier.width(10.dp))
                    Text(
                        agent.successRate?.let { "${(it * 100).toInt()}%" } ?: "—",
                        style = MaterialTheme.typography.labelSmall,
                        color = when {
                            agent.successRate == null -> HoldingsColors.TextMuted
                            agent.successRate >= 0.8 -> HoldingsColors.Success
                            agent.successRate >= 0.6 -> HoldingsColors.Warning
                            else -> HoldingsColors.Danger
                        },
                        fontWeight = FontWeight.Bold,
                    )
                }
            }
            if (hr?.agents.isNullOrEmpty()) {
                Text(
                    "Sem execuções registadas ainda.",
                    style = MaterialTheme.typography.labelSmall,
                    color = HoldingsColors.TextMuted,
                )
            }
        }

        // -------------------------- Contabilidade --------------------------
        GovernanceCard(
            icon = Icons.Filled.AccountBalance,
            title = "Contabilidade & Impostos",
            accent = HoldingsColors.Primary,
        ) {
            Row(modifier = Modifier.fillMaxWidth()) {
                StatBlock(
                    label = "Receita 30d",
                    value = Dinheiro.usdComSimbolo(accounting?.monthlyRevenueUsd),
                    modifier = Modifier.weight(1f),
                )
                StatBlock(
                    label = "Impostos",
                    value = Dinheiro.usdComSimbolo(accounting?.taxReserveUsd),
                    accent = HoldingsColors.Tax,
                    modifier = Modifier.weight(1f),
                )
                StatBlock(
                    label = "Fase",
                    value = (accounting?.phase ?: 1).toString(),
                    modifier = Modifier.weight(1f),
                )
            }
            Spacer(Modifier.height(8.dp))
            Text(
                "Regra de abate: 7 dias sem tracção ou 21 dias sem o primeiro " +
                    "dólar => proposta de abate ao Presidente.",
                style = MaterialTheme.typography.labelSmall,
                color = HoldingsColors.TextMuted,
            )
        }

        // ------------------------------ Juiz ------------------------------
        GovernanceCard(
            icon = Icons.Filled.Rule,
            title = "Juiz Eval (qualidade)",
            accent = HoldingsColors.Success,
        ) {
            Row(modifier = Modifier.fillMaxWidth()) {
                StatBlock(
                    label = "Avaliações",
                    value = Dinheiro.contagem(judge?.totalEvaluations),
                    modifier = Modifier.weight(1f),
                )
                StatBlock(
                    label = "Aprovadas",
                    value = Dinheiro.contagem(judge?.passed),
                    accent = HoldingsColors.Success,
                    modifier = Modifier.weight(1f),
                )
                StatBlock(
                    label = "Reprovadas",
                    value = Dinheiro.contagem(judge?.failed),
                    accent = HoldingsColors.Danger,
                    modifier = Modifier.weight(1f),
                )
            }
            Spacer(Modifier.height(10.dp))
            Text(
                "Nota média: ${judge?.averageScore?.let { "%.1f".format(it) } ?: "—"}/100",
                style = MaterialTheme.typography.bodyMedium,
            )
            Spacer(Modifier.height(6.dp))
            LinearProgressIndicator(
                progress = { ((judge?.averageScore ?: 0.0) / 100.0).toFloat() },
                modifier = Modifier
                    .fillMaxWidth()
                    .height(6.dp)
                    .clip(RoundedCornerShape(3.dp)),
                color = when {
                      judge?.averageScore == null -> HoldingsColors.TextMuted
                      judge.averageScore >= 85 -> HoldingsColors.Success
                      judge.averageScore >= 70 -> HoldingsColors.Warning
                    else -> HoldingsColors.Danger
                },
                trackColor = HoldingsColors.SurfaceVariant,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                "Limiar obrigatório: 85/100. Abaixo disto, refazer.",
                style = MaterialTheme.typography.labelSmall,
                color = HoldingsColors.TextMuted,
            )
        }

        // ----------------- Cérebro resiliente (Fase 4) -------------------
        //
        // Cartão separado do «Motor de IA» abaixo, porque são motores
        // diferentes e confundi-los foi o defeito de origem: o cartão antigo
        // dizia «ONLINE» com uma resposta heurística por trás.
        //
        // A distinção que este cartão faz questão de mostrar é
        // `healthy` ≠ `provado` (decisão explícita do blueprint): um provedor
        // que nunca falhou está «saudável» sem nunca ter respondido. Mostrar
        // os dois números separados impede a leitura optimista.
        GovernanceCard(
            icon = Icons.Filled.Memory,
            title = "Cérebro (failover)",
            accent = when {
                brain == null -> HoldingsColors.TextMuted
                brain.summary.temModelo && brain.summary.verificados.isNotEmpty() ->
                    HoldingsColors.Success
                brain.summary.temModelo -> HoldingsColors.Warning
                else -> HoldingsColors.Danger
            },
        ) {
            if (brain == null) {
                Text(
                    "Sem resposta de /api/brain/status.",
                    style = MaterialTheme.typography.bodySmall,
                    color = HoldingsColors.TextMuted,
                )
            } else {
                Row(modifier = Modifier.fillMaxWidth()) {
                    StatBlock(
                        label = "Saudáveis",
                        value = brain.summary.healthy.toString(),
                        accent = HoldingsColors.Accent,
                        modifier = Modifier.weight(1f),
                    )
                    StatBlock(
                        label = "Provados",
                        value = brain.summary.verificados.size.toString(),
                        // Amarelo quando há saudáveis mas nenhum provado: é o
                        // caso «nunca falhou porque nunca foi tentado».
                        accent = if (brain.summary.verificados.isEmpty())
                            HoldingsColors.Warning else HoldingsColors.Success,
                        modifier = Modifier.weight(1f),
                    )
                    StatBlock(
                        label = "Em baixo",
                        value = brain.summary.down.toString(),
                        accent = if (brain.summary.down > 0) HoldingsColors.Danger
                        else HoldingsColors.TextMuted,
                        modifier = Modifier.weight(1f),
                    )
                }
                Spacer(Modifier.height(8.dp))
                if (brain.summary.modelosDisponiveis.isEmpty()) {
                    Text(
                        "Nenhum modelo disponível: o ciclo cai no motor heurístico " +
                            "(marcado is_llm=false, nunca finge ser IA).",
                        style = MaterialTheme.typography.labelSmall,
                        color = HoldingsColors.Danger,
                    )
                } else {
                    Text(
                        "Disponíveis: " + brain.summary.modelosDisponiveis.joinToString(", "),
                        style = MaterialTheme.typography.labelSmall,
                        color = HoldingsColors.TextMuted,
                    )
                }
            }
        }

        // -------------------------- Motor de IA --------------------------
        GovernanceCard(
            icon = Icons.Filled.Groups,
            title = "Motor de IA",
            accent = when {
                ai?.bridge?.iaReal == true -> HoldingsColors.Success
                (ai?.bridge?.providers?.isNotEmpty() == true) -> HoldingsColors.Danger
                else -> HoldingsColors.Warning
            },
        ) {
            val providers = ai?.bridge?.providers ?: emptyList()
            // ANTES: `online = providers.isNotEmpty()`. Num servidor sem o
            // GGUF a lista traz ["local"] — o stub heurístico — e o ecrã
            // dizia «MOTOR DE IA · ONLINE · zero chave, zero custo» com a
            // «resposta» a ser a pergunta reorganizada. Quem lê aquilo
            // conclui que há uma IA a responder. Não há.
            val iaReal = ai?.bridge?.iaReal == true
            val temStub = providers.isNotEmpty() && !iaReal
            val estadoTexto = when {
                iaReal -> "ONLINE"
                temStub -> "SEM MODELO"
                else -> "LOCAL"
            }
            val estadoCor = when {
                iaReal -> HoldingsColors.Success
                temStub -> HoldingsColors.Danger
                else -> HoldingsColors.Warning
            }
            Row(modifier = Modifier.fillMaxWidth()) {
                StatBlock(
                    label = "Estado",
                    value = estadoTexto,
                    accent = estadoCor,
                    modifier = Modifier.weight(1f),
                )
                StatBlock(
                    label = "Motor",
                    value = (
                        ai?.bridge?.motorReal?.takeIf { it.isNotBlank() }
                            ?: (ai?.bridge?.mode ?: "nativo")
                    ).uppercase().take(16),
                    modifier = Modifier.weight(1f),
                )
                StatBlock(
                    label = "Modelos",
                    value = providers.size.toString(),
                    accent = HoldingsColors.Accent,
                    modifier = Modifier.weight(1f),
                )
            }
            Spacer(Modifier.height(8.dp))
            Text(
                if (iaReal)
                    "Provedores activos: ${providers.joinToString(", ")}"
                else
                    "Só há o motor heurístico (is_llm=false): responde por " +
                        "regras, sem modelo de linguagem. Configure um modelo " +
                        "no backend para haver raciocínio.",
                style = MaterialTheme.typography.labelSmall,
                color = if (iaReal) HoldingsColors.TextMuted else HoldingsColors.Warning,
            )
            Spacer(Modifier.height(6.dp))
            Text(
                "CrewAI ${if (ai?.bridge?.crewaiInstalled == true) "instalado" else "ausente (caminho nativo)"}"
                    + " · orquestração declarativa em agents.yaml",
                style = MaterialTheme.typography.labelSmall,
                color = HoldingsColors.TextMuted,
            )
        }

        // --------------------------- Portões de eliminação -----------------
        // A holding escolhia o que produzir por estrelas e upvotes — e
        // chamava a isso «demanda». Numa varredura real: 8 oportunidades,
        // 0 com sinal de que alguém pague. A primeira tinha pontuação
        // máxima de popularidade e era «correr GTA VI num PC».
        //
        // Este cartão existe para o utilizador ver a decisão, não só o
        // resultado. Um «0 viáveis» sem explicação parece uma avaria.
        if (ai != null) {
            val resumo = ai.portoes?.resumo
            val amostra = ai.portoes?.amostra ?: emptyList()
            if (resumo != null) {
                GovernanceCard(
                    icon = Icons.Filled.Rule,
                    title = "PORTÕES DE ELIMINAÇÃO",
                    accent = HoldingsColors.Accent,
                ) {
                    Text(
                        "Aprovadas " + (resumo.aprovadas ?: 0).toString() +
                            " de " + (resumo.avaliadas ?: 0).toString() +
                            " — o limiar é " + (ai.portoes?.limiar ?: 8).toString() +
                            "/12. Nada é produzido sem sinal de que alguém pague.",
                        style = MaterialTheme.typography.labelSmall,
                        color = HoldingsColors.TextMuted,
                    )
                    Spacer(Modifier.height(6.dp))
                    amostra.take(3).forEach { item ->
                        val v = item.veredicto
                        val marca = if (v?.aprovada == true) "✅" else "❌"
                        Text(
                            marca + " " + (v?.total ?: 0).toString() + "/12  " +
                                (item.title ?: "").take(46),
                            style = MaterialTheme.typography.labelSmall,
                            color = if (v?.aprovada == true)
                                HoldingsColors.Success else HoldingsColors.Danger,
                        )
                    }
                    Spacer(Modifier.height(6.dp))
                    Text(
                        "«Popularidade não é pagamento»: uma pontuação de " +
                            "100/100 num repositório não diz que alguém paga.",
                        style = MaterialTheme.typography.labelSmall,
                        color = HoldingsColors.TextMuted,
                    )
                }
            }
        }

        // --------------------------- Catálogo de agentes -------------------
        // Vem de /agents. Antes este campo não existia no modelo Kotlin e a
        // lista era descartada em silêncio: 17 agentes no servidor, zero no
        // ecrã. Agora aparece com o tier do motor e as ferramentas de cada um.
        val agentes = ai?.agents ?: emptyList()
        if (agentes.isNotEmpty()) {
            GovernanceCard(
                icon = Icons.Filled.Groups,
                title = "AGENTES DE IA (" + agentes.size.toString() + ")",
                accent = HoldingsColors.Accent,
            ) {
                // «zero chave, zero custo» é verdade tanto com o Qwen3
                // local como com o stub. Mas um utilizador lê «agentes de
                // IA a correr» e conclui que há raciocínio. Quando o motor
                // é o heurístico, isso tem de ser dito aqui — não escondido
                // atrás de uma frase simpática.
                Text(
                    if (ai?.bridge?.iaReal == true) {
                        "Todos correm no motor local (${ai.bridge.motorReal}): " +
                            "zero chave, zero custo."
                    } else {
                        "⚠️ Motor heurístico: os agentes respondem por regras, " +
                            "sem modelo de linguagem. As respostas não raciocinam."
                    },
                    style = MaterialTheme.typography.labelSmall,
                    color = if (ai?.bridge?.iaReal == true) HoldingsColors.TextMuted
                    else HoldingsColors.Warning,
                )
                Spacer(Modifier.height(8.dp))
                agentes.forEach { agente ->
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(vertical = 3.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text(
                                agente.role.ifBlank { agente.id.replace("_", " ") },
                                style = MaterialTheme.typography.bodyMedium,
                                maxLines = 1,
                            )
                            Text(
                                agente.tools.joinToString(" · ").ifBlank { "sem ferramentas" },
                                style = MaterialTheme.typography.labelSmall,
                                color = HoldingsColors.TextMuted,
                                maxLines = 1,
                            )
                        }
                        Spacer(Modifier.width(8.dp))
                        Text(
                            agente.llmTier.uppercase(),
                            style = MaterialTheme.typography.labelSmall,
                            color = HoldingsColors.Accent,
                            fontWeight = FontWeight.Bold,
                        )
                    }
                }
            }
        }

        // ----------------------------- Jurídico ----------------------------
        GovernanceCard(
            icon = Icons.Filled.Gavel,
            title = "Jurídico & Compliance",
            accent = HoldingsColors.Warning,
        ) {
            Text(
                "Licenças permitidas: MIT · Apache-2.0 · BSD · LGPL",
                style = MaterialTheme.typography.bodyMedium,
            )
            Text(
                "Proibido: CC-BY-NC (ChatTTS, F5-TTS) e código inacabado.",
                style = MaterialTheme.typography.labelSmall,
                color = HoldingsColors.Danger,
            )
            Spacer(Modifier.height(10.dp))
            val tools = legal?.toolsAvailable ?: emptyMap()
            val available = tools.count { it.value }
            Text(
                "Ferramentas detectadas: $available/${tools.size.coerceAtLeast(1)}",
                style = MaterialTheme.typography.labelSmall,
                color = HoldingsColors.TextMuted,
            )
            tools.entries.take(8).forEach { (name, present) ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(
                        modifier = Modifier
                            .size(6.dp)
                            .clip(RoundedCornerShape(3.dp))
                            .background(
                                if (present) HoldingsColors.Success
                                else HoldingsColors.TextMuted.copy(alpha = 0.4f)
                            ),
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        name.replace("_", " "),
                        style = MaterialTheme.typography.labelSmall,
                        color = if (present) HoldingsColors.TextPrimary
                        else HoldingsColors.TextMuted,
                    )
                }
            }
        }

        // ---------------------------- Validação ----------------------------
        GovernanceCard(
            icon = Icons.Filled.Rule,
            title = "Validação de Demanda",
            accent = HoldingsColors.Accent,
        ) {
            val summary = validation?.report?.summary
            Row(modifier = Modifier.fillMaxWidth()) {
                StatBlock(
                    label = "Em curso",
                    value = Dinheiro.contagem(summary?.running),
                    modifier = Modifier.weight(1f),
                )
                StatBlock(
                    label = "Aprovados",
                    value = Dinheiro.contagem(summary?.passed),
                    accent = HoldingsColors.Success,
                    modifier = Modifier.weight(1f),
                )
                StatBlock(
                    label = "Reprovados",
                    value = Dinheiro.contagem(summary?.failed),
                    accent = HoldingsColors.Danger,
                    modifier = Modifier.weight(1f),
                )
            }
            Spacer(Modifier.height(8.dp))
            Text(
                "Cliques totais: ${summary?.totalClicks ?: 0} · Produção " +
                    "desbloqueada para ${summary?.productionUnlocked ?: 0} negócio(s).",
                style = MaterialTheme.typography.labelSmall,
                color = HoldingsColors.TextMuted,
            )
        }

        Spacer(Modifier.height(60.dp))
    }
}

@Composable
private fun GovernanceCard(
    icon: ImageVector,
    title: String,
    accent: Color,
    content: @Composable () -> Unit,
) {
    Card(
        colors = CardDefaults.cardColors(containerColor = HoldingsColors.Surface),
        shape = RoundedCornerShape(16.dp),
        modifier = Modifier
            .fillMaxWidth()
            .padding(bottom = 12.dp)
            .border(1.dp, HoldingsColors.Border, RoundedCornerShape(16.dp)),
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(icon, contentDescription = null, tint = accent,
                    modifier = Modifier.size(18.dp))
                Spacer(Modifier.width(8.dp))
                Text(
                    title,
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold,
                )
            }
            Spacer(Modifier.height(12.dp))
            content()
        }
    }
}

@Composable
private fun StatBlock(
    label: String,
    value: String,
    modifier: Modifier = Modifier,
    accent: Color = HoldingsColors.TextPrimary,
) {
    Column(modifier = modifier) {
        // Uma linha e elipse: rótulos longos em 1/3 da largura não cabem. Sem
        // limite quebravam e sobrepunham-se ao bloco seguinte; com elipse,
        // "IMPOSTOS RETIDOS" ficava "IMPOSTOS RETID…" a tocar em "FASE"
        // (visto em duas execuções no emulador). A causa era o tamanho do
        // rótulo, não a quebra: ficou "Impostos", e o valor em dólares
        // identifica-o. O maxLines abaixo é a rede de segurança para os
        // rótulos que vierem a crescer.
        Text(
            label.uppercase(),
            style = MaterialTheme.typography.labelSmall,
            color = HoldingsColors.TextMuted,
            maxLines = 1,
            softWrap = false,
            overflow = TextOverflow.Ellipsis,
        )
        Text(
            value,
            style = MaterialTheme.typography.titleMedium,
            color = accent,
            fontWeight = FontWeight.Bold,
        )
    }
}
