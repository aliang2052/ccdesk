package com.ccdesk.app.web

import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import com.ccdesk.app.tunnel.MiniJson
import com.ccdesk.app.tunnel.ProtocolCrypto
import com.ccdesk.app.tunnel.VerifyProtocol
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.URI
import java.nio.charset.StandardCharsets
import java.util.Locale
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import java.util.zip.GZIPInputStream
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.KeyManager

/**
 * ETag-backed local disk cache for `/` and vendor assets under `/vendor/` served through the local mTLS tunnel.
 *
 * WebView skips its HTTP cache for self-signed certificates accepted via `onReceivedSslError`.
 * This cache intercepts eligible GET requests in `shouldInterceptRequest`, revalidates via
 * `If-None-Match` over the pinned TLS 1.3 + mTLS tunnel, and serves the verified local copy on 304.
 *
 * Security invariants:
 * - Stored exclusively under app-private `noBackupFilesDir`, isolated per peer ID, hashed filenames.
 * - Never writes external storage, never logs response bodies, tokens, cookies, or headers.
 * - Strict origin check (`https://127.0.0.1:<tunnelPort>`), strict path allowlist, no redirects.
 * - Preserves all security headers (CSP, X-Frame-Options, X-Content-Type-Options, Referrer-Policy,
 *   Cache-Control, etc.) across 200 and 304 responses.
 * - Clears peer cache on 401/403, peer switch, disconnect, or clearAllPeers.
 */
class PageCache(
    private val cacheRootDir: File,
    private val connectTimeoutMs: Int = DEFAULT_CONNECT_TIMEOUT_MS,
    private val readTimeoutMs: Int = DEFAULT_READ_TIMEOUT_MS,
    private val totalTimeoutMs: Long = (connectTimeoutMs + readTimeoutMs).toLong()
) {
    private val diskLock = Any()
    private val generation = AtomicLong(0L)
    private val tmpSeq = AtomicLong(0L)

    data class CachedResponse(
        val mimeType: String,
        val encoding: String?,
        val headers: Map<String, String>,
        val body: ByteArray,
        val fromCache: Boolean
    )

    private data class CacheMeta(
        val etag: String,
        val contentType: String?,
        val sha256: String,
        val headers: Map<String, String>
    )

    private data class ParsedResponseHeaders(
        val setCookies: List<String>,
        val etag: String?,
        val contentType: String?,
        val contentEncoding: String?,
        val filteredHeaders: LinkedHashMap<String, String>
    )

    private sealed class AttemptOutcome {
        data class Served(val response: CachedResponse) : AttemptOutcome()
        data object RetryWithoutEtag : AttemptOutcome()
        data object FallbackToWebView : AttemptOutcome()
    }

    /**
     * Cheap pre-check for `shouldInterceptRequest` so non-cacheable requests (e.g. API calls)
     * return `null` immediately without touching KeyStore, CookieManager, or disk.
     */
    fun canIntercept(request: WebResourceRequest, tunnelPort: Int): Boolean {
        val uri = request.url ?: return false
        if (!WebViewSecurity.isAllowedInAppOrigin(uri, tunnelPort)) return false
        val method = request.method ?: return false
        val headers = request.requestHeaders ?: emptyMap()
        return resolveCacheablePath(
            method = method,
            rawUrl = uri.toString(),
            isForMainFrame = request.isForMainFrame,
            requestHeaders = headers,
            tunnelPort = tunnelPort
        ) != null
    }

    /**
     * Android `WebViewClient.shouldInterceptRequest` entry point.
     * Returns `null` on any ineligible request, auth/server error, redirect, or network failure
     * so WebView falls back to its existing error/loading path.
     */
    fun intercept(
        request: WebResourceRequest,
        peerId: String,
        tunnelPort: Int,
        appFingerprint: String,
        keyManagers: Array<KeyManager>,
        cookieHeader: String?,
        onSetCookie: (String) -> Unit
    ): WebResourceResponse? {
        val uri = request.url ?: return null
        if (!WebViewSecurity.isAllowedInAppOrigin(uri, tunnelPort)) return null
        val method = request.method ?: return null
        val headers = request.requestHeaders ?: emptyMap()

        val result = fetch(
            peerId = peerId,
            method = method,
            rawUrl = uri.toString(),
            isForMainFrame = request.isForMainFrame,
            requestHeaders = headers,
            tunnelPort = tunnelPort,
            appFingerprint = appFingerprint,
            keyManagers = keyManagers,
            cookieHeader = cookieHeader,
            onSetCookie = onSetCookie
        ) ?: return null

        return WebResourceResponse(
            result.mimeType,
            result.encoding,
            200,
            "OK",
            result.headers,
            ByteArrayInputStream(result.body)
        )
    }

    /**
     * Pure-JVM core fetch & cache handler.
     */
    fun fetch(
        peerId: String,
        method: String,
        rawUrl: String,
        isForMainFrame: Boolean,
        requestHeaders: Map<String, String>,
        tunnelPort: Int,
        appFingerprint: String,
        keyManagers: Array<KeyManager>,
        cookieHeader: String?,
        onSetCookie: (String) -> Unit = {}
    ): CachedResponse? {
        if (peerId.isBlank() || appFingerprint.isBlank()) return null
        val path = resolveCacheablePath(method, rawUrl, isForMainFrame, requestHeaders, tunnelPort)
            ?: return null

        val startGen = generation.get()
        val cachedMeta = readMeta(peerId, path)

        return when (
            val first = executeSingleRequest(
                peerId = peerId,
                path = path,
                requestHeaders = requestHeaders,
                tunnelPort = tunnelPort,
                appFingerprint = appFingerprint,
                keyManagers = keyManagers,
                cookieHeader = cookieHeader,
                ifNoneMatch = cachedMeta?.etag,
                cachedMeta = cachedMeta,
                startGen = startGen,
                onSetCookie = onSetCookie
            )
        ) {
            is AttemptOutcome.Served -> first.response
            AttemptOutcome.RetryWithoutEtag -> {
                if (generation.get() != startGen) return null
                val second = executeSingleRequest(
                    peerId = peerId,
                    path = path,
                    requestHeaders = requestHeaders,
                    tunnelPort = tunnelPort,
                    appFingerprint = appFingerprint,
                    keyManagers = keyManagers,
                    cookieHeader = cookieHeader,
                    ifNoneMatch = null,
                    cachedMeta = null,
                    startGen = startGen,
                    onSetCookie = onSetCookie
                )
                (second as? AttemptOutcome.Served)?.response
            }
            AttemptOutcome.FallbackToWebView -> null
        }
    }

    fun clearPeer(peerId: String) {
        if (peerId.isBlank()) return
        synchronized(diskLock) {
            generation.incrementAndGet()
            deleteRecursivelyQuietly(peerDir(peerId))
        }
    }

    fun clearAll() {
        synchronized(diskLock) {
            generation.incrementAndGet()
            deleteRecursivelyQuietly(cacheRootDir)
        }
    }

    private fun executeSingleRequest(
        peerId: String,
        path: String,
        requestHeaders: Map<String, String>,
        tunnelPort: Int,
        appFingerprint: String,
        keyManagers: Array<KeyManager>,
        cookieHeader: String?,
        ifNoneMatch: String?,
        cachedMeta: CacheMeta?,
        startGen: Long,
        onSetCookie: (String) -> Unit
    ): AttemptOutcome {
        val targetUrl = "https://127.0.0.1:$tunnelPort$path"
        val deadlineNs = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(totalTimeoutMs)
        var conn: HttpsURLConnection? = null
        return try {
            conn = ProtocolCrypto.openPinnedLoopbackHttpsConnection(
                url = targetUrl,
                expectedSpkiFingerprint = appFingerprint,
                keyManagers = keyManagers,
                connectTimeoutMs = connectTimeoutMs,
                readTimeoutMs = readTimeoutMs
            ).apply {
                requestMethod = "GET"
                setRequestProperty("Accept-Encoding", "gzip")
                setRequestProperty("Connection", "close")
                findHeaderIgnoreCase(requestHeaders, "User-Agent")?.let { ua ->
                    setRequestProperty("User-Agent", ua)
                }
                findHeaderIgnoreCase(requestHeaders, "Accept")?.let { accept ->
                    setRequestProperty("Accept", accept)
                }
                sanitizeHeaderValue(cookieHeader)?.let { cookie ->
                    setRequestProperty("Cookie", cookie)
                }
                sanitizeHeaderValue(ifNoneMatch)?.let { etag ->
                    setRequestProperty("If-None-Match", etag)
                }
            }

            val status = conn.responseCode
            val parsed = parseResponseHeaders(conn.headerFields)

            when (status) {
                401, 403 -> {
                    clearPeer(peerId)
                    AttemptOutcome.FallbackToWebView
                }
                200 -> {
                    deliverSetCookies(parsed.setCookies, onSetCookie)
                    val enc = parsed.contentEncoding?.trim()?.lowercase(Locale.US)
                    val isGzip = when {
                        enc.isNullOrEmpty() || enc == "identity" -> false
                        enc == "gzip" || enc == "x-gzip" -> true
                        else -> return AttemptOutcome.FallbackToWebView
                    }
                    if (!isGzip && conn.contentLengthLong > MAX_BODY_BYTES) {
                        return AttemptOutcome.FallbackToWebView
                    }

                    val bodyBytes = conn.inputStream.use { rawStream ->
                        if (isGzip) {
                            val boundedRaw = BoundedInputStream(rawStream, MAX_COMPRESSED_BYTES, deadlineNs)
                            GZIPInputStream(boundedRaw).use { gzipStream ->
                                readStreamBounded(gzipStream, MAX_BODY_BYTES, deadlineNs)
                            }
                        } else {
                            readStreamBounded(rawStream, MAX_BODY_BYTES, deadlineNs)
                        }
                    } ?: return AttemptOutcome.FallbackToWebView

                    val etag = parsed.etag
                    if (!etag.isNullOrBlank()) {
                        saveEntry(
                            peerId = peerId,
                            path = path,
                            etag = etag,
                            contentType = parsed.contentType,
                            headers = parsed.filteredHeaders,
                            body = bodyBytes,
                            expectedGen = startGen
                        )
                    } else {
                        deleteEntry(peerId, path)
                    }

                    val (mimeType, encoding) = parseContentType(parsed.contentType, path)
                    AttemptOutcome.Served(
                        CachedResponse(
                            mimeType = mimeType,
                            encoding = encoding,
                            headers = parsed.filteredHeaders,
                            body = bodyBytes,
                            fromCache = false
                        )
                    )
                }
                304 -> {
                    deliverSetCookies(parsed.setCookies, onSetCookie)
                    if (cachedMeta == null) {
                        deleteEntry(peerId, path)
                        return if (!ifNoneMatch.isNullOrBlank()) {
                            AttemptOutcome.RetryWithoutEtag
                        } else {
                            AttemptOutcome.FallbackToWebView
                        }
                    }

                    val bodyBytes = readVerifiedBody(peerId, path, cachedMeta.sha256)
                    if (bodyBytes == null) {
                        deleteEntry(peerId, path)
                        return if (!ifNoneMatch.isNullOrBlank()) {
                            AttemptOutcome.RetryWithoutEtag
                        } else {
                            AttemptOutcome.FallbackToWebView
                        }
                    }

                    val mergedHeaders = mergeHeaders(cachedMeta.headers, parsed.filteredHeaders)
                    val finalContentType = parsed.contentType?.takeIf { it.isNotBlank() }
                        ?: cachedMeta.contentType
                    val finalEtag = parsed.etag?.takeIf { it.isNotBlank() }
                        ?: cachedMeta.etag

                    if (mergedHeaders != cachedMeta.headers ||
                        finalContentType != cachedMeta.contentType ||
                        finalEtag != cachedMeta.etag
                    ) {
                        updateMetaOnly(
                            peerId = peerId,
                            path = path,
                            meta = cachedMeta.copy(
                                etag = finalEtag,
                                contentType = finalContentType,
                                headers = mergedHeaders
                            ),
                            expectedGen = startGen
                        )
                    }

                    val (mimeType, encoding) = parseContentType(finalContentType, path)
                    AttemptOutcome.Served(
                        CachedResponse(
                            mimeType = mimeType,
                            encoding = encoding,
                            headers = mergedHeaders,
                            body = bodyBytes,
                            fromCache = true
                        )
                    )
                }
                else -> AttemptOutcome.FallbackToWebView
            }
        } catch (_: Exception) {
            AttemptOutcome.FallbackToWebView
        } finally {
            try {
                conn?.disconnect()
            } catch (_: Exception) {
            }
        }
    }

    private fun deliverSetCookies(cookies: List<String>, onSetCookie: (String) -> Unit) {
        for (c in cookies) {
            try {
                onSetCookie(c)
            } catch (_: Exception) {
            }
        }
    }

    private fun peerDir(peerId: String): File = File(cacheRootDir, hashKey(peerId))

    private fun bodyFile(peerId: String, path: String): File =
        File(peerDir(peerId), "${hashKey(path)}.body")

    private fun metaFile(peerId: String, path: String): File =
        File(peerDir(peerId), "${hashKey(path)}.meta")

    private fun hashKey(input: String): String =
        ProtocolCrypto.sha256Base64Url(input.toByteArray(StandardCharsets.UTF_8))

    private fun readMeta(peerId: String, path: String): CacheMeta? {
        synchronized(diskLock) {
            val file = metaFile(peerId, path)
            if (!file.isFile) return null
            return try {
                val len = file.length()
                if (len <= 0L || len > MAX_META_BYTES) {
                    deleteEntryLocked(peerId, path)
                    return null
                }
                val text = String(file.readBytes(), StandardCharsets.UTF_8)
                val obj = MiniJson.parseObject(text)
                val version = (obj["v"] as? Number)?.toInt()
                val etag = (obj["etag"] as? String)?.takeIf { it.isNotBlank() }
                val sha256 = (obj["sha256"] as? String)?.takeIf { it.isNotBlank() }
                val contentType = (obj["contentType"] as? String)?.takeIf { it.isNotBlank() }
                val rawHeaders = obj["headers"] as? Map<*, *>
                if (version != META_VERSION || etag == null || sha256 == null || rawHeaders == null) {
                    deleteEntryLocked(peerId, path)
                    return null
                }
                val headers = LinkedHashMap<String, String>(rawHeaders.size)
                for ((k, v) in rawHeaders) {
                    val key = k as? String ?: continue
                    val value = v as? String ?: continue
                    if (key.lowercase(Locale.US) !in STRIPPED_HEADERS) {
                        headers[key] = value
                    }
                }
                CacheMeta(etag = etag, contentType = contentType, sha256 = sha256, headers = headers)
            } catch (_: Exception) {
                deleteEntryLocked(peerId, path)
                null
            }
        }
    }

    private fun readVerifiedBody(peerId: String, path: String, expectedSha256: String): ByteArray? {
        synchronized(diskLock) {
            val file = bodyFile(peerId, path)
            if (!file.isFile) return null
            return try {
                val len = file.length()
                if (len < 0L || len > MAX_BODY_BYTES) return null
                val bytes = file.readBytes()
                if (bytes.size > MAX_BODY_BYTES) return null
                val actualSha256 = ProtocolCrypto.sha256Base64Url(bytes)
                if (!ProtocolCrypto.constantTimeEquals(actualSha256, expectedSha256)) {
                    null
                } else {
                    bytes
                }
            } catch (_: Exception) {
                null
            }
        }
    }

    private fun saveEntry(
        peerId: String,
        path: String,
        etag: String,
        contentType: String?,
        headers: Map<String, String>,
        body: ByteArray,
        expectedGen: Long
    ) {
        val sha256 = ProtocolCrypto.sha256Base64Url(body)
        val metaJson = serializeMeta(CacheMeta(etag, contentType, sha256, headers))
        val metaBytes = metaJson.toByteArray(StandardCharsets.UTF_8)
        synchronized(diskLock) {
            if (generation.get() != expectedGen) return
            val bFile = bodyFile(peerId, path)
            val mFile = metaFile(peerId, path)
            if (!writeFileAtomically(bFile, body)) {
                return
            }
            if (!writeFileAtomically(mFile, metaBytes)) {
                deleteQuietly(bFile)
                deleteQuietly(mFile)
            }
        }
    }

    private fun updateMetaOnly(
        peerId: String,
        path: String,
        meta: CacheMeta,
        expectedGen: Long
    ) {
        val metaBytes = serializeMeta(meta).toByteArray(StandardCharsets.UTF_8)
        synchronized(diskLock) {
            if (generation.get() != expectedGen) return
            val bFile = bodyFile(peerId, path)
            if (!bFile.isFile) return
            writeFileAtomically(metaFile(peerId, path), metaBytes)
        }
    }

    private fun deleteEntry(peerId: String, path: String) {
        synchronized(diskLock) {
            deleteEntryLocked(peerId, path)
        }
    }

    private fun deleteEntryLocked(peerId: String, path: String) {
        deleteQuietly(metaFile(peerId, path))
        deleteQuietly(bodyFile(peerId, path))
    }

    private fun writeFileAtomically(target: File, bytes: ByteArray): Boolean {
        val parent = target.parentFile ?: return false
        if (!parent.exists() && !parent.mkdirs() && !parent.isDirectory) return false
        val tmp = File(parent, "${target.name}.tmp.${tmpSeq.incrementAndGet()}")
        return try {
            FileOutputStream(tmp).use { out ->
                out.write(bytes)
                out.flush()
            }
            if (tmp.renameTo(target)) {
                true
            } else {
                deleteQuietly(tmp)
                false
            }
        } catch (_: Exception) {
            deleteQuietly(tmp)
            false
        }
    }

    private fun serializeMeta(meta: CacheMeta): String {
        val map = LinkedHashMap<String, Any?>()
        map["v"] = META_VERSION
        map["etag"] = meta.etag
        map["contentType"] = meta.contentType
        map["sha256"] = meta.sha256
        map["headers"] = meta.headers
        return MiniJson.stringify(map)
    }

    private fun deleteQuietly(file: File) {
        try {
            if (file.exists()) file.delete()
        } catch (_: Exception) {
        }
    }

    private fun deleteRecursivelyQuietly(target: File) {
        try {
            if (!target.exists()) return
            if (target.isDirectory) {
                target.listFiles()?.forEach { child -> deleteRecursivelyQuietly(child) }
            }
            target.delete()
        } catch (_: Exception) {
        }
    }

    private class BoundedInputStream(
        private val delegate: InputStream,
        private val maxBytes: Long,
        private val deadlineNs: Long
    ) : InputStream() {
        private var readSoFar = 0L

        override fun read(): Int {
            checkLimits(0L)
            val b = delegate.read()
            if (b >= 0) checkLimits(1L)
            return b
        }

        override fun read(b: ByteArray, off: Int, len: Int): Int {
            checkLimits(0L)
            val n = delegate.read(b, off, len)
            if (n > 0) checkLimits(n.toLong())
            return n
        }

        private fun checkLimits(delta: Long) {
            if (System.nanoTime() > deadlineNs) throw IOException("Response read timed out")
            readSoFar += delta
            if (readSoFar > maxBytes) throw IOException("Response exceeds size limit")
        }
    }

    companion object {
        const val MAX_BODY_BYTES = 4 * 1024 * 1024
        private const val MAX_COMPRESSED_BYTES = MAX_BODY_BYTES.toLong() + 64 * 1024
        private const val MAX_META_BYTES = 128 * 1024L
        private const val META_VERSION = 1

        const val DEFAULT_CONNECT_TIMEOUT_MS = 10_000
        const val DEFAULT_READ_TIMEOUT_MS = 15_000

        private val VENDOR_PATHS = setOf(
            "/vendor/xterm.js",
            "/vendor/xterm.css",
            "/vendor/addon-fit.js",
            "/vendor/addon-unicode11.js"
        )

        private val STRIPPED_HEADERS = setOf(
            "content-encoding",
            "content-length",
            "transfer-encoding",
            "connection",
            "set-cookie",
            "etag"
        )

        internal fun resolveCacheablePath(
            method: String,
            rawUrl: String,
            isForMainFrame: Boolean,
            requestHeaders: Map<String, String>,
            tunnelPort: Int
        ): String? {
            if (method != "GET") return null
            if (requestHeaders.keys.any { it.equals("Range", ignoreCase = true) }) return null
            if (!VerifyProtocol.isAllowedTunnelPageOrigin(rawUrl, tunnelPort)) return null

            val uri = try {
                URI(rawUrl.trim())
            } catch (_: Exception) {
                return null
            }
            if (uri.rawQuery != null) return null
            val path = uri.rawPath ?: return null
            return when {
                path == "/" -> if (isForMainFrame) "/" else null
                path in VENDOR_PATHS -> path
                else -> null
            }
        }

        private fun parseResponseHeaders(raw: Map<String?, List<String>>?): ParsedResponseHeaders {
            val setCookies = ArrayList<String>()
            var etag: String? = null
            var contentType: String? = null
            var contentEncoding: String? = null
            val filtered = LinkedHashMap<String, String>()
            val keyByLower = HashMap<String, String>()

            if (raw != null) {
                for ((rawKey, rawValues) in raw) {
                    val key = rawKey?.trim() ?: continue
                    if (key.isEmpty()) continue
                    val cleanValues = rawValues.mapNotNull { it.trim().takeIf { v -> v.isNotEmpty() } }
                    if (cleanValues.isEmpty()) continue

                    val lower = key.lowercase(Locale.US)
                    when (lower) {
                        "set-cookie" -> setCookies.addAll(cleanValues)
                        "etag" -> if (etag == null) etag = cleanValues.first()
                        "content-encoding" -> if (contentEncoding == null) {
                            contentEncoding = cleanValues.joinToString(", ")
                        }
                        else -> {
                            if (lower == "content-type" && contentType == null) {
                                contentType = cleanValues.first()
                            }
                            if (lower !in STRIPPED_HEADERS) {
                                val joined = cleanValues.joinToString(", ")
                                val existingKey = keyByLower[lower]
                                if (existingKey != null) {
                                    val prev = filtered[existingKey]
                                    filtered[existingKey] = if (prev.isNullOrEmpty()) joined else "$prev, $joined"
                                } else {
                                    keyByLower[lower] = key
                                    filtered[key] = joined
                                }
                            }
                        }
                    }
                }
            }

            return ParsedResponseHeaders(
                setCookies = setCookies,
                etag = etag,
                contentType = contentType,
                contentEncoding = contentEncoding,
                filteredHeaders = filtered
            )
        }

        private fun mergeHeaders(
            base: Map<String, String>,
            overrides: Map<String, String>
        ): LinkedHashMap<String, String> {
            val result = LinkedHashMap<String, String>(base.size + overrides.size)
            val keyByLower = HashMap<String, String>(base.size + overrides.size)
            for ((k, v) in base) {
                val lower = k.lowercase(Locale.US)
                if (lower in STRIPPED_HEADERS) continue
                result[k] = v
                keyByLower[lower] = k
            }
            for ((k, v) in overrides) {
                val lower = k.lowercase(Locale.US)
                if (lower in STRIPPED_HEADERS) continue
                val targetKey = keyByLower[lower] ?: k
                result[targetKey] = v
                keyByLower[lower] = targetKey
            }
            return result
        }

        private fun parseContentType(rawContentType: String?, path: String): Pair<String, String?> {
            var mimeType: String? = null
            var encoding: String? = null
            if (!rawContentType.isNullOrBlank()) {
                val parts = rawContentType.split(';')
                val first = parts.firstOrNull()?.trim()?.lowercase(Locale.US)
                if (!first.isNullOrEmpty()) {
                    mimeType = first
                }
                for (i in 1 until parts.size) {
                    val param = parts[i].trim()
                    val eq = param.indexOf('=')
                    if (eq <= 0) continue
                    val name = param.substring(0, eq).trim()
                    if (name.equals("charset", ignoreCase = true)) {
                        val value = param.substring(eq + 1).trim().trim('"')
                        if (value.isNotEmpty()) {
                            encoding = value
                            break
                        }
                    }
                }
            }
            val finalMime = mimeType ?: when {
                path == "/" -> "text/html"
                path.endsWith(".js") -> "text/javascript"
                path.endsWith(".css") -> "text/css"
                else -> "application/octet-stream"
            }
            return finalMime to encoding
        }

        private fun readStreamBounded(
            input: InputStream,
            maxBytes: Int,
            deadlineNs: Long
        ): ByteArray? {
            val out = ByteArrayOutputStream()
            val buf = ByteArray(8192)
            var total = 0
            while (true) {
                if (System.nanoTime() > deadlineNs) return null
                val n = input.read(buf)
                if (n < 0) break
                if (n == 0) continue
                total += n
                if (total > maxBytes) return null
                out.write(buf, 0, n)
            }
            return out.toByteArray()
        }

        private fun findHeaderIgnoreCase(headers: Map<String, String>, name: String): String? {
            for ((k, v) in headers) {
                if (k.equals(name, ignoreCase = true)) {
                    return sanitizeHeaderValue(v)
                }
            }
            return null
        }

        private fun sanitizeHeaderValue(value: String?): String? {
            val trimmed = value?.trim() ?: return null
            if (trimmed.isEmpty()) return null
            if (trimmed.any { it == '\r' || it == '\n' }) return null
            return trimmed
        }
    }
}
