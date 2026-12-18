package social.pr.worker.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

@Composable
fun AccountsScreen(
    ui: UiState,
    onLinkAccount: (username: String, country: String) -> Unit,
    onUnlinkAccount: (username: String) -> Unit,
    onSelectAccount: (username: String) -> Unit,
    onOpenInstagramLogin: () -> Unit,
    onImportSessionId: (String) -> Unit,
    onRefresh: () -> Unit,
) {
    var usernameInput by remember { mutableStateOf("") }
    var countryInput by remember { mutableStateOf("") }
    var showSessionDialog by remember { mutableStateOf(false) }

    if (showSessionDialog) {
        SessionIdImportDialog(
            onDismiss = { showSessionDialog = false },
            onConfirm = onImportSessionId,
        )
    }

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
                Text("Comptes Instagram", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
                OutlinedButton(onClick = onRefresh, enabled = !ui.isLoading) {
                    Text("Sync")
                }
            }
        }

        item {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Relier un compte Instagram", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                    OutlinedTextField(
                        value = usernameInput,
                        onValueChange = { usernameInput = it },
                        label = { Text("Nom d'utilisateur (@pseudo ou URL IG)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = countryInput,
                        onValueChange = { countryInput = it.take(2) },
                        label = { Text("Code pays ISO-2 (optionnel, ex: FR, US)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Button(
                        onClick = {
                            onLinkAccount(usernameInput, countryInput)
                            usernameInput = ""
                        },
                        enabled = usernameInput.isNotBlank() && !ui.isLoading,
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text("Relier ce compte à PR.SOCIAL")
                    }
                    OutlinedButton(
                        onClick = onOpenInstagramLogin,
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text(
                            if (ui.igLoggedIn) "Session IG WebView active (ouvrir / changer)"
                            else "Connecter Instagram dans l'app (1 fois)",
                        )
                    }
                    TextButton(
                        onClick = { showSessionDialog = true },
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Text("Ou importer directement un cookie sessionid")
                    }
                }
            }
        }

        item {
            Text("Comptes liés (${ui.accounts.size})", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        }

        if (ui.accounts.isEmpty()) {
            item {
                Text("Aucun compte Instagram lié pour cette clé.", style = MaterialTheme.typography.bodySmall)
            }
        } else {
            items(ui.accounts) { acc ->
                val conf = ui.confirms[acc.username]
                val lim = ui.limits[acc.username]
                val isSelected = acc.username == ui.selectedAccount
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Text(
                                "@${acc.username}" + if (isSelected) " (actif)" else "",
                                fontWeight = FontWeight.Bold,
                            )
                            Text("Tâches: ${acc.tasksCompleted}", style = MaterialTheme.typography.bodySmall)
                        }
                        Text(
                            "Check: ${acc.checkStatus} | Confirmation: ${conf?.state ?: if (ui.confirmRequired) "none" else "ok"}",
                            style = MaterialTheme.typography.bodySmall,
                        )
                        if (lim != null) {
                            Text(
                                "Follow: ${lim.follow?.hour?.used ?: 0}/${lim.follow?.hour?.cap ?: 0} h, " +
                                    "${lim.follow?.day?.used ?: 0}/${lim.follow?.day?.cap ?: 0} j | " +
                                    "Like: ${lim.like?.hour?.used ?: 0}/${lim.like?.hour?.cap ?: 0} h, " +
                                    "${lim.like?.day?.used ?: 0}/${lim.like?.day?.cap ?: 0} j",
                                style = MaterialTheme.typography.bodySmall,
                            )
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            if (!isSelected) {
                                OutlinedButton(onClick = { onSelectAccount(acc.username) }) {
                                    Text("Utiliser")
                                }
                            }
                            TextButton(onClick = { onUnlinkAccount(acc.username) }, enabled = !ui.isLoading) {
                                Text("Délier")
                            }
                        }
                    }
                }
            }
        }
    }
}
