package com.ccdesk.app.web

import android.annotation.SuppressLint
import android.net.Uri
import android.net.http.SslCertificate
import android.net.http.SslError
import android.webkit.CookieManager
import android.webkit.WebSettings
import android.webkit.WebView
import com.ccdesk.app.BuildConfig
import com.ccdesk.app.tunnel.ProtocolCrypto
import java.io.ByteArrayInputStream
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate

/**
 * Security helper for WebView:
 * - Strict SPKI SHA-256 certificate pinning against Mac's App-port fingerprint (`ak`)
 * - Strict single-origin enforcement (`https://127.0.0.1:<port>`)
 * - Strict client-certificate target validation (`127.0.0.1:<port>` only)
 * - Safe WebView settings (no file/content access, no debug in release, no addJavascriptInterface)
 */
object WebViewSecurity {

    /**
     * Extracts the underlying X509Certificate from Android's SslCertificate (minSdk 29).
     */
    fun extractX509Certificate(cert: SslCertificate?): X509Certificate? {
        if (cert == null) return null
        cert.x509Certificate?.let { return it }
        return try {
            val bundle = SslCertificate.saveState(cert)
            val der = bundle.getByteArray("x509-certificate") ?: return null
            val factory = CertificateFactory.getInstance("X.509")
            factory.generateCertificate(ByteArrayInputStream(der)) as? X509Certificate
        } catch (_: Exception) {
            null
        }
    }

    /**
     * Returns true ONLY if:
     * 1. [error] URL belongs to `https://127.0.0.1:<allowedPort>`, AND
     * 2. The peer certificate's SPKI SHA-256 fingerprint equals [expectedAppFingerprint] (`ak`)
     *    in constant time.
     * Never blindly trusts any certificate.
     */
    fun verifySslError(
        error: SslError?,
        expectedAppFingerprint: String?,
        allowedPort: Int
    ): Boolean {
        if (error == null || expectedAppFingerprint.isNullOrBlank()) return false
        val errUrl = error.url
        if (errUrl.isNullOrEmpty() || !isAllowedInAppOrigin(Uri.parse(errUrl), allowedPort)) return false
        val x509 = extractX509Certificate(error.certificate) ?: return false
        return ProtocolCrypto.verifySpkiFingerprint(x509, expectedAppFingerprint)
    }

    /**
     * Returns true ONLY if the client certificate request is for our local loopback tunnel.
     */
    fun isAllowedClientCertTarget(host: String?, port: Int, allowedPort: Int): Boolean {
        return allowedPort in 1..65535 && host == "127.0.0.1" && port == allowedPort
    }

    fun isAllowedInAppOrigin(uri: Uri?, allowedPort: Int): Boolean {
        if (uri == null || allowedPort !in 1..65535) return false
        return "https".equals(uri.scheme, ignoreCase = true) &&
            uri.host == "127.0.0.1" &&
            uri.port == allowedPort
    }

    fun isExternalHttpUrl(uri: Uri?): Boolean {
        val scheme = uri?.scheme?.lowercase() ?: return false
        return scheme == "http" || scheme == "https"
    }

    @SuppressLint("SetJavaScriptEnabled")
    @Suppress("DEPRECATION")
    fun configureSecureWebView(webView: WebView, userAgentSuffix: String) {
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)

        val settings = webView.settings
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        settings.databaseEnabled = false
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        settings.allowFileAccessFromFileURLs = false
        settings.allowUniversalAccessFromFileURLs = false
        settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
        settings.setSupportMultipleWindows(true)
        settings.javaScriptCanOpenWindowsAutomatically = true
        settings.loadWithOverviewMode = true
        settings.useWideViewPort = true
        settings.builtInZoomControls = true
        settings.displayZoomControls = false
        settings.setSupportZoom(true)
        settings.mediaPlaybackRequiresUserGesture = false

        val baseUa = settings.userAgentString ?: ""
        if (!baseUa.contains("CCDeskApp/")) {
            settings.userAgentString = baseUa + userAgentSuffix
        }

        val cm = CookieManager.getInstance()
        cm.setAcceptCookie(true)
        cm.setAcceptThirdPartyCookies(webView, false)

        webView.isLongClickable = true
        webView.isHapticFeedbackEnabled = true
    }
}
