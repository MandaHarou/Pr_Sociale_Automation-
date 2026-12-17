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
import androidx.compose.material3.CardDefaults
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
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp

@Composable
fun SettingsScreen(
    ui: UiState,
    onAddApiKey: (label: String, token: String) -> Unit,
    onSelectApiKey: (id: String) -> Unit,
    onDeleteApiKey: (id: String) -> Unit,
    onClearLogs: () -> Unit,
) {
    var labelInput by remember { mutableStateOf("") }
    var tokenInput by remember { mutableStateOf("") }
    var showToken by remember { mutableStateOf(false) }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Text("Configuration & Clés API", style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        }

        item {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Add API Key (PR.SOCIAL)", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                    Text(
                        "Chaque utilisateur saisit sa propre clé API prsa_... (obtenue via Support PR.SOCIAL, sujet API key).",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    OutlinedTextField(
                        value = labelInput,
                        onValueChange = { labelInput = it },
                        label = { Text("Nom du profil (optionnel, ex: Mon compte)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = tokenInput,
                        onValueChange = { tokenInput = it },
                        label = { Text("Clé API (prsa_...)") },
                        singleLine = true,
                        visualTransformation = if (showToken) VisualTransformation.None else PasswordVisualTransformation(),
                        modifier = Modifier.fillMaxWidth(),
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedButton(onClick = { showToken = !showToken }) {
                            Text(if (showToken) "Masquer" else "Afficher")
                        }
                        Button(
                            onClick = {
                                onAddApiKey(labelInput, tokenInput)
                                labelInput = ""
                                tokenInput = ""
                            },
                            enabled = tokenInput.isNotBlank() && !ui.isLoading,
                            modifier = Modifier.weight(1f),
                        ) {
                            Text("Add API Key")
                        }
                    }
                }
            }
        }

        item {
            Text("Clés API enregistrées (${ui.apiKeys.size})", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        }

        if (ui.apiKeys.isEmpty()) {
            item {
                Text("Aucune clé API enregistrée sur cet appareil.", style = MaterialTheme.typography.bodySmall)
            }
        } else {
            items(ui.apiKeys, key = { it.id }) { itemKey ->
                val isActive = itemKey.id == ui.activeKeyId
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = if (isActive) {
                        CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)
                    } else {
                        CardDefaults.cardColors()
                    },
                ) {
                    Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Text(
                                itemKey.label + if (isActive) " (Active)" else "",
                                fontWeight = FontWeight.Bold,
                            )
                            Text(itemKey.maskedToken(), style = MaterialTheme.typography.bodySmall)
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            if (!isActive) {
                                OutlinedButton(onClick = { onSelectApiKey(itemKey.id) }, enabled = !ui.isLoading) {
                                    Text("Utiliser")
                                }
                            }
                            TextButton(onClick = { onDeleteApiKey(itemKey.id) }, enabled = !ui.isLoading) {
                                Text("Supprimer")
                            }
                        }
                    }
                }
            }
        }

        item {
            Card(modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Tout ce que vous pouvez faire avec l'app", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                    Text("1. Add API Key : ajoutez ou changez de clé prsa_... à tout moment.")
                    Text("2. Onglet Comptes : reliez vos comptes Instagram publics, suivez check_status, confirmation et quotas.")
                    Text("3. Connecter Instagram une seule fois dans la WebView intégrée (session persistante).")
                    Text("4. Onglet Tâches : prenez un ordre, exécutez le like/follow et validez sous 600 s (/check) ou libérez (/cancel, /ignore).")
                    Text("5. Onglet Stats : suivez les services ouverts, les tâches et les gains estimés (paiement après vérification 'on_check', retrait après gel 24–48 h UTC).")
                }
            }
        }

        item {
            OutlinedButton(
                onClick = onClearLogs,
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text("Effacer l'historique local des résultats")
            }
        }
    }
}
