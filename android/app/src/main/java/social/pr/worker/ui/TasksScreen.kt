package social.pr.worker.ui

import android.webkit.WebView
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp

@Composable
fun SessionIdImportDialog(
    onDismiss: () -> Unit,
    onConfirm: (String) -> Unit,
) {
    var sessionInput by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Importer cookie sessionid") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    "Si Instagram bloque la connexion dans la WebView, collez votre cookie sessionid (DevTools → Cookies → instagram.com).",
                    style = MaterialTheme.typography.bodySmall,
                )
                OutlinedTextField(
                    value = sessionInput,
                    onValueChange = { sessionInput = it },
                    label = { Text("Valeur sessionid") },
                    singleLine = true,
                    visualTransformation = PasswordVisualTransformation(),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    onConfirm(sessionInput)
                    onDismiss()
                },
                enabled = sessionInput.isNotBlank(),
            ) {
                Text("Importer")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("Annuler")
            }
        },
    )
}

@Composable
fun TasksScreen(
    ui: UiState,
    onFetchOrder: (serviceId: Int?) -> Unit,
    onCompleteOrder: () -> Unit,
    onCancelOrder: () -> Unit,
    onIgnoreOrder: () -> Unit,
    onOpenLoginWebView: () -> Unit,
    onImportSessionId: (String) -> Unit,
    onSessionDetected: () -> Unit,
    onJsFeedback: (String, Boolean) -> Unit,
) {
    var activeWebView by remember { mutableStateOf<WebView?>(null) }
    var reloadToken by remember { mutableIntStateOf(0) }
    var webProgress by remember { mutableIntStateOf(100) }
    var webError by remember { mutableStateOf<String?>(null) }
    var showSessionDialog by remember { mutableStateOf(false) }

    if (showSessionDialog) {
        SessionIdImportDialog(
            onDismiss = { showSessionDialog = false },
            onConfirm = { raw ->
                onImportSessionId(raw)
                reloadToken++
            },
        )
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Card(modifier = Modifier.fillMaxWidth()) {
            Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                val order = ui.currentOrder
                if (order == null) {
                    Text(
                        "Compte actif : ${if (ui.selectedAccount.isNotEmpty()) "@${ui.selectedAccount}" else "aucun"}",
                        fontWeight = FontWeight.SemiBold,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(
                            onClick = { onFetchOrder(null) },
                            enabled = !ui.isLoading && ui.selectedAccount.isNotEmpty(),
                            modifier = Modifier.weight(1f),
                        ) {
                            Text("Prendre tâche auto")
                        }
                        val followSvc = ui.services.firstOrNull { it.action == "follow" }
                        val likeSvc = ui.services.firstOrNull { it.action == "like" }
                        if (followSvc != null) {
                            OutlinedButton(
                                onClick = { onFetchOrder(followSvc.serviceId) },
                                enabled = !ui.isLoading && ui.selectedAccount.isNotEmpty(),
                            ) {
                                Text("Follow")
                            }
                        }
                        if (likeSvc != null) {
                            OutlinedButton(
                                onClick = { onFetchOrder(likeSvc.serviceId) },
                                enabled = !ui.isLoading && ui.selectedAccount.isNotEmpty(),
                            ) {
                                Text("Like")
                            }
                        }
                    }
                    if (!ui.igLoggedIn) {
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            TextButton(onClick = onOpenLoginWebView) {
                                Text("Ouvrir WebView IG")
                            }
                            TextButton(onClick = { showSessionDialog = true }) {
                                Text("Importer sessionid")
                            }
                        }
                    }
                } else {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            if (order.isConfirmPost) "Examen 1er Like (@${order.account})"
                            else "Ordre #${order.orderId} • ${order.action.uppercase()} ($${order.reward})",
                            fontWeight = FontWeight.Bold,
                        )
                        Text(
                            "TTL ${ui.ttlRemainingSec}s",
                            color = if (ui.ttlRemainingSec < 90) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary,
                            fontWeight = FontWeight.SemiBold,
                        )
                    }
                    Text(order.url, style = MaterialTheme.typography.bodySmall, maxLines = 1)

                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        OutlinedButton(
                            onClick = {
                                val wv = activeWebView ?: return@OutlinedButton
                                val script = InstagramJsHelper.buildAssistScript(order.action)
                                wv.evaluateJavascript(script) { rawResult ->
                                    val clean = rawResult?.trim('"') ?: ""
                                    when (clean) {
                                        "CLICKED_LIKE", "ALREADY_LIKED", "CLICKED_FOLLOW", "ALREADY_FOLLOWING" ->
                                            onJsFeedback("Action exécutée dans la WebView ($clean). Appuyez sur Valider.", false)
                                        "BROKEN_LINK" ->
                                            onJsFeedback("Page Instagram indisponible : utilisez Lien mort (/cancel).", true)
                                        "LOGIN_REQUIRED" ->
                                            onJsFeedback("Session Instagram requise : connectez-vous dans la WebView ou importez sessionid.", true)
                                        "ACTION_BLOCKED" ->
                                            onJsFeedback("Blocage temporaire Instagram détecté : utilisez Ignorer.", true)
                                        else ->
                                            onJsFeedback("Bouton non cliqué auto ($clean) : faites-le manuellement dans la WebView.", true)
                                    }
                                }
                            },
                        ) {
                            Text("Auto ${order.action}")
                        }
                        Button(
                            onClick = onCompleteOrder,
                            enabled = !ui.isLoading,
                            modifier = Modifier.weight(1f),
                        ) {
                            Text("Valider")
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedButton(onClick = onCancelOrder, enabled = !ui.isLoading, modifier = Modifier.weight(1f)) {
                            Text("Lien mort (/cancel)")
                        }
                        OutlinedButton(onClick = onIgnoreOrder, enabled = !ui.isLoading, modifier = Modifier.weight(1f)) {
                            Text("Ignorer (/ignore)")
                        }
                    }
                }
            }
        }

        val targetUrl = ui.webViewUrl
        if (targetUrl != null) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                OutlinedButton(
                    onClick = {
                        val wv = activeWebView
                        if (wv != null && wv.canGoBack()) wv.goBack()
                    },
                ) {
                    Text("Retour")
                }
                OutlinedButton(
                    onClick = {
                        webError = null
                        reloadToken++
                    },
                ) {
                    Text("Recharger")
                }
                OutlinedButton(
                    onClick = { showSessionDialog = true },
                    modifier = Modifier.weight(1f),
                ) {
                    Text(if (ui.igLoggedIn) "Session OK (changer)" else "Importer sessionid")
                }
            }

            if (webProgress in 1..99) {
                LinearProgressIndicator(
                    progress = { webProgress / 100f },
                    modifier = Modifier.fillMaxWidth(),
                )
            }

            if (webError != null) {
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 10.dp, vertical = 6.dp),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(webError ?: "", style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f))
                        TextButton(onClick = {
                            webError = null
                            reloadToken++
                        }) {
                            Text("Réessayer")
                        }
                    }
                }
            }

            PersistentInstagramWebView(
                url = targetUrl,
                reloadToken = reloadToken,
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
                onWebViewReady = { activeWebView = it },
                onSessionDetected = onSessionDetected,
                onProgressChanged = { webProgress = it },
                onLoadError = { webError = it },
            )
        } else {
            Card(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
            ) {
                Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("WebView Instagram prête", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                    Text("1. Connectez Instagram une seule fois ici (ou importez directement votre cookie sessionid).")
                    Text("2. Appuyez sur « Prendre tâche auto » pour charger le post/profil cible.")
                    Text("3. Utilisez « Auto like/follow » (ou cliquez directement dans la page) puis appuyez sur « Valider ».")
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(onClick = onOpenLoginWebView) {
                            Text("Ouvrir Instagram")
                        }
                        OutlinedButton(onClick = { showSessionDialog = true }) {
                            Text("Importer sessionid")
                        }
                    }
                }
            }
        }
    }
}
