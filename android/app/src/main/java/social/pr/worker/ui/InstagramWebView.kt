package social.pr.worker.ui

import android.annotation.SuppressLint
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView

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
                var dialogs = document.querySelectorAll('div[role="dialog"] button');
                for (var i = 0; i < dialogs.length; i++) {
                  var dt = (dialogs[i].innerText || '').trim().toLowerCase();
                  if (dt === 'not now' || dt === 'plus tard' || dt === 'allow all cookies' || dt === 'autoriser tous les cookies') {
                    dialogs[i].click();
                  }
                }
                var action = '$safeAction';
                if (action === 'like') {
                  var unliked = document.querySelector('main svg[aria-label="Unlike"], main svg[aria-label="Je n’aime plus"], main svg[aria-label="Je n\'aime plus"]');
                  if (unliked) return 'ALREADY_LIKED';
                  var likeSvg = document.querySelector('main section svg[aria-label="Like"], main section svg[aria-label="J’aime"], main section svg[aria-label="J\'aime"], main svg[aria-label="Like"], main svg[aria-label="J’aime"]');
                  if (!likeSvg) return 'BUTTON_NOT_FOUND';
                  var btn = likeSvg.closest('[role="button"], button') || likeSvg;
                  btn.click();
                  return 'CLICKED_LIKE';
                } else {
                  var header = document.querySelector('header') || document.body;
                  var btns = header.querySelectorAll('button, [role="button"]');
                  for (var j = 0; j < btns.length; j++) {
                    var txt = (btns[j].innerText || '').trim().toLowerCase();
                    if (txt === 'following' || txt === 'requested' || txt === 'abonné(e)' || txt === 'suivi(e)' || txt === 'en attente') {
                      return 'ALREADY_FOLLOWING';
                    }
                  }
                  for (var k = 0; k < btns.length; k++) {
                    var ft = (btns[k].innerText || '').trim().toLowerCase();
                    if (ft === 'follow' || ft === 'follow back' || ft === 'suivre' || ft === 's’abonner' || ft === "s'abonner") {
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
    modifier: Modifier = Modifier,
    onWebViewReady: (WebView) -> Unit,
    onSessionDetected: () -> Unit,
) {
    AndroidView(
        modifier = modifier,
        factory = { context ->
            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            WebView(context).apply {
                cm.setAcceptThirdPartyCookies(this, true)
                settings.javaScriptEnabled = true
                settings.domStorageEnabled = true
                settings.databaseEnabled = true
                settings.useWideViewPort = true
                settings.loadWithOverviewMode = true
                webChromeClient = WebChromeClient()
                webViewClient = object : WebViewClient() {
                    override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                        val next = request?.url?.toString() ?: return false
                        return !next.startsWith("http://") && !next.startsWith("https://")
                    }

                    override fun onPageFinished(view: WebView?, loadedUrl: String?) {
                        CookieManager.getInstance().flush()
                        onSessionDetected()
                    }
                }
                loadUrl(url)
                onWebViewReady(this)
            }
        },
        update = { webView ->
            onWebViewReady(webView)
            if (webView.url != url) {
                webView.loadUrl(url)
            }
        },
    )
}
