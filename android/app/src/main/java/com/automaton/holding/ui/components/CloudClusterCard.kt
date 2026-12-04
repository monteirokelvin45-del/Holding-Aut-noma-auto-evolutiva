package com.automaton.holding.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp

/**
 * CloudClusterCard - Painel de Controle da Nuvem (Módulo 6 da Automaton Cloud).
 *
 * Exibido no DashboardScreen e no SettingsScreen do APK da holding.
 * Mostra:
 *  - Indicador de conexão: 🟢 Nuvem Ativa (Túnel Criptografado) vs 🟡 Modo Local LAN;
 *  - Barras comparativas de RAM Local (3.8 GB) vs Workers em Nuvem (16 GB GitHub Grid);
 *  - Status do Cofre (backup do ledger M-Pesa/PayPal verificado via SHA-256);
 *  - Ações rápidas: despachar tarefas pesadas e sincronizar o cofre.
 */
data class CloudClusterStatus(
    val cloudActive: Boolean = false,
    val tunnelUrl: String = "",
    val localRamUsedGb: Double = 0.0,
    val localRamTotalGb: Double = 3.8,
    val cloudRamUsedGb: Double = 0.0,
    val cloudRamTotalGb: Double = 16.0,
    val cloudNodesActive: Int = 0,
    val queuedJobs: Int = 0,
    val lastLedgerBackupSha256: String = "",
    val lastLedgerBackupAt: String = "",
    val killSwitchActive: Boolean = false,
)

@Composable
fun CloudClusterCard(
    status: CloudClusterStatus,
    onDispatchHeavyTasks: () -> Unit,
    onSyncVault: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Card(
        modifier = modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.surfaceVariant
        ),
        elevation = CardDefaults.cardElevation(defaultElevation = 4.dp)
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Text(
                text = "☁️ Automaton Cloud",
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold
            )
            Spacer(modifier = Modifier.height(8.dp))

            ConnectionIndicator(status = status)
            Spacer(modifier = Modifier.height(12.dp))

            RamComparisonBars(status = status)
            Spacer(modifier = Modifier.height(12.dp))

            VaultStatusLine(status = status)
            Spacer(modifier = Modifier.height(16.dp))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Button(
                    onClick = onDispatchHeavyTasks,
                    enabled = !status.killSwitchActive,
                    modifier = Modifier.weight(1f)
                ) {
                    Text(text = "☁️ Despachar Tarefas Pesadas")
                }
                OutlinedButton(
                    onClick = onSyncVault,
                    modifier = Modifier.weight(1f)
                ) {
                    Text(text = "🔄 Sincronizar Cofre")
                }
            }

            if (status.killSwitchActive) {
                Spacer(modifier = Modifier.height(8.dp))
                Text(
                    text = "🚨 Kill Switch ativo: despacho para a nuvem bloqueado (HTTP 423 Locked)",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error
                )
            }
        }
    }
}

@Composable
private fun ConnectionIndicator(status: CloudClusterStatus) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        if (status.cloudActive) {
            Icon(
                imageVector = Icons.Filled.CheckCircle,
                contentDescription = "Nuvem ativa",
                tint = Color(0xFF2E7D32)
            )
            Spacer(modifier = Modifier.width(8.dp))
            Column {
                Text(
                    text = "🟢 Nuvem Ativa (Túnel Criptografado)",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold
                )
                Text(
                    text = status.tunnelUrl.ifEmpty { "Túnel HTTPS estabelecido" },
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        } else {
            Icon(
                imageVector = Icons.Filled.Warning,
                contentDescription = "Modo local",
                tint = Color(0xFFF9A825)
            )
            Spacer(modifier = Modifier.width(8.dp))
            Column {
                Text(
                    text = "🟡 Modo Local LAN",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold
                )
                Text(
                    text = "CGNAT da operadora: túnel público indisponível",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        }
        Spacer(modifier = Modifier.weight(1f))
        Text(
            text = "${status.cloudNodesActive} nós ativos · ${status.queuedJobs} jobs na fila",
            style = MaterialTheme.typography.labelMedium
        )
    }
}

@Composable
private fun RamComparisonBars(status: CloudClusterStatus) {
    val localFraction = if (status.localRamTotalGb > 0) {
        (status.localRamUsedGb / status.localRamTotalGb).toFloat().coerceIn(0f, 1f)
    } else {
        0f
    }
    val cloudFraction = if (status.cloudRamTotalGb > 0) {
        (status.cloudRamUsedGb / status.cloudRamTotalGb).toFloat().coerceIn(0f, 1f)
    } else {
        0f
    }

    Text(
        text = "RAM Local (3.8 GB)",
        style = MaterialTheme.typography.labelMedium
    )
    LinearProgressIndicator(
        progress = { localFraction },
        modifier = Modifier
            .fillMaxWidth()
            .height(10.dp),
        color = if (localFraction > 0.75f) {
            MaterialTheme.colorScheme.error
        } else {
            MaterialTheme.colorScheme.primary
        }
    )
    Text(
        text = String.format("%.2f / %.2f GB usados", status.localRamUsedGb, status.localRamTotalGb),
        style = MaterialTheme.typography.bodySmall
    )

    Spacer(modifier = Modifier.height(8.dp))

    Text(
        text = "Workers em Nuvem (16 GB GitHub Grid)",
        style = MaterialTheme.typography.labelMedium
    )
    LinearProgressIndicator(
        progress = { cloudFraction },
        modifier = Modifier
            .fillMaxWidth()
            .height(10.dp),
        color = Color(0xFF0277BD)
    )
    Text(
        text = String.format("%.2f / %.2f GB usados", status.cloudRamUsedGb, status.cloudRamTotalGb),
        style = MaterialTheme.typography.bodySmall
    )
}

@Composable
private fun VaultStatusLine(status: CloudClusterStatus) {
    val verified = status.lastLedgerBackupSha256.isNotEmpty()
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(
            text = if (verified) "🔐" else "⚠️",
            style = MaterialTheme.typography.titleMedium
        )
        Spacer(modifier = Modifier.width(8.dp))
        Column {
            Text(
                text = if (verified) {
                    "Último Backup do Ledger (M-Pesa / PayPal): Verificado via SHA-256"
                } else {
                    "Cofre financeiro ainda sem backup verificado"
                },
                style = MaterialTheme.typography.bodyMedium
            )
            if (verified) {
                Text(
                    text = "SHA-256: ${status.lastLedgerBackupSha256.take(16)}… · ${status.lastLedgerBackupAt}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
        }
    }
}

@Preview(showBackground = true)
@Composable
fun CloudClusterCardPreviewActive() {
    MaterialTheme {
        CloudClusterCard(
            status = CloudClusterStatus(
                cloudActive = true,
                tunnelUrl = "https://automaton-xyz.trycloudflare.com",
                localRamUsedGb = 2.9,
                cloudRamUsedGb = 6.2,
                cloudNodesActive = 2,
                queuedJobs = 3,
                lastLedgerBackupSha256 = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
                lastLedgerBackupAt = "2026-12-04T18:30:00Z"
            ),
            onDispatchHeavyTasks = {},
            onSyncVault = {}
        )
    }
}

@Preview(showBackground = true)
@Composable
fun CloudClusterCardPreviewLocal() {
    MaterialTheme {
        CloudClusterCard(
            status = CloudClusterStatus(
                cloudActive = false,
                localRamUsedGb = 3.4,
                cloudNodesActive = 0,
                queuedJobs = 7,
                killSwitchActive = true
            ),
            onDispatchHeavyTasks = {},
            onSyncVault = {}
        )
    }
}
