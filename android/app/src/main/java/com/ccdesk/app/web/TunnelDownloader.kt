package com.ccdesk.app.web

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Environment
import android.os.SystemClock
import android.provider.MediaStore
import android.webkit.CookieManager
import android.webkit.URLUtil
import com.ccdesk.app.tunnel.ProtocolCrypto
import java.io.IOException
import java.io.InputStream
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.KeyManager

/**
 * Downloads files through the local CCDesk tunnel (`https://127.0.0.1:47833/...`) with:
 * - Mutual TLS 1.3 (Android Keystore client certificate + Mac-signed cert chain)
 * - Strict SPKI SHA-256 pinning against Mac's App port (`ak`)
 * - WebView session Cookie
 * - Real-time streaming progress + cancellation
 * - Saves directly into system Downloads via MediaStore (minSdk 29, zero storage permissions).
 */
object TunnelDownloader {

    private class CancelledException : IOException("download cancelled")

    sealed class SaveResult {
        data class SavedToDownloads(
            val displayName: String,
            val contentUri: String,
            val mimeType: String,
            val totalBytes: Long
        ) : SaveResult()

        data object Cancelled : SaveResult()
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
        mimeType: String?,
        onMeta: (fileName: String, mimeType: String, totalBytes: Long) -> Unit = { _, _, _ -> },
        onProgress: (bytesDownloaded: Long, totalBytes: Long) -> Unit = { _, _ -> },
        isCancelled: () -> Boolean = { false }
    ): SaveResult {
        val parsedUri = Uri.parse(url)
        if (!WebViewSecurity.isAllowedInAppOrigin(parsedUri, allowedPort)) {
            return SaveResult.Failed("仅支持从当前电脑下载文件")
        }
        if (isCancelled()) return SaveResult.Cancelled

        var conn: HttpsURLConnection? = null
        return try {
            conn = ProtocolCrypto.openPinnedLoopbackHttpsConnection(
                url = url,
                expectedSpkiFingerprint = expectedAppFingerprint,
                keyManagers = keyManagers,
                connectTimeoutMs = 10_000,
                readTimeoutMs = 60_000
            ).apply {
                requestMethod = "GET"
                setRequestProperty("User-Agent", userAgent)
                setRequestProperty("Origin", "https://127.0.0.1:$allowedPort")
                val cookie = CookieManager.getInstance().getCookie(url)
                if (!cookie.isNullOrEmpty()) {
                    setRequestProperty("Cookie", cookie)
                }
            }

            if (isCancelled()) return SaveResult.Cancelled
            val code = conn.responseCode
            if (code !in 200..299) {
                return SaveResult.Failed("下载失败（状态码 $code）")
            }

            val finalMime = conn.contentType?.substringBefore(';')?.trim()
                ?: mimeType?.takeIf { it.isNotBlank() }
                ?: "application/octet-stream"
            val finalCd = conn.getHeaderField("Content-Disposition") ?: contentDisposition
            val fileName = resolveFileName(url, finalCd, finalMime)
            val contentLength = conn.contentLengthLong.takeIf { it > 0L } ?: -1L
            onMeta(fileName, finalMime, contentLength)

            val (savedUri, written) = conn.inputStream.use { input ->
                saveStreamToMediaStore(
                    context = context,
                    displayName = fileName,
                    mimeType = finalMime,
                    input = input,
                    totalBytes = contentLength,
                    onProgress = onProgress,
                    isCancelled = isCancelled
                )
            }
            SaveResult.SavedToDownloads(
                displayName = fileName,
                contentUri = savedUri.toString(),
                mimeType = finalMime,
                totalBytes = written
            )
        } catch (_: CancelledException) {
            SaveResult.Cancelled
        } catch (_: Exception) {
            if (isCancelled()) SaveResult.Cancelled else SaveResult.Failed("下载失败，请检查网络连接")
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
            val (savedUri, written) = bytes.inputStream().use { input ->
                saveStreamToMediaStore(
                    context = context,
                    displayName = cleanName,
                    mimeType = safeMime,
                    input = input,
                    totalBytes = bytes.size.toLong(),
                    onProgress = { _, _ -> },
                    isCancelled = { false }
                )
            }
            SaveResult.SavedToDownloads(
                displayName = cleanName,
                contentUri = savedUri.toString(),
                mimeType = safeMime,
                totalBytes = written
            )
        } catch (_: Exception) {
            SaveResult.Failed("保存文件失败")
        }
    }

    @Throws(IOException::class)
    private fun saveStreamToMediaStore(
        context: Context,
        displayName: String,
        mimeType: String,
        input: InputStream,
        totalBytes: Long,
        onProgress: (bytesDownloaded: Long, totalBytes: Long) -> Unit,
        isCancelled: () -> Boolean
    ): Pair<Uri, Long> {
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
            var written = 0L
            var lastReportAt = 0L
            var lastPct = -1
            val buf = ByteArray(16 * 1024)
            resolver.openOutputStream(uri)?.use { out ->
                while (true) {
                    if (isCancelled()) throw CancelledException()
                    val n = input.read(buf)
                    if (n < 0) break
                    if (n == 0) continue
                    out.write(buf, 0, n)
                    written += n
                    val now = SystemClock.elapsedRealtime()
                    val pct = if (totalBytes > 0L) ((written * 100L) / totalBytes).toInt().coerceIn(0, 100) else -1
                    if (now - lastReportAt >= 200L || (pct >= 0 && pct - lastPct >= 2)) {
                        lastReportAt = now
                        lastPct = pct
                        onProgress(written, totalBytes)
                    }
                }
                if (isCancelled()) throw CancelledException()
                out.flush()
            } ?: throw IOException("Failed to open output stream")

            val done = ContentValues().apply {
                put(MediaStore.Downloads.IS_PENDING, 0)
            }
            resolver.update(uri, done, null, null)
            onProgress(written, if (totalBytes > 0L) totalBytes else written)
            return uri to written
        } catch (e: Exception) {
            try {
                resolver.delete(uri, null, null)
            } catch (_: Exception) {
            }
            throw e
        }
    }
}
