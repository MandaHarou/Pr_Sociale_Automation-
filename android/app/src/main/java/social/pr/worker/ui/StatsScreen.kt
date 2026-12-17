package social.pr.worker.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import java.util.Locale

@Composable
fun StatsScreen(
    ui: UiState,
    onRefresh: () -> Unit,
    onGoToTasks: () -> Unit,
    onGoToAccounts: () -> Unit,
    onGoToSettings: () -> Unit,
) {
    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text("Tableau de bord", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
                OutlinedButton(onClick = onRefresh, enabled = !ui.isLoading) {
                    Text("Actualiser")
                }
            }
        }

        item {
            val hasKey = ui.apiToken.startsWith("prsa_")
            val hasAccount = ui.accounts.isNotEmpty()
            Card(
                modifier = Modifier.fillMaxWidth(),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer),
            ) {
                Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Guide de démarrage rapide", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(
                            if (hasKey) "1. Clé API : Configurée" else "1. Clé API : À ajouter",
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedButton(onClick = onGoToSettings) {
                            Text(if (hasKey) "Gérer" else "Add API Key")
                        }
                    }
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(
                            if (hasAccount) "2. Instagram : ${ui.accounts.size} lié(s)" else "2. Instagram : Aucun lié",
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedButton(onClick = onGoToAccounts) {
                            Text(if (hasAccount) "Voir" else "Relier compte")
                        }
                    }
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(
                            if (ui.igLoggedIn) "3. WebView IG : Connectée" else "3. WebView IG : À connecter",
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedButton(onClick = onGoToTasks) {
                            Text(if (ui.igLoggedIn) "Tâches" else "Connecter")
                        }
                    }
                }
            }
        }

        item {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("État API PR.SOCIAL", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                    val h = ui.health
                    if (h != null) {
                        Text("API : ${if (h.ok) "En ligne" else "Hors ligne"} (v${h.version}) | Redis : ${if (h.redis) "OK" else "Indisponible"}")
                    } else {
                        Text("Santé API non encore vérifiée")
                    }
                    Text(
                        "Clé API : ${if (ui.apiToken.startsWith("prsa_")) "Configurée (prsa_...)" else "Non configurée"}",
                    )
                    Text(
                        "Session WebView Instagram : ${if (ui.igLoggedIn) "Active" else "Non connectée"}",
                    )
                }
            }
        }

        item {
            Card(
                modifier = Modifier.fillMaxWidth(),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer),
            ) {
                Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Résultats locaux & Gains estimés", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Column {
                            Text("Aujourd'hui", style = MaterialTheme.typography.labelMedium)
                            Text(
                                "${ui.stats.todayCount} tâches • $${String.format(Locale.US, "%.5f", ui.stats.todayEstimatedUsd)}",
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                        Column {
                            Text("Total enregistré", style = MaterialTheme.typography.labelMedium)
                            Text(
                                "${ui.stats.validatedCount} validées • $${String.format(Locale.US, "%.5f", ui.stats.totalEstimatedUsd)}",
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                    Text(
                        "Détail : ${ui.stats.validatedCount} on_check/payées • ${ui.stats.canceledCount} liens morts • ${ui.stats.ignoredCount} ignorées",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    Spacer(Modifier.height(4.dp))
                    Button(onClick = onGoToTasks, modifier = Modifier.fillMaxWidth()) {
                        Text("Exécuter une tâche maintenant")
                    }
                }
            }
        }

        item {
            val confirmedCount = ui.accounts.count { ui.confirms[it.username]?.state == "confirmed" }
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("Flotte Instagram", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                    Text("Comptes liés actifs : ${ui.accounts.size} | Confirmés : $confirmedCount")
                    if (ui.selectedAccount.isNotEmpty()) {
                        val lim = ui.limits[ui.selectedAccount]
                        Text("Compte actif : @${ui.selectedAccount}" + if (lim?.warmup == true) " (Warmup 50%)" else "")
                        if (lim != null) {
                            Text(
                                "Quotas @${ui.selectedAccount} — Follow: ${lim.follow?.day?.used ?: 0}/${lim.follow?.day?.cap ?: 0} j | " +
                                    "Like: ${lim.like?.day?.used ?: 0}/${lim.like?.day?.cap ?: 0} j",
                                style = MaterialTheme.typography.bodySmall,
                            )
                        }
                    }
                }
            }
        }

        item {
            Text("Services Instagram disponibles (${ui.services.size})", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        }
        if (ui.services.isEmpty()) {
            item {
                Text("Aucun service chargé. Vérifiez votre clé API et appuyez sur Actualiser.", style = MaterialTheme.typography.bodySmall)
            }
        } else {
            items(ui.services) { svc ->
                Card(modifier = Modifier.fillMaxWidth()) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(12.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Column {
                            Text("#${svc.serviceId} ${svc.name}", fontWeight = FontWeight.SemiBold)
                            Text("Action: ${svc.action} | Délai: ${svc.delay}s", style = MaterialTheme.typography.bodySmall)
                        }
                        Column {
                            Text("$${svc.reward}", fontWeight = FontWeight.Bold)
                            Text("Dispo: ${svc.available}", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }

        item {
            Text("Derniers résultats (${ui.logs.size})", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        }
        if (ui.logs.isEmpty()) {
            item {
                Text("Aucune tâche exécutée depuis l'application pour le moment.", style = MaterialTheme.typography.bodySmall)
            }
        } else {
            items(ui.logs.take(25)) { log ->
                Card(modifier = Modifier.fillMaxWidth()) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(10.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Column {
                            Text("#${log.orderId} • @${log.account} (${log.action})", fontWeight = FontWeight.Medium)
                            Text(log.timestampIso.take(19).replace('T', ' '), style = MaterialTheme.typography.bodySmall)
                        }
                        Column {
                            Text(log.status, fontWeight = FontWeight.SemiBold)
                            Text("$${log.reward}", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }
    }
}
