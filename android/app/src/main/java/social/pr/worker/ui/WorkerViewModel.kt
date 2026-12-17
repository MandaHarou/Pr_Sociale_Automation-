package social.pr.worker.ui

import android.app.Application
import android.webkit.CookieManager
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import social.pr.worker.data.AccountLimits
import social.pr.worker.data.ApiHealth
import social.pr.worker.data.ApiKeyProfile
import social.pr.worker.data.ConfirmInfo
import social.pr.worker.data.DashboardStats
import social.pr.worker.data.LinkedAccount
import social.pr.worker.data.LocalStore
import social.pr.worker.data.PRSocialApi
import social.pr.worker.data.PRSocialApiException
import social.pr.worker.data.ServiceItem
import social.pr.worker.data.TaskLogEntry
import social.pr.worker.data.WorkerOrder

data class UiState(
    val apiToken: String = "",
    val apiKeys: List<ApiKeyProfile> = emptyList(),
    val activeKeyId: String = "",
    val selectedAccount: String = "",
    val isLoading: Boolean = false,
    val bannerMessage: String? = null,
    val bannerIsError: Boolean = false,
    val health: ApiHealth? = null,
    val services: List<ServiceItem> = emptyList(),
    val accounts: List<LinkedAccount> = emptyList(),
    val confirmRequired: Boolean = true,
    val confirms: Map<String, ConfirmInfo> = emptyMap(),
    val limits: Map<String, AccountLimits> = emptyMap(),
    val logs: List<TaskLogEntry> = emptyList(),
    val stats: DashboardStats = DashboardStats(0, 0, 0, 0, 0.0, 0, 0.0),
    val currentOrder: WorkerOrder? = null,
    val ttlRemainingSec: Int = 0,
    val webViewUrl: String? = null,
    val igLoggedIn: Boolean = false,
)

class WorkerViewModel(application: Application) : AndroidViewModel(application) {
    private val store = LocalStore(application)
    private val api = PRSocialApi()

    private val _ui = MutableStateFlow(
        UiState(
            apiToken = store.getApiToken(),
            apiKeys = store.getApiKeys(),
            activeKeyId = store.getActiveKeyId(),
            selectedAccount = store.getSelectedAccount(),
            logs = store.getLogs(),
            stats = DashboardStats.compute(store.getLogs()),
            igLoggedIn = checkInstagramSessionCookie(),
        ),
    )
    val ui: StateFlow<UiState> = _ui.asStateFlow()

    private var ttlJob: Job? = null

    init {
        if (store.getApiToken().startsWith("prsa_")) {
            refreshAll()
        } else {
            refreshHealthOnly()
        }
    }

    fun clearBanner() {
        _ui.update { it.copy(bannerMessage = null, bannerIsError = false) }
    }

    fun checkInstagramSessionCookie(): Boolean {
        val cookies = try {
            CookieManager.getInstance().getCookie("https://www.instagram.com/") ?: ""
        } catch (_: Exception) {
            ""
        }
        val active = cookies.contains("sessionid=")
        _ui.update { it.copy(igLoggedIn = active) }
        return active
    }

    fun saveTokenAndRefresh(newToken: String) {
        addApiKey("Clé principale", newToken)
    }

    fun addApiKey(label: String, newToken: String) {
        val clean = newToken.trim()
        if (!clean.startsWith("prsa_")) {
            showBanner("La clé API doit commencer par prsa_", isError = true)
            return
        }
        val created = store.addApiKey(label, clean)
        ttlJob?.cancel()
        _ui.update {
            it.copy(
                apiToken = created.token,
                apiKeys = store.getApiKeys(),
                activeKeyId = created.id,
                currentOrder = null,
                ttlRemainingSec = 0,
            )
        }
        showBanner("Clé API '${created.label}' ajoutée et activée.", isError = false)
        refreshAll()
    }

    fun selectApiKey(id: String) {
        val chosen = store.selectApiKey(id) ?: return
        ttlJob?.cancel()
        _ui.update {
            it.copy(
                apiToken = chosen.token,
                apiKeys = store.getApiKeys(),
                activeKeyId = chosen.id,
                selectedAccount = "",
                accounts = emptyList(),
                confirms = emptyMap(),
                limits = emptyMap(),
                currentOrder = null,
                ttlRemainingSec = 0,
            )
        }
        showBanner("Clé active : '${chosen.label}' (${chosen.maskedToken()}).", isError = false)
        refreshAll()
    }

    fun deleteApiKey(id: String) {
        store.deleteApiKey(id)
        ttlJob?.cancel()
        val nextToken = store.getApiToken()
        _ui.update {
            it.copy(
                apiToken = nextToken,
                apiKeys = store.getApiKeys(),
                activeKeyId = store.getActiveKeyId(),
                selectedAccount = "",
                accounts = emptyList(),
                confirms = emptyMap(),
                limits = emptyMap(),
                currentOrder = null,
                ttlRemainingSec = 0,
            )
        }
        if (nextToken.startsWith("prsa_")) {
            refreshAll()
        } else {
            showBanner("Clé supprimée. Ajoutez une nouvelle clé API.", isError = false)
        }
    }

    fun selectAccount(username: String) {
        store.saveSelectedAccount(username)
        _ui.update { it.copy(selectedAccount = username) }
    }

    fun refreshHealthOnly() {
        viewModelScope.launch {
            runCatching {
                withContext(Dispatchers.IO) { api.health() }
            }.onSuccess { h ->
                _ui.update { it.copy(health = h) }
            }.onFailure { e ->
                showBanner("Santé API indisponible : ${e.message}", isError = true)
            }
        }
    }

    fun refreshAll() {
        val token = _ui.value.apiToken.trim()
        if (!token.startsWith("prsa_")) {
            showBanner("Configurez d'abord votre clé PRSA_TOKEN dans l'onglet Config.", isError = true)
            return
        }
        viewModelScope.launch {
            _ui.update { it.copy(isLoading = true) }
            try {
                val (h, svcs, accs, conf, lims) = withContext(Dispatchers.IO) {
                    val health = api.health()
                    val services = api.services(token)
                    val accounts = api.listInstagramAccounts(token)
                    val confirmPair = api.confirmStatus(token)
                    val limitsMap = api.allInstagramLimits(token)
                    Tuple5(health, services, accounts, confirmPair, limitsMap)
                }
                val chosen = _ui.value.selectedAccount.takeIf { sel -> accs.any { it.username == sel } }
                    ?: accs.firstOrNull()?.username.orEmpty()
                if (chosen.isNotEmpty()) {
                    store.saveSelectedAccount(chosen)
                }
                _ui.update {
                    it.copy(
                        isLoading = false,
                        health = h,
                        services = svcs.filter { s -> s.platform == "instagram" }
                            .sortedWith(compareByDescending<ServiceItem> { s -> s.available > 0 }.thenByDescending { s -> s.reward }),
                        accounts = accs,
                        selectedAccount = chosen,
                        confirmRequired = conf.first,
                        confirms = conf.second,
                        limits = lims,
                        igLoggedIn = checkInstagramSessionCookie(),
                    )
                }
            } catch (e: PRSocialApiException) {
                _ui.update { it.copy(isLoading = false) }
                showBanner(formatApiError(e), isError = true)
            } catch (e: Exception) {
                _ui.update { it.copy(isLoading = false) }
                showBanner("Erreur réseau : ${e.message}", isError = true)
            }
        }
    }

    fun linkInstagramAccount(rawUsername: String, country: String) {
        val token = _ui.value.apiToken.trim()
        if (!token.startsWith("prsa_")) {
            showBanner("Clé API manquante dans Config.", isError = true)
            return
        }
        viewModelScope.launch {
            _ui.update { it.copy(isLoading = true) }
            try {
                val clean = PRSocialApi.normalizeInstagramUsername(rawUsername)
                val res = withContext(Dispatchers.IO) {
                    api.addInstagramAccount(token, clean, country.ifBlank { null })
                }
                val msg = buildString {
                    append("Compte @$clean traité : ")
                    append("ajoutés=${res.added}, réactivés=${res.reactivated}, déjà liés=${res.alreadyYours}")
                    if (res.checkQueued > 0) append(", vérif en file=${res.checkQueued}")
                    if (res.taken.isNotEmpty()) append(" | Pris par un autre opérateur: ${res.taken}")
                    if (res.onSite.isNotEmpty()) append(" | Déjà lié sur le site: ${res.onSite}")
                    if (res.limitReached.isNotEmpty()) append(" | Limite atteinte (${res.maxAccounts})")
                    if (res.invalid.isNotEmpty()) append(" | Invalide: ${res.invalid}")
                }
                val hasIssue = res.taken.isNotEmpty() || res.onSite.isNotEmpty() ||
                    res.limitReached.isNotEmpty() || res.invalid.isNotEmpty()
                store.saveSelectedAccount(clean)
                _ui.update { it.copy(isLoading = false, selectedAccount = clean) }
                showBanner(msg, isError = hasIssue)
                refreshAll()
            } catch (e: IllegalArgumentException) {
                _ui.update { it.copy(isLoading = false) }
                showBanner(e.message ?: "Nom Instagram invalide", isError = true)
            } catch (e: PRSocialApiException) {
                _ui.update { it.copy(isLoading = false) }
                showBanner(formatApiError(e), isError = true)
            }
        }
    }

    fun unlinkInstagramAccount(username: String) {
        val token = _ui.value.apiToken.trim()
        if (!token.startsWith("prsa_")) return
        viewModelScope.launch {
            _ui.update { it.copy(isLoading = true) }
            try {
                val res = withContext(Dispatchers.IO) { api.unlinkInstagramAccount(token, username) }
                val msg = when {
                    res.returnNeeded.isNotEmpty() -> {
                        val (u, sum) = res.returnNeeded.first()
                        "Retour requis pour @$u ($$sum) dans Dashboard → Return avant déliement."
                    }
                    res.checking.isNotEmpty() -> "Vérification en cours pour @$username — réessayez dans quelques minutes."
                    else -> "Compte @$username délié (${res.unlinked})."
                }
                _ui.update { it.copy(isLoading = false) }
                showBanner(msg, isError = res.returnNeeded.isNotEmpty())
                refreshAll()
            } catch (e: PRSocialApiException) {
                _ui.update { it.copy(isLoading = false) }
                showBanner(formatApiError(e), isError = true)
            }
        }
    }

    fun openInstagramLoginWebView() {
        _ui.update {
            it.copy(
                currentOrder = null,
                webViewUrl = "https://www.instagram.com/accounts/login/",
            )
        }
    }

    fun fetchNextOrder(preferredServiceId: Int? = null) {
        val state = _ui.value
        val token = state.apiToken.trim()
        val account = state.selectedAccount.trim()
        if (!token.startsWith("prsa_")) {
            showBanner("Configurez votre clé API dans Config.", isError = true)
            return
        }
        if (account.isEmpty()) {
            showBanner("Ajoutez ou sélectionnez d'abord un compte Instagram dans Comptes.", isError = true)
            return
        }

        viewModelScope.launch {
            _ui.update { it.copy(isLoading = true) }
            try {
                val confirmInfo = state.confirms[account]
                val needsConfirm = state.confirmRequired && confirmInfo?.state != "confirmed"

                if (needsConfirm && confirmInfo?.state == "checking") {
                    _ui.update { it.copy(isLoading = false) }
                    showBanner("Confirmation en cours de vérification (~${confirmInfo.retryAfter ?: 60}s).", isError = false)
                    return@launch
                }

                val likeService = state.services.firstOrNull { it.action == "like" }
                val targetService = when {
                    needsConfirm -> likeService ?: ServiceItem(2, "Like on Instagram", "instagram", "like", 0.00036, 1, 15)
                    preferredServiceId != null -> state.services.firstOrNull { it.serviceId == preferredServiceId }
                    else -> state.services.firstOrNull { it.available > 0 } ?: state.services.firstOrNull()
                }

                if (targetService == null) {
                    _ui.update { it.copy(isLoading = false) }
                    showBanner("Aucun service Instagram ouvert actuellement.", isError = true)
                    return@launch
                }

                val order = withContext(Dispatchers.IO) {
                    if (needsConfirm && confirmInfo?.state == "waiting" && !confirmInfo.postUrl.isNullOrEmpty()) {
                        WorkerOrder(
                            orderId = 0L,
                            url = confirmInfo.postUrl,
                            serviceId = targetService.serviceId,
                            action = "like",
                            reward = 0.0,
                            retryAfter = 15,
                            account = account,
                            isConfirmPost = true,
                        )
                    } else {
                        try {
                            api.getOrder(token, targetService.serviceId, account, fallbackAction = targetService.action)
                        } catch (e: PRSocialApiException) {
                            if (needsConfirm && (e.code == "empty" || e.code == "account_not_confirmed")) {
                                val (_, map) = api.confirmStatus(token, usernames = listOf(account), post = true, fresh = true)
                                val url = map[account]?.postUrl
                                    ?: throw PRSocialApiException("confirm_unavailable", 200, detail = "Aucun post de confirmation disponible")
                                WorkerOrder(
                                    orderId = 0L,
                                    url = url,
                                    serviceId = targetService.serviceId,
                                    action = "like",
                                    reward = 0.0,
                                    retryAfter = 15,
                                    account = account,
                                    isConfirmPost = true,
                                )
                            } else {
                                throw e
                            }
                        }
                    }
                }

                _ui.update {
                    it.copy(
                        isLoading = false,
                        currentOrder = order,
                        webViewUrl = order.url,
                    )
                }
                startTtlCountdown(600)
                showBanner(
                    if (order.isConfirmPost) "Post d'examen chargé pour @$account. Likez-le puis validez."
                    else "Ordre #${order.orderId} (${order.action}, $${order.reward}) prêt pour @$account.",
                    isError = false,
                )
            } catch (e: PRSocialApiException) {
                _ui.update { it.copy(isLoading = false) }
                showBanner(formatApiError(e), isError = true)
            }
        }
    }

    fun completeCurrentOrder() {
        val order = _ui.value.currentOrder ?: return
        val token = _ui.value.apiToken.trim()
        if (order.isConfirmPost) {
            store.appendLog(0L, order.account, "like_confirm_post", "on_check", 0.0)
            finishOrderUi("Like d'examen envoyé pour @${order.account} (vérification ~60 s).")
            refreshAll()
            return
        }
        viewModelScope.launch {
            _ui.update { it.copy(isLoading = true) }
            try {
                val res = withContext(Dispatchers.IO) { api.checkOrder(token, order.orderId, order.account) }
                val finalReward = if (res.reward > 0) res.reward else order.reward
                store.appendLog(order.orderId, order.account, order.action, res.status, finalReward)
                finishOrderUi("Ordre #${order.orderId} validé (${res.status}, $$finalReward).")
                refreshAll()
            } catch (e: PRSocialApiException) {
                _ui.update { it.copy(isLoading = false) }
                showBanner(formatApiError(e), isError = true)
            }
        }
    }

    fun cancelCurrentOrder() {
        val order = _ui.value.currentOrder ?: return
        val token = _ui.value.apiToken.trim()
        if (order.isConfirmPost) {
            finishOrderUi("Post de confirmation fermé.", isError = false)
            return
        }
        viewModelScope.launch {
            _ui.update { it.copy(isLoading = true) }
            try {
                withContext(Dispatchers.IO) { api.cancelOrder(token, order.orderId, order.account) }
                store.appendLog(order.orderId, order.account, order.action, "canceled", 0.0)
                finishOrderUi("Ordre #${order.orderId} signalé lien mort (/cancel).")
            } catch (e: PRSocialApiException) {
                _ui.update { it.copy(isLoading = false) }
                showBanner(formatApiError(e), isError = true)
            }
        }
    }

    fun ignoreCurrentOrder() {
        val order = _ui.value.currentOrder ?: return
        val token = _ui.value.apiToken.trim()
        if (order.isConfirmPost) {
            finishOrderUi("Post de confirmation ignoré.", isError = false)
            return
        }
        viewModelScope.launch {
            _ui.update { it.copy(isLoading = true) }
            try {
                withContext(Dispatchers.IO) { api.ignoreOrder(token, order.orderId, order.account) }
                store.appendLog(order.orderId, order.account, order.action, "ignored", 0.0)
                finishOrderUi("Ordre #${order.orderId} libéré (/ignore).")
            } catch (e: PRSocialApiException) {
                _ui.update { it.copy(isLoading = false) }
                showBanner(formatApiError(e), isError = true)
            }
        }
    }

    fun clearLocalLogs() {
        store.clearLogs()
        _ui.update {
            it.copy(
                logs = emptyList(),
                stats = DashboardStats.compute(emptyList()),
            )
        }
        showBanner("Historique local effacé.", isError = false)
    }

    fun showBanner(message: String, isError: Boolean) {
        _ui.update { it.copy(bannerMessage = message, bannerIsError = isError) }
    }

    private fun finishOrderUi(message: String, isError: Boolean = false) {
        ttlJob?.cancel()
        val updatedLogs = store.getLogs()
        _ui.update {
            it.copy(
                isLoading = false,
                currentOrder = null,
                ttlRemainingSec = 0,
                logs = updatedLogs,
                stats = DashboardStats.compute(updatedLogs),
            )
        }
        showBanner(message, isError = isError)
    }

    private fun startTtlCountdown(seconds: Int) {
        ttlJob?.cancel()
        ttlJob = viewModelScope.launch {
            var remaining = seconds
            while (remaining >= 0) {
                _ui.update { it.copy(ttlRemainingSec = remaining) }
                if (remaining == 0) break
                delay(1_000L)
                remaining--
            }
        }
    }

    private fun formatApiError(e: PRSocialApiException): String = when (e.code) {
        "api_token_invalid" -> "Clé API invalide ou révoquée (vérifiez dans Config)."
        "empty" -> "Aucun ordre disponible pour ce compte actuellement (attente ${e.retryAfter ?: 60}s)."
        "flood" -> "Limite de rythme atteinte : attendez ${e.retryAfter ?: 15}s."
        "account_not_confirmed" -> "Compte non confirmé : effectuez d'abord le 1er like d'examen."
        "account_check_pending" -> "Profil en cours de vérification côté PR.SOCIAL."
        "account_check_failed" -> "Profil rejeté par le contrôle qualité (compte privé, absent ou critères insuffisants)."
        "account_limit", "account_paused" -> "Compte au repos/plafond atteint : réessayez dans ${e.retryAfter ?: 60}s."
        "platform_not_allowed" -> "Votre clé API n'est pas autorisée pour Instagram."
        "order_not_taken" -> "Assignation expirée (> 600s) ou déjà traitée."
        else -> e.message ?: e.code
    }
}

private data class Tuple5<A, B, C, D, E>(
    val first: A,
    val second: B,
    val third: C,
    val fourth: D,
    val fifth: E,
)
