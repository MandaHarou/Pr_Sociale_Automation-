package social.pr.worker.ui

import android.annotation.SuppressLint
import android.graphics.Bitmap
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView
import java.net.URLDecoder
import java.nio.charset.StandardCharsets

object InstagramWebUrlHelper {
    const val MOBILE_CHROME_USER_AGENT =
        "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 " +
            "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"

    fun normalizeInstagramWebUrl(raw: String): String {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) return "https://www.instagram.com/"
        if (trimmed.startsWith("http://", ignoreCase = true)) {
            return "https://" + trimmed.substring(7)
        }
        if (trimmed.startsWith("https://", ignoreCase = true)) {
            return trimmed
        }
        return "https://$trimmed"
    }

    fun extractIntentFallbackUrl(intentUrl: String): String? {
        if (!intentUrl.startsWith("intent://", ignoreCase = true)) return null
        val marker = "S.browser_fallback_url="
        val start = intentUrl.indexOf(marker)
        if (start == -1) return null
        val rest = intentUrl.substring(start + marker.length)
        val end = rest.indexOf(';')
        val encoded = if (end == -1) rest else rest.substring(0, end)
        val decoded = try {
            URLDecoder.decode(encoded, StandardCharsets.UTF_8.name())
        } catch (_: Exception) {
            encoded
        }
        return decoded.takeIf { it.startsWith("http://", ignoreCase = true) || it.startsWith("https://", ignoreCase = true) }
            ?.let { normalizeInstagramWebUrl(it) }
    }
}

object InstagramJsHelper {
    fun buildAssistScript(action: String): String {
        val safeAction = if (action == "follow") "follow" else "like"
        return """
            (function() {
              try {
                var body = (document.body && document.body.innerText || '').toLowerCase();
                if (location.pathname.indexOf('/accounts/login') !== -1 || location.pathname.indexOf('/challenge') !== -1) {
                  return 'LOGIN_REQUIRED';
                }
                if (body.indexOf("page isn't available") !== -1 || body.indexOf('cette page n') !== -1) {
                  return 'BROKEN_LINK';
                }
                if (body.indexOf('try again later') !== -1 || body.indexOf('réessayez plus tard') !== -1) {
                  return 'ACTION_BLOCKED';
                }
                var dialogs = document.querySelectorAll('div[role="dialog"] button, div[role="dialog"] [role="button"]');
                for (var i = 0; i < dialogs.length; i++) {
                  var dt = (dialogs[i].innerText || '').trim().toLowerCase();
                  if (dt === 'not now' || dt === 'plus tard' || dt === 'allow all cookies' || dt === 'autoriser tous les cookies') {
                    dialogs[i].click();
                  }
                }
                var action = '$safeAction';
                if (action === 'like') {
                  var unliked = document.querySelector('main svg[aria-label="Unlike"], main svg[aria-label="Je n’aime plus"], main svg[aria-label="Je n\'aime plus"], article svg[aria-label="Unlike"]');
                  if (unliked) return 'ALREADY_LIKED';
                  var likeSvg = document.querySelector(
                    'main section svg[aria-label="Like"], main section svg[aria-label="J’aime"], main section svg[aria-label="J\'aime"], ' +
                    'article section svg[aria-label="Like"], article svg[aria-label="Like"], ' +
                    'main svg[aria-label="Like"], main svg[aria-label="J’aime"], main svg[aria-label="J\'aime"]'
                  );
                  if (!likeSvg) return 'BUTTON_NOT_FOUND';
                  var btn = likeSvg.closest('[role="button"], button') || likeSvg;
                  btn.click();
                  return 'CLICKED_LIKE';
                } else {
                  var header = document.querySelector('header') || document.querySelector('main') || document.body;
                  var btns = header.querySelectorAll('button, [role="button"]');
                  for (var j = 0; j < btns.length; j++) {
                    var txt = (btns[j].innerText || '').trim().toLowerCase();
                    if (txt === 'following' || txt === 'requested' || txt === 'abonné(e)' || txt === 'suivi(e)' || txt === 'en attente') {
                      return 'ALREADY_FOLLOWING';
                    }
                  }
                  for (var k = 0; k < btns.length; k++) {
                    var ft = (btns[k].innerText || '').trim().toLowerCase();
                    if (ft === 'follow' || ft === 'follow back' || ft === 'suivre' || ft === 'suivre en retour' || ft === 's’abonner' || ft === "s'abonner") {
                      btns[k].click();
                      return 'CLICKED_FOLLOW';
                    }
                  }
                  return 'BUTTON_NOT_FOUND';
                }
              } catch (e) {
                return 'JS_ERROR:' + e.message;
              }
            })();
        """.trimIndent()
    }
}

@SuppressLint("SetJavaScriptEnabled")
@Composable
fun PersistentInstagramWebView(
    url: String,
    reloadToken: Int = 0,
    modifier: Modifier = Modifier,
    onWebViewReady: (WebView) -> Unit,
    onSessionDetected: () -> Unit,
    onProgressChanged: (Int) -> Unit = {},
    onLoadError: (String?) -> Unit = {},
) {
    val normalizedUrl = InstagramWebUrlHelper.normalizeInstagramWebUrl(url)
    AndroidView(
        modifier = modifier,
        factory = { context ->
            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            WebView(context).apply {
                layoutParams = ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT,
                )
                cm.setAcceptThirdPartyCookies(this, true)
                settings.javaScriptEnabled = true
                settings.domStorageEnabled = true
                @Suppress("DEPRECATION")
                settings.databaseEnabled = true
                settings.useWideViewPort = true
                settings.loadWithOverviewMode = true
                settings.loadsImagesAutomatically = true
                settings.javaScriptCanOpenWindowsAutomatically = true
                settings.mediaPlaybackRequiresUserGesture = false
                settings.mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
                settings.userAgentString = InstagramWebUrlHelper.MOBILE_CHROME_USER_AGENT

                webChromeClient = object : WebChromeClient() {
                    override fun onProgressChanged(view: WebView?, newProgress: Int) {
                        onProgressChanged(newProgress)
                    }
                }
                webViewClient = object : WebViewClient() {
                    override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                        val next = request?.url?.toString() ?: return false
                        if (next.startsWith("http://", ignoreCase = true)) {
                            val upgraded = InstagramWebUrlHelper.normalizeInstagramWebUrl(next)
                            view?.loadUrl(upgraded)
                            return true
                        }
                        if (next.startsWith("intent://", ignoreCase = true)) {
                            val fallback = InstagramWebUrlHelper.extractIntentFallbackUrl(next)
                            if (fallback != null) {
                                view?.loadUrl(fallback)
                            }
                            return true
                        }
                        return !next.startsWith("https://", ignoreCase = true)
                    }

                    override fun onPageStarted(view: WebView?, startedUrl: String?, favicon: Bitmap?) {
                        onLoadError(null)
                    }

                    override fun onPageFinished(view: WebView?, loadedUrl: String?) {
                        CookieManager.getInstance().flush()
                        onProgressChanged(100)
                        onSessionDetected()
                    }

                    override fun onReceivedError(
                        view: WebView?,
                        request: WebResourceRequest?,
                        error: WebResourceError?,
                    ) {
                        if (request?.isForMainFrame == true) {
                            val desc = error?.description?.toString()?.ifBlank { null } ?: "Erreur de chargement"
                            onLoadError("Chargement Instagram impossible : $desc")
                        }
                    }

                    override fun onReceivedHttpError(
                        view: WebView?,
                        request: WebResourceRequest?,
                        errorResponse: WebResourceResponse?,
                    ) {
                        if (request?.isForMainFrame == true && (errorResponse?.statusCode ?: 0) >= 400) {
                            onLoadError("Erreur HTTP ${errorResponse?.statusCode} sur Instagram")
                        }
                    }
                }
                loadUrl(normalizedUrl)
                tag = normalizedUrl to reloadToken
                onWebViewReady(this)
            }
        },
        update = { webView ->
            onWebViewReady(webView)
            val targetTag = normalizedUrl to reloadToken
            if (webView.tag != targetTag) {
                webView.tag = targetTag
                if (webView.url != normalizedUrl) {
                    webView.loadUrl(normalizedUrl)
                } else {
                    webView.reload()
                }
            }
        },
    )
}
