package social.pr.worker.data

import android.content.Context
import android.content.SharedPreferences
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.util.UUID

data class ApiKeyProfile(
    val id: String,
    val label: String,
    val token: String,
) {
    fun maskedToken(): String {
        val clean = token.trim()
        return if (clean.length <= 10) "prsa_***" else "${clean.take(5)}...${clean.takeLast(4)}"
    }
}

object ApiKeyStoreCodec {
    fun encode(keys: List<ApiKeyProfile>): String {
        val arr = JSONArray()
        for (k in keys) {
            arr.put(
                JSONObject()
                    .put("id", k.id)
                    .put("label", k.label)
                    .put("token", k.token),
            )
        }
        return arr.toString()
    }

    fun decode(raw: String): List<ApiKeyProfile> {
        val arr = try {
            JSONArray(raw)
        } catch (_: Exception) {
            JSONArray()
        }
        return buildList(arr.length()) {
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i)
                if (o != null) {
                    val id = o.optString("id", "")
                    val token = o.optString("token", "").trim()
                    if (id.isNotEmpty() && token.isNotEmpty()) {
                        val label = o.optString("label", "Clé PR.SOCIAL").ifBlank { "Clé PR.SOCIAL" }
                        add(ApiKeyProfile(id = id, label = label, token = token))
                    }
                }
            }
        }
    }

    fun upsert(keys: List<ApiKeyProfile>, label: String, token: String, idGenerator: () -> String = { UUID.randomUUID().toString() }): Pair<List<ApiKeyProfile>, ApiKeyProfile> {
        val cleanToken = token.trim()
        val cleanLabel = label.trim().ifBlank { "Clé ${keys.size + 1}" }
        val existing = keys.firstOrNull { it.token == cleanToken }
        return if (existing != null) {
            val updated = existing.copy(label = cleanLabel)
            keys.map { if (it.id == existing.id) updated else it } to updated
        } else {
            val created = ApiKeyProfile(id = idGenerator(), label = cleanLabel, token = cleanToken)
            (keys + created) to created
        }
    }
}

data class TaskLogEntry(
    val orderId: Long,
    val account: String,
    val action: String,
    val status: String,
    val reward: Double,
    val timestampIso: String,
)

data class DashboardStats(
    val totalCount: Int,
    val validatedCount: Int,
    val canceledCount: Int,
    val ignoredCount: Int,
    val totalEstimatedUsd: Double,
    val todayCount: Int,
    val todayEstimatedUsd: Double,
) {
    companion object {
        fun compute(entries: List<TaskLogEntry>, todayPrefix: String = LocalDate.now().toString()): DashboardStats {
            var validated = 0
            var canceled = 0
            var ignored = 0
            var totalUsd = 0.0
            var todayCount = 0
            var todayUsd = 0.0

            for (e in entries) {
                when (e.status) {
                    "canceled" -> canceled++
                    "ignored" -> ignored++
                    else -> {
                        validated++
                        totalUsd += e.reward
                    }
                }
                if (e.timestampIso.startsWith(todayPrefix)) {
                    todayCount++
                    if (e.status != "canceled" && e.status != "ignored") {
                        todayUsd += e.reward
                    }
                }
            }
            return DashboardStats(
                totalCount = entries.size,
                validatedCount = validated,
                canceledCount = canceled,
                ignoredCount = ignored,
                totalEstimatedUsd = totalUsd,
                todayCount = todayCount,
                todayEstimatedUsd = todayUsd,
            )
        }
    }
}

class LocalStore internal constructor(private val prefs: SharedPreferences) {
    constructor(context: Context) : this(
        context.getSharedPreferences("pr_social_worker_prefs", Context.MODE_PRIVATE),
    )

    fun getApiKeys(): List<ApiKeyProfile> {
        val stored = ApiKeyStoreCodec.decode(prefs.getString(KEY_API_KEYS, "[]") ?: "[]")
        if (stored.isNotEmpty()) return stored
        val legacy = (prefs.getString(KEY_TOKEN, "") ?: "").trim()
        if (legacy.startsWith("prsa_")) {
            val migrated = listOf(ApiKeyProfile(id = "default", label = "Clé principale", token = legacy))
            prefs.edit()
                .putString(KEY_API_KEYS, ApiKeyStoreCodec.encode(migrated))
                .putString(KEY_ACTIVE_KEY_ID, "default")
                .apply()
            return migrated
        }
        return emptyList()
    }

    fun getActiveKeyId(): String {
        val keys = getApiKeys()
        val active = prefs.getString(KEY_ACTIVE_KEY_ID, "") ?: ""
        return keys.firstOrNull { it.id == active }?.id ?: keys.firstOrNull()?.id.orEmpty()
    }

    fun getApiToken(): String {
        val keys = getApiKeys()
        val activeId = getActiveKeyId()
        return keys.firstOrNull { it.id == activeId }?.token ?: (prefs.getString(KEY_TOKEN, "") ?: "")
    }

    fun addApiKey(label: String, token: String): ApiKeyProfile {
        val (updated, created) = ApiKeyStoreCodec.upsert(getApiKeys(), label, token)
        prefs.edit()
            .putString(KEY_API_KEYS, ApiKeyStoreCodec.encode(updated))
            .putString(KEY_ACTIVE_KEY_ID, created.id)
            .putString(KEY_TOKEN, created.token)
            .apply()
        return created
    }

    fun selectApiKey(id: String): ApiKeyProfile? {
        val keys = getApiKeys()
        val match = keys.firstOrNull { it.id == id } ?: return null
        prefs.edit()
            .putString(KEY_ACTIVE_KEY_ID, match.id)
            .putString(KEY_TOKEN, match.token)
            .apply()
        return match
    }

    fun deleteApiKey(id: String) {
        val remaining = getApiKeys().filterNot { it.id == id }
        val nextActive = remaining.firstOrNull()
        prefs.edit()
            .putString(KEY_API_KEYS, ApiKeyStoreCodec.encode(remaining))
            .putString(KEY_ACTIVE_KEY_ID, nextActive?.id ?: "")
            .putString(KEY_TOKEN, nextActive?.token ?: "")
            .apply()
    }

    fun saveApiToken(token: String) {
        addApiKey("Clé principale", token)
    }

    fun getSelectedAccount(): String = prefs.getString(KEY_SELECTED_ACCOUNT, "") ?: ""

    fun saveSelectedAccount(username: String) {
        prefs.edit().putString(KEY_SELECTED_ACCOUNT, username).apply()
    }

    fun getLogs(): List<TaskLogEntry> {
        val raw = prefs.getString(KEY_LOGS, "[]") ?: "[]"
        val arr = try {
            JSONArray(raw)
        } catch (_: Exception) {
            JSONArray()
        }
        return buildList(arr.length()) {
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                add(
                    TaskLogEntry(
                        orderId = o.optLong("order_id", 0L),
                        account = o.optString("account", ""),
                        action = o.optString("action", ""),
                        status = o.optString("status", ""),
                        reward = o.optDouble("reward", 0.0),
                        timestampIso = o.optString("ts", ""),
                    ),
                )
            }
        }
    }

    fun appendLog(orderId: Long, account: String, action: String, status: String, reward: Double) {
        val current = getLogs().toMutableList()
        current.add(
            0,
            TaskLogEntry(
                orderId = orderId,
                account = account,
                action = action,
                status = status,
                reward = reward,
                timestampIso = Instant.now().toString(),
            ),
        )
        val trimmed = current.take(300)
        val arr = JSONArray()
        for (item in trimmed) {
            arr.put(
                JSONObject()
                    .put("order_id", item.orderId)
                    .put("account", item.account)
                    .put("action", item.action)
                    .put("status", item.status)
                    .put("reward", item.reward)
                    .put("ts", item.timestampIso),
            )
        }
        prefs.edit().putString(KEY_LOGS, arr.toString()).apply()
    }

    fun clearLogs() {
        prefs.edit().putString(KEY_LOGS, "[]").apply()
    }

    companion object {
        private const val KEY_TOKEN = "api_token"
        private const val KEY_API_KEYS = "api_keys_json"
        private const val KEY_ACTIVE_KEY_ID = "active_api_key_id"
        private const val KEY_SELECTED_ACCOUNT = "selected_account"
        private const val KEY_LOGS = "task_logs"
    }
}
