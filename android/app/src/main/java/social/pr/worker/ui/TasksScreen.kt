package social.pr.worker.ui

import android.webkit.WebView
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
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
fun TasksScreen(
    ui: UiState,
    onFetchOrder: (serviceId: Int?) -> Unit,
    onCompleteOrder: () -> Unit,
    onCancelOrder: () -> Unit,
    onIgnoreOrder: () -> Unit,
    onOpenLoginWebView: () -> Unit,
    onSessionDetected: () -> Unit,
    onJsFeedback: (String, Boolean) -> Unit,
) {
    var activeWebView by remember { mutableStateOf<WebView?>(null) }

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
                        TextButton(onClick = onOpenLoginWebView) {
                            Text("Connexion Instagram requise dans la WebView → Ouvrir")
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
                                            onJsFeedback("Session Instagram requise : connectez-vous dans la WebView.", true)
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
            PersistentInstagramWebView(
                url = targetUrl,
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
                onWebViewReady = { activeWebView = it },
                onSessionDetected = onSessionDetected,
            )
        } else {
            Card(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f),
            ) {
                Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("WebView Instagram prête", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                    Text("1. Connectez Instagram une seule fois ici (les cookies restent sauvegardés sur votre téléphone).")
                    Text("2. Appuyez sur « Prendre tâche auto » pour charger le post/profil cible.")
                    Text("3. Utilisez « Auto like/follow » (ou cliquez directement dans la page) puis appuyez sur « Valider ».")
                    OutlinedButton(onClick = onOpenLoginWebView) {
                        Text("Ouvrir Instagram (connexion / vérification)")
                    }
                }
            }
        }
    }
}
