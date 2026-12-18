package social.pr.worker

import android.app.Application
import android.content.SharedPreferences
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import social.pr.worker.data.ApiKeyStoreCodec
import social.pr.worker.data.DashboardStats
import social.pr.worker.data.HttpTransport
import social.pr.worker.data.LocalStore
import social.pr.worker.data.PRSocialApi
import social.pr.worker.data.PRSocialApiException
import social.pr.worker.data.TaskLogEntry
import social.pr.worker.ui.InstagramWebUrlHelper
import social.pr.worker.ui.WorkerViewModel

class PRSocialApiTest {
    @Test
    fun normalizeInstagramUsernameHandlesFormatsAndValidation() {
        assertEquals("some_user.1", PRSocialApi.normalizeInstagramUsername("@Some_User.1"))
        assertEquals("my.handle", PRSocialApi.normalizeInstagramUsername("https://www.instagram.com/My.Handle/"))
        assertThrows(IllegalArgumentException::class.java) {
            PRSocialApi.normalizeInstagramUsername("bad-hyphen")
        }
        assertThrows(IllegalArgumentException::class.java) {
            PRSocialApi.normalizeInstagramUsername("a".repeat(31))
        }
        assertThrows(IllegalArgumentException::class.java) {
            PRSocialApi.normalizeInstagramUsername("https://www.instagram.com/bad user/")
        }
    }

    @Test
    fun apiParsesServicesAccountsAndOrdersWithoutLeakingToken() {
        val fakeTransport = object : HttpTransport {
            override fun execute(method: String, url: String, jsonBody: String?): Pair<Int, String> {
                return when {
                    url.contains("/health") -> 200 to """{"ok":true,"service":"PR.SOCIAL Worker API","version":"2.1.0","redis":true}"""
                    url.contains("/services") -> 200 to """{"services":[{"service_id":1,"name":"Follow","platform":"instagram","action":"follow","reward":0.0012,"available":12,"delay":15}]}"""
                    url.contains("/accounts/add") -> 200 to """{"ok":true,"added":1,"reactivated":0,"already_yours":0,"check_queued":1,"total_active":1,"max_accounts":100}"""
                    url.contains("/getOrder") -> 200 to """{"response":{"id":999,"url":"https://www.instagram.com/target/","service_id":1,"action":"follow","reward":0.0012,"retry_after":15}}"""
                    url.contains("/check") -> 200 to """{"ok":true,"status":"on_check","reward":0.0012}"""
                    else -> 200 to """{"error":"empty","retry_after":60}"""
                }
            }
        }

        val api = PRSocialApi(transport = fakeTransport)
        assertTrue(api.health().redis)

        val svcs = api.services("prsa_secret_token")
        assertEquals(1, svcs.size)
        assertEquals(0.0012, svcs.first().reward, 1e-6)

        val added = api.addInstagramAccount("prsa_secret_token", "@MonCompte", "fr")
        assertEquals(1, added.added)

        val order = api.getOrder("prsa_secret_token", 1, "moncompte")
        assertEquals(999L, order.orderId)

        val chk = api.checkOrder("prsa_secret_token", 999L, "moncompte")
        assertEquals("on_check", chk.status)

        val netApi = PRSocialApi(
            transport = object : HttpTransport {
                override fun execute(method: String, url: String, jsonBody: String?): Pair<Int, String> {
                    throw RuntimeException("failed on $url")
                }
            },
        )
        val ex = assertThrows(PRSocialApiException::class.java) {
            netApi.services("prsa_secret_token")
        }
        assertEquals("network_error", ex.code)
        assertFalse(ex.message!!.contains("prsa_secret_token"))
    }

    @Test
    fun dashboardStatsAggregatesCountsAndUsd() {
        val logs = listOf(
            TaskLogEntry(1L, "u1", "follow", "on_check", 0.0012, "2026-12-17T10:00:00Z"),
            TaskLogEntry(2L, "u1", "like", "canceled", 0.0, "2026-12-17T10:05:00Z"),
            TaskLogEntry(3L, "u1", "like", "ignored", 0.0, "2026-12-16T10:00:00Z"),
        )
        val stats = DashboardStats.compute(logs, todayPrefix = "2026-12-17")
        assertEquals(3, stats.totalCount)
        assertEquals(1, stats.validatedCount)
        assertEquals(1, stats.canceledCount)
        assertEquals(1, stats.ignoredCount)
        assertEquals(0.0012, stats.totalEstimatedUsd, 1e-6)
        assertEquals(2, stats.todayCount)
        assertEquals(0.0012, stats.todayEstimatedUsd, 1e-6)
    }

    @Test
    fun apiKeyStoreCodecUpsertsDeduplicatesAndMasks() {
        val (firstList, k1) = ApiKeyStoreCodec.upsert(emptyList(), "Principal", "prsa_1234567890abcdef") { "id1" }
        assertEquals(1, firstList.size)
        assertEquals("prsa_...cdef", k1.maskedToken())

        val (secondList, k2) = ApiKeyStoreCodec.upsert(firstList, "Principal renommé", "prsa_1234567890abcdef") { "id2" }
        assertEquals(1, secondList.size)
        assertEquals("id1", k2.id)
        assertEquals("Principal renommé", k2.label)

        val (thirdList, _) = ApiKeyStoreCodec.upsert(secondList, "", "prsa_another_key_9999") { "id3" }
        assertEquals(2, thirdList.size)
        val decoded = ApiKeyStoreCodec.decode(ApiKeyStoreCodec.encode(thirdList))
        assertEquals(thirdList, decoded)
    }

    @Test
    fun workerViewModelInitializesSafelyWithoutStartupNpe() {
        val store = LocalStore(InMemorySharedPreferences())
        var injectedCookie: String? = null
        val vm = WorkerViewModel(
            application = Application(),
            store = store,
            api = PRSocialApi(),
            sessionCookieReader = { injectedCookie != null },
            sessionCookieWriter = { raw ->
                injectedCookie = raw
                true
            },
            autoBootstrap = false,
        )
        assertFalse(vm.ui.value.igLoggedIn)
        assertEquals("", vm.ui.value.apiToken)
        assertTrue(vm.importInstagramSessionCookie("abc%3D123"))
        assertEquals("abc=123", injectedCookie)
        assertTrue(vm.ui.value.igLoggedIn)
        assertEquals("https://www.instagram.com/", vm.ui.value.webViewUrl)
        assertNotNull(WorkerViewModel::class.java.getConstructor(Application::class.java))
    }

    @Test
    fun instagramWebUrlHelperUpgradesHttpAndExtractsIntentFallback() {
        assertEquals(
            "https://www.instagram.com/p/XYZ/",
            InstagramWebUrlHelper.normalizeInstagramWebUrl("http://www.instagram.com/p/XYZ/"),
        )
        assertEquals(
            "https://www.instagram.com/target/",
            InstagramWebUrlHelper.extractIntentFallbackUrl(
                "intent://instagram.com/_u/target/#Intent;package=com.instagram.android;S.browser_fallback_url=http%3A%2F%2Fwww.instagram.com%2Ftarget%2F;end",
            ),
        )
        assertFalse(InstagramWebUrlHelper.MOBILE_CHROME_USER_AGENT.contains("; wv)"))
    }
}

private class InMemorySharedPreferences : SharedPreferences {
    private val data = LinkedHashMap<String, Any?>()

    override fun getAll(): MutableMap<String, *> = LinkedHashMap(data)
    override fun getString(key: String?, defValue: String?): String? = data[key] as? String ?: defValue
    @Suppress("UNCHECKED_CAST")
    override fun getStringSet(key: String?, defValues: MutableSet<String>?): MutableSet<String>? =
        (data[key] as? MutableSet<String>) ?: defValues
    override fun getInt(key: String?, defValue: Int): Int = data[key] as? Int ?: defValue
    override fun getLong(key: String?, defValue: Long): Long = data[key] as? Long ?: defValue
    override fun getFloat(key: String?, defValue: Float): Float = data[key] as? Float ?: defValue
    override fun getBoolean(key: String?, defValue: Boolean): Boolean = data[key] as? Boolean ?: defValue
    override fun contains(key: String?): Boolean = data.containsKey(key)
    override fun registerOnSharedPreferenceChangeListener(listener: SharedPreferences.OnSharedPreferenceChangeListener?) = Unit
    override fun unregisterOnSharedPreferenceChangeListener(listener: SharedPreferences.OnSharedPreferenceChangeListener?) = Unit

    override fun edit(): SharedPreferences.Editor = object : SharedPreferences.Editor {
        private val pending = LinkedHashMap<String, Any?>()
        private var clearAll = false

        override fun putString(key: String?, value: String?): SharedPreferences.Editor = apply {
            if (key != null) pending[key] = value
        }
        override fun putStringSet(key: String?, values: MutableSet<String>?): SharedPreferences.Editor = apply {
            if (key != null) pending[key] = values
        }
        override fun putInt(key: String?, value: Int): SharedPreferences.Editor = apply {
            if (key != null) pending[key] = value
        }
        override fun putLong(key: String?, value: Long): SharedPreferences.Editor = apply {
            if (key != null) pending[key] = value
        }
        override fun putFloat(key: String?, value: Float): SharedPreferences.Editor = apply {
            if (key != null) pending[key] = value
        }
        override fun putBoolean(key: String?, value: Boolean): SharedPreferences.Editor = apply {
            if (key != null) pending[key] = value
        }
        override fun remove(key: String?): SharedPreferences.Editor = apply {
            if (key != null) pending[key] = null
        }
        override fun clear(): SharedPreferences.Editor = apply { clearAll = true }
        override fun commit(): Boolean {
            apply()
            return true
        }
        override fun apply() {
            if (clearAll) data.clear()
            for ((k, v) in pending) {
                if (v == null) data.remove(k) else data[k] = v
            }
        }
    }
}
