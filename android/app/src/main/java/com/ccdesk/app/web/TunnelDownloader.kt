package com.ccdesk.app.web

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore
import android.webkit.CookieManager
import android.webkit.URLUtil
import com.ccdesk.app.tunnel.ProtocolCrypto
import java.io.IOException
import java.io.InputStream
import java.net.InetAddress
import java.net.Socket
import java.net.URL
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.KeyManager
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory

/**
 * Downloads files through the local CCDesk tunnel (`https://127.0.0.1:47833/...`) with:
 * - Mutual TLS 1.3 (Android Keystore client certificate + Mac-signed cert chain)
 * - Strict SPKI SHA-256 pinning against Mac's App port (`ak`)
 * - WebView session Cookie
 * - Saves directly into system Downloads via MediaStore (minSdk 29, zero storage permissions).
 */
object TunnelDownloader {

    sealed class SaveResult {
        data class SavedToDownloads(val displayName: String) : SaveResult()
        data class Failed(val message: String) : SaveResult()
    }

    fun resolveFileName(url: String, contentDisposition: String?, mimeType: String?): String {
        val guessed = try {
            URLUtil.guessFileName(url, contentDisposition, mimeType)
        } catch (_: Exception) {
            "download"
        }
        val clean = guessed
            .replace(Regex("[/\\\\:*?\"<>|\\x00-\\x1f]"), "_")
            .trim()
        return clean.ifEmpty { "download" }
    }

    fun downloadFromTunnel(
        context: Context,
        url: String,
        allowedPort: Int,
        expectedAppFingerprint: String,
        keyManagers: Array<KeyManager>,
        userAgent: String,
        contentDisposition: String?,
        mimeType: String?
    ): SaveResult {
        val parsedUri = Uri.parse(url)
        if (!WebViewSecurity.isAllowedInAppOrigin(parsedUri, allowedPort)) {
            return SaveResult.Failed("仅支持从当前电脑下载文件")
        }

        var conn: HttpsURLConnection? = null
        return try {
            val sslCtx = ProtocolCrypto.createSpkiPinningSslContext(expectedAppFingerprint, keyManagers)
            val tls13Factory = Tls13OnlySocketFactory(sslCtx.socketFactory)
            conn = (URL(url).openConnection() as HttpsURLConnection).apply {
                sslSocketFactory = tls13Factory
                setHostnameVerifier { hostname, _ -> hostname == "127.0.0.1" }
                instanceFollowRedirects = false
                connectTimeout = 10_000
                readTimeout = 60_000
                requestMethod = "GET"
                setRequestProperty("User-Agent", userAgent)
                setRequestProperty("Origin", "https://127.0.0.1:$allowedPort")
                val cookie = CookieManager.getInstance().getCookie(url)
                if (!cookie.isNullOrEmpty()) {
                    setRequestProperty("Cookie", cookie)
                }
            }

            val code = conn.responseCode
            if (code !in 200..299) {
                return SaveResult.Failed("下载失败（状态码 $code）")
            }

            val finalMime = conn.contentType?.substringBefore(';')?.trim()
                ?: mimeType?.takeIf { it.isNotBlank() }
                ?: "application/octet-stream"
            val finalCd = conn.getHeaderField("Content-Disposition") ?: contentDisposition
            val fileName = resolveFileName(url, finalCd, finalMime)

            conn.inputStream.use { input ->
                saveStreamToMediaStore(context, fileName, finalMime, input)
            }
            SaveResult.SavedToDownloads(fileName)
        } catch (_: Exception) {
            SaveResult.Failed("下载失败，请检查网络连接")
        } finally {
            conn?.disconnect()
        }
    }

    fun saveBytesToDownloads(
        context: Context,
        fileName: String,
        mimeType: String,
        bytes: ByteArray
    ): SaveResult {
        val cleanName = fileName.replace(Regex("[/\\\\:*?\"<>|\\x00-\\x1f]"), "_").trim()
            .ifEmpty { "export.md" }
        val safeMime = mimeType.ifBlank { "application/octet-stream" }
        return try {
            bytes.inputStream().use { input ->
                saveStreamToMediaStore(context, cleanName, safeMime, input)
            }
            SaveResult.SavedToDownloads(cleanName)
        } catch (_: Exception) {
            SaveResult.Failed("保存文件失败")
        }
    }

    @Throws(IOException::class)
    private fun saveStreamToMediaStore(
        context: Context,
        displayName: String,
        mimeType: String,
        input: InputStream
    ) {
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, displayName)
            put(MediaStore.Downloads.MIME_TYPE, mimeType)
            put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
            put(MediaStore.Downloads.IS_PENDING, 1)
        }
        val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            ?: throw IOException("Failed to create Downloads entry")
        try {
            resolver.openOutputStream(uri)?.use { out ->
                input.copyTo(out, 16 * 1024)
                out.flush()
            } ?: throw IOException("Failed to open output stream")

            val done = ContentValues().apply {
                put(MediaStore.Downloads.IS_PENDING, 0)
            }
            resolver.update(uri, done, null, null)
        } catch (e: Exception) {
            try {
                resolver.delete(uri, null, null)
            } catch (_: Exception) {
            }
            throw e
        }
    }

    private class Tls13OnlySocketFactory(
        private val delegate: SSLSocketFactory
    ) : SSLSocketFactory() {
        override fun getDefaultCipherSuites(): Array<String> = delegate.defaultCipherSuites
        override fun getSupportedCipherSuites(): Array<String> = delegate.supportedCipherSuites

        override fun createSocket(s: Socket, host: String, port: Int, autoClose: Boolean): Socket =
            configure(delegate.createSocket(s, host, port, autoClose))

        override fun createSocket(host: String, port: Int): Socket =
            configure(delegate.createSocket(host, port))

        override fun createSocket(host: String, port: Int, localHost: InetAddress, localPort: Int): Socket =
            configure(delegate.createSocket(host, port, localHost, localPort))

        override fun createSocket(host: InetAddress, port: Int): Socket =
            configure(delegate.createSocket(host, port))

        override fun createSocket(address: InetAddress, port: Int, localAddress: InetAddress, localPort: Int): Socket =
            configure(delegate.createSocket(address, port, localAddress, localPort))

        private fun configure(socket: Socket): Socket {
            if (socket is SSLSocket) {
                ProtocolCrypto.configureTls13Only(socket)
            }
            return socket
        }
    }
}
