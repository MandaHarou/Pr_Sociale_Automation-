package social.pr.worker

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.BarChart
import androidx.compose.material.icons.filled.Group
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import social.pr.worker.ui.AccountsScreen
import social.pr.worker.ui.SettingsScreen
import social.pr.worker.ui.StatsScreen
import social.pr.worker.ui.TasksScreen
import social.pr.worker.ui.WorkerViewModel

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme {
                PRSocialWorkerApp()
            }
        }
    }
}

@Composable
fun PRSocialWorkerApp(vm: WorkerViewModel = viewModel()) {
    val ui by vm.ui.collectAsState()
    var selectedTab by rememberSaveable { mutableIntStateOf(if (ui.apiToken.startsWith("prsa_")) 0 else 3) }

    Scaffold(
        bottomBar = {
            NavigationBar {
                NavigationBarItem(
                    selected = selectedTab == 0,
                    onClick = { selectedTab = 0 },
                    icon = { Icon(Icons.Default.BarChart, contentDescription = "Stats") },
                    label = { Text("Stats") },
                )
                NavigationBarItem(
                    selected = selectedTab == 1,
                    onClick = { selectedTab = 1 },
                    icon = { Icon(Icons.Default.Group, contentDescription = "Comptes") },
                    label = { Text("Comptes") },
                )
                NavigationBarItem(
                    selected = selectedTab == 2,
                    onClick = { selectedTab = 2 },
                    icon = { Icon(Icons.Default.PlayArrow, contentDescription = "Tâches") },
                    label = { Text("Tâches") },
                )
                NavigationBarItem(
                    selected = selectedTab == 3,
                    onClick = { selectedTab = 3 },
                    icon = { Icon(Icons.Default.Settings, contentDescription = "Config") },
                    label = { Text("Config") },
                )
            }
        },
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
        ) {
            if (ui.isLoading) {
                LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
            }
            val banner = ui.bannerMessage
            if (banner != null) {
                Card(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp, vertical = 6.dp),
                    colors = CardDefaults.cardColors(
                        containerColor = if (ui.bannerIsError) MaterialTheme.colorScheme.errorContainer
                        else MaterialTheme.colorScheme.secondaryContainer,
                    ),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 12.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(banner, modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                        TextButton(onClick = { vm.clearBanner() }) {
                            Text("OK")
                        }
                    }
                }
            }

            Box(modifier = Modifier.weight(1f)) {
                when (selectedTab) {
                    0 -> StatsScreen(
                        ui = ui,
                        onRefresh = { vm.refreshAll() },
                        onGoToTasks = { selectedTab = 2 },
                        onGoToAccounts = { selectedTab = 1 },
                        onGoToSettings = { selectedTab = 3 },
                    )
                    1 -> AccountsScreen(
                        ui = ui,
                        onLinkAccount = { u, c -> vm.linkInstagramAccount(u, c) },
                        onUnlinkAccount = { u -> vm.unlinkInstagramAccount(u) },
                        onSelectAccount = { u -> vm.selectAccount(u) },
                        onOpenInstagramLogin = {
                            vm.openInstagramLoginWebView()
                            selectedTab = 2
                        },
                        onImportSessionId = { raw ->
                            vm.importInstagramSessionCookie(raw)
                            selectedTab = 2
                        },
                        onRefresh = { vm.refreshAll() },
                    )
                    2 -> TasksScreen(
                        ui = ui,
                        onFetchOrder = { sid -> vm.fetchNextOrder(sid) },
                        onCompleteOrder = { vm.completeCurrentOrder() },
                        onCancelOrder = { vm.cancelCurrentOrder() },
                        onIgnoreOrder = { vm.ignoreCurrentOrder() },
                        onOpenLoginWebView = { vm.openInstagramLoginWebView() },
                        onImportSessionId = { raw -> vm.importInstagramSessionCookie(raw) },
                        onSessionDetected = { vm.checkInstagramSessionCookie() },
                        onJsFeedback = { msg, err -> vm.showBanner(msg, err) },
                    )
                    else -> SettingsScreen(
                        ui = ui,
                        onAddApiKey = { label, token -> vm.addApiKey(label, token) },
                        onSelectApiKey = { id -> vm.selectApiKey(id) },
                        onDeleteApiKey = { id -> vm.deleteApiKey(id) },
                        onClearLogs = { vm.clearLocalLogs() },
                    )
                }
            }
        }
    }
}
