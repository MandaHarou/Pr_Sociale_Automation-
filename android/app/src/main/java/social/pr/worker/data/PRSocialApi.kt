package social.pr.worker.data

import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.io.OutputStreamWriter
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.net.URLEncoder
import java.nio.charset.StandardCharsets

data class ApiHealth(
    val ok: Boolean,
    val service: String,
    val version: String,
    val redis: Boolean,
)

data class ServiceItem(
    val serviceId: Int,
    val name: String,
    val platform: String,
    val action: String,
    val reward: Double,
    val available: Int,
    val delay: Int,
)

data class AccountQuota(
    val used: Int,
    val cap: Int,
)

data class ActionLimit(
    val hour: AccountQuota,
    val day: AccountQuota,
    val wait: Int,
    val limit: String?,
)

data class AccountLimits(
    val username: String,
    val follow: ActionLimit?,
    val like: ActionLimit?,
    val warmup: Boolean,
    val restUntil: String?,
)

data class ConfirmInfo(
    val username: String,
    val state: String,
    val how: String?,
    val retryAfter: Int?,
    val postUrl: String?,
    val until: String?,
    val confirmedAt: String?,
)

data class LinkedAccount(
    val id: Long,
    val platform: String,
    val username: String,
    val status: String,
    val checkStatus: String,
    val checkReason: String?,
    val tasksCompleted: Int,
    val followers: Int?,
    val posts: Int?,
    val lastTaskAt: String?,
)

data class AddAccountsResult(
    val added: Int,
    val reactivated: Int,
    val alreadyYours: Int,
    val checkQueued: Int,
    val totalActive: Int,
    val maxAccounts: Int,
    val taken: List<String>,
    val invalid: List<String>,
    val limitReached: List<String>,
    val onSite: List<String>,
)

data class UnlinkResult(
    val unlinked: Int,
    val notFound: List<String>,
    val checking: List<String>,
    val returnNeeded: List<Pair<String, Double>>,
)

data class WorkerOrder(
    val orderId: Long,
    val url: String,
    val serviceId: Int,
    val action: String,
    val reward: Double,
    val retryAfter: Int,
    val account: String,
    val isConfirmPost: Boolean = false,
)

data class CheckResult(
    val ok: Boolean,
    val status: String,
    val reward: Double,
)

class PRSocialApiException(
    val code: String,
    val statusCode: Int,
    val retryAfter: Int? = null,
    val detail: String = "",
) : Exception("PR.SOCIAL API [$code] (HTTP $statusCode)" + if (detail.isNotEmpty()) ": $detail" else "")

interface HttpTransport {
    fun execute(
        method: String,
        url: String,
        jsonBody: String? = null,
    ): Pair<Int, String>
}

object UrlConnectionTransport : HttpTransport {
    override fun execute(method: String, url: String, jsonBody: String?): Pair<Int, String> {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 20_000
            readTimeout = 30_000
            setRequestProperty("Accept", "application/json")
            if (jsonBody != null) {
                doOutput = true
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
            }
        }
        return try {
            if (jsonBody != null) {
                OutputStreamWriter(conn.outputStream, StandardCharsets.UTF_8).use { it.write(jsonBody) }
            }
            val code = conn.responseCode
            val stream = if (code >= 400) conn.errorStream ?: conn.inputStream else conn.inputStream
            val body = stream?.let {
                BufferedReader(InputStreamReader(it, StandardCharsets.UTF_8)).use { br -> br.readText() }
            } ?: "{}"
            code to body
        } finally {
            conn.disconnect()
        }
    }
}

class PRSocialApi(
    private val baseUrl: String = "https://api.pr.social/api/v1",
    private val transport: HttpTransport = UrlConnectionTransport,
) {
    companion object {
        private val IG_USERNAME_REGEX = Regex("^[a-z0-9][a-z0-9._]{0,29}$")

        fun normalizeInstagramUsername(raw: String): String {
            var value = raw.trim()
            if (value.startsWith("http://") || value.startsWith("https://")) {
                val path = try {
                    URI(value).path ?: ""
                } catch (_: Exception) {
                    throw IllegalArgumentException("URL de profil invalide")
                }
                val segments = path.split('/').filter { it.isNotBlank() }
                require(segments.isNotEmpty()) { "URL de profil invalide" }
                value = segments.last()
            }
            value = value.removePrefix("@").lowercase()
            require(value.isNotEmpty() && value.length <= 30 && IG_USERNAME_REGEX.matches(value)) {
                "Nom Instagram invalide (caractères autorisés : a-z, 0-9, . et _, max 30)"
            }
            return value
        }
    }

    private fun buildUrl(endpoint: String, params: Map<String, String>): String {
        val base = baseUrl.trimEnd('/') + endpoint
        if (params.isEmpty()) return base
        val qs = params.entries.joinToString("&") { (k, v) ->
            "${URLEncoder.encode(k, "UTF-8")}=${URLEncoder.encode(v, "UTF-8")}"
        }
        return "$base?$qs"
    }

    private fun requestJson(
        method: String,
        endpoint: String,
        token: String? = null,
        params: Map<String, String> = emptyMap(),
        body: JSONObject? = null,
    ): JSONObject {
        val query = LinkedHashMap<String, String>(params)
        if (token != null) {
            val clean = token.trim()
            if (!clean.startsWith("prsa_")) {
                throw PRSocialApiException("api_token_invalid", 200, detail = "La clé doit commencer par prsa_")
            }
            query["api_token"] = clean
        }

        val url = buildUrl(endpoint, query)
        val (statusCode, rawBody) = try {
            transport.execute(method, url, body?.toString())
        } catch (e: Exception) {
            // Never propagate raw URL (which carries api_token) in exceptions.
            throw PRSocialApiException(
                code = "network_error",
                statusCode = 0,
                detail = e.javaClass.simpleName,
            )
        }

        val json = try {
            JSONObject(rawBody)
        } catch (_: Exception) {
            throw PRSocialApiException("invalid_json_response", statusCode, detail = rawBody.take(120))
        }

        val err = json.optString("error", "")
        if (statusCode == 429) {
            val retry = if (json.has("retry_after")) json.optInt("retry_after", 5) else 5
            throw PRSocialApiException(err.ifEmpty { "flood" }, 429, retryAfter = retry)
        }
        if (statusCode >= 500) {
            throw PRSocialApiException(err.ifEmpty { "server_error" }, statusCode)
        }
        if (statusCode >= 400) {
            throw PRSocialApiException(err.ifEmpty { "http_error" }, statusCode)
        }
        if (err.isNotEmpty()) {
            val retry = if (json.has("retry_after") && !json.isNull("retry_after")) json.optInt("retry_after") else null
            throw PRSocialApiException(err, statusCode, retryAfter = retry)
        }
        return json
    }

    fun health(): ApiHealth {
        val j = requestJson("GET", "/health")
        return ApiHealth(
            ok = j.optBoolean("ok", false),
            service = j.optString("service", "PR.SOCIAL Worker API"),
            version = j.optString("version", ""),
            redis = j.optBoolean("redis", false),
        )
    }

    fun services(token: String): List<ServiceItem> {
        val j = requestJson("GET", "/services", token = token)
        val arr = j.optJSONArray("services") ?: JSONArray()
        val items = ArrayList<ServiceItem>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            items.add(
                ServiceItem(
                    serviceId = o.optInt("service_id"),
                    name = o.optString("name", ""),
                    platform = o.optString("platform", ""),
                    action = o.optString("action", ""),
                    reward = o.optDouble("reward", 0.0),
                    available = o.optInt("available", 0),
                    delay = o.optInt("delay", 15),
                ),
            )
        }
        return items
    }

    fun listInstagramAccounts(token: String, status: String = "active"): List<LinkedAccount> {
        val result = mutableListOf<LinkedAccount>()
        var page = 1
        while (true) {
            val j = requestJson(
                "GET",
                "/accounts",
                token = token,
                params = mapOf("platform" to "instagram", "status" to status, "page" to page.toString(), "limit" to "500"),
            )
            val arr = j.optJSONArray("accounts") ?: JSONArray()
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                result.add(
                    LinkedAccount(
                        id = o.optLong("id", 0L),
                        platform = o.optString("platform", "instagram"),
                        username = o.optString("username", ""),
                        status = o.optString("status", "active"),
                        checkStatus = o.optString("check_status", "none"),
                        checkReason = o.optString("check_reason", "").ifEmpty { null },
                        tasksCompleted = o.optInt("tasks_completed", 0),
                        followers = if (o.isNull("followers")) null else o.optInt("followers"),
                        posts = if (o.isNull("posts")) null else o.optInt("posts"),
                        lastTaskAt = o.optString("last_task_at", "").ifEmpty { null },
                    ),
                )
            }
            val total = j.optInt("total", result.size)
            if (arr.length() == 0 || result.size >= total) break
            page++
        }
        return result
    }

    fun addInstagramAccount(token: String, rawUsername: String, country: String? = null): AddAccountsResult {
        val cleanUser = normalizeInstagramUsername(rawUsername)
        val cleanCountry = country?.trim()?.uppercase()?.takeIf { it.length == 2 }
        val item: Any = if (cleanCountry != null) {
            JSONObject().put("username", cleanUser).put("country", cleanCountry)
        } else {
            cleanUser
        }
        val body = JSONObject()
            .put("platform", "instagram")
            .put("usernames", JSONArray().put(item))

        val j = requestJson("POST", "/accounts/add", token = token, body = body)
        return AddAccountsResult(
            added = j.optInt("added", 0),
            reactivated = j.optInt("reactivated", 0),
            alreadyYours = j.optInt("already_yours", 0),
            checkQueued = j.optInt("check_queued", 0),
            totalActive = j.optInt("total_active", 0),
            maxAccounts = j.optInt("max_accounts", 100),
            taken = j.optStringList("taken"),
            invalid = j.optStringList("invalid"),
            limitReached = j.optStringList("limit_reached"),
            onSite = j.optStringList("on_site"),
        )
    }

    fun unlinkInstagramAccount(token: String, username: String): UnlinkResult {
        val cleanUser = normalizeInstagramUsername(username)
        val body = JSONObject()
            .put("platform", "instagram")
            .put("usernames", JSONArray().put(cleanUser))
        val j = requestJson("POST", "/accounts/unlink", token = token, body = body)
        val rnArr = j.optJSONArray("return_needed") ?: JSONArray()
        val rnList = buildList {
            for (i in 0 until rnArr.length()) {
                val o = rnArr.getJSONObject(i)
                add(o.optString("username", "") to o.optDouble("sum", 0.0))
            }
        }
        return UnlinkResult(
            unlinked = j.optInt("unlinked", 0),
            notFound = j.optStringList("not_found"),
            checking = j.optStringList("checking"),
            returnNeeded = rnList,
        )
    }

    fun confirmStatus(
        token: String,
        usernames: List<String>? = null,
        post: Boolean = false,
        fresh: Boolean = false,
    ): Pair<Boolean, Map<String, ConfirmInfo>> {
        val params = LinkedHashMap<String, String>()
        if (!usernames.isNullOrEmpty()) {
            params["usernames"] = usernames.take(500).joinToString(",")
        }
        if (post) params["post"] = "1"
        if (fresh) params["fresh"] = "1"

        val j = requestJson("GET", "/accounts/confirm", token = token, params = params)
        val required = j.optBoolean("required", false)
        val arr = j.optJSONArray("accounts") ?: JSONArray()
        val map = LinkedHashMap<String, ConfirmInfo>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val uname = o.optString("username", "")
            if (uname.isNotEmpty()) {
                map[uname] = ConfirmInfo(
                    username = uname,
                    state = o.optString("state", "none"),
                    how = o.optString("how", "").ifEmpty { null },
                    retryAfter = if (o.isNull("retry_after")) null else o.optInt("retry_after"),
                    postUrl = o.optString("post_url", "").ifEmpty { null },
                    until = o.optString("until", "").ifEmpty { null },
                    confirmedAt = o.optString("confirmed_at", "").ifEmpty { null },
                )
            }
        }
        return required to map
    }

    fun allInstagramLimits(token: String): Map<String, AccountLimits> {
        val map = LinkedHashMap<String, AccountLimits>()
        var page = 1
        while (true) {
            val j = requestJson("GET", "/accounts/limits", token = token, params = mapOf("page" to page.toString()))
            val arr = j.optJSONArray("accounts") ?: JSONArray()
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val uname = o.optString("username", "")
                if (uname.isNotEmpty()) {
                    map[uname] = AccountLimits(
                        username = uname,
                        follow = o.optJSONObject("follow")?.toActionLimit(),
                        like = o.optJSONObject("like")?.toActionLimit(),
                        warmup = o.optBoolean("warmup", false),
                        restUntil = o.optString("rest_until", "").ifEmpty { null },
                    )
                }
            }
            if (!j.optBoolean("more", false) || arr.length() == 0) break
            page++
        }
        return map
    }

    fun getOrder(token: String, serviceId: Int, accountIdentity: String, fallbackAction: String = "like"): WorkerOrder {
        val j = requestJson(
            "GET",
            "/getOrder",
            token = token,
            params = mapOf("service_id" to serviceId.toString(), "account_identity" to accountIdentity),
        )
        val r = j.getJSONObject("response")
        return WorkerOrder(
            orderId = r.getLong("id"),
            url = r.getString("url"),
            serviceId = r.optInt("service_id", serviceId),
            action = r.optString("action", fallbackAction),
            reward = r.optDouble("reward", 0.0),
            retryAfter = r.optInt("retry_after", 15),
            account = accountIdentity,
            isConfirmPost = false,
        )
    }

    fun checkOrder(token: String, orderId: Long, accountIdentity: String): CheckResult {
        val j = requestJson(
            "GET",
            "/check",
            token = token,
            params = mapOf("order_id" to orderId.toString(), "account_identity" to accountIdentity),
        )
        return CheckResult(
            ok = j.optBoolean("ok", false),
            status = j.optString("status", "settled"),
            reward = j.optDouble("reward", 0.0),
        )
    }

    fun ignoreOrder(token: String, orderId: Long, accountIdentity: String) {
        requestJson(
            "GET",
            "/ignore",
            token = token,
            params = mapOf("order_id" to orderId.toString(), "account_identity" to accountIdentity),
        )
    }

    fun cancelOrder(token: String, orderId: Long, accountIdentity: String) {
        requestJson(
            "GET",
            "/cancel",
            token = token,
            params = mapOf("order_id" to orderId.toString(), "account_identity" to accountIdentity),
        )
    }
}

private fun JSONObject.optStringList(key: String): List<String> {
    val arr = optJSONArray(key) ?: return emptyList()
    return List(arr.length()) { idx -> arr.optString(idx, "") }.filter { it.isNotEmpty() }
}

private fun JSONObject.toActionLimit(): ActionLimit {
    val hourObj = optJSONObject("hour")
    val dayObj = optJSONObject("day")
    return ActionLimit(
        hour = AccountQuota(hourObj?.optInt("used", 0) ?: 0, hourObj?.optInt("cap", 0) ?: 0),
        day = AccountQuota(dayObj?.optInt("used", 0) ?: 0, dayObj?.optInt("cap", 0) ?: 0),
        wait = optInt("wait", 0),
        limit = optString("limit", "").ifEmpty { null },
    )
}
