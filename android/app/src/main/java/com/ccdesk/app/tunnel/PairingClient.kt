package com.ccdesk.app.tunnel

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.security.PublicKey
import java.util.Locale
import javax.net.ssl.KeyManager
import javax.net.ssl.SSLSocket

/**
 * Pure-JVM implementation of PROTOCOL.md §3 App Pairing (LAN-only, pinned to `k`)
 * and §3.6 relay configuration refresh (`GET /api/app/relay` over App port).
 *
 * Never logs or prints pairing codes, wait secrets, cookies, or relay tokens.
 */
object PairingClient {
    const val DEFAULT_CONNECT_TIMEOUT_MS = 2_500
    const val DEFAULT_READ_TIMEOUT_MS = 8_000
    const val DEFAULT_POLL_INTERVAL_MS = 1_000L
    const val DEFAULT_MAX_WAIT_MS = 135_000L
    private const val MAX_RESPONSE_BYTES = 256 * 1024

    sealed class PairOutcome {
        data class Approved(
            val clientCertPem: String,
            val cookie: String,
            val appPort: Int,
            val appFingerprint: String,
            val relay: RelayConfig?,
            val pairedLanHost: String
        ) : PairOutcome()

        data class Denied(val message: String = "电脑上拒绝了这次连接") : PairOutcome()
        data class Expired(val message: String = "配对已过期，请在电脑上重新打开二维码") : PairOutcome()
        data class WrongComputer(val message: String = "这不是你配对的那台电脑") : PairOutcome()
        data class Failed(val message: String) : PairOutcome()
        data object Cancelled : PairOutcome()
    }

    sealed class RelayFetchResult {
        data class Updated(val relay: RelayConfig?) : RelayFetchResult()
        data object Failed : RelayFetchResult()
    }

    internal data class HttpResponse(val status: Int, val body: String)

    /**
     * Executes PROTOCOL.md §3 steps 2–5 over LAN:
     * 1. Tries `payload.lanAddresses` in order (origin host first if present), verifying TLS SPKI == `k`.
     * 2. Sends `POST /pair/app` with `{"code", "csr", "name"}`.
     * 3. Computes 6-digit SAS code and invokes [onSasReady] so UI displays it immediately.
     * 4. Polls `POST /pair/app/wait` with `{"id", "wait"}` every [pollIntervalMs] until ok/denied/expired.
     */
    fun pairOverLan(
        payload: PairingPayload,
        csrPem: String,
        devicePublicKey: PublicKey,
        deviceName: String,
        onSasReady: (sasCode: String, matchedAddress: HostPort) -> Unit = { _, _ -> },
        isCancelled: () -> Boolean = { false },
        connectTimeoutMs: Int = DEFAULT_CONNECT_TIMEOUT_MS,
        readTimeoutMs: Int = DEFAULT_READ_TIMEOUT_MS,
        pollIntervalMs: Long = DEFAULT_POLL_INTERVAL_MS,
        maxWaitMs: Long = DEFAULT_MAX_WAIT_MS
    ): PairOutcome {
        val deviceSpkiDer = devicePublicKey.encoded
            ?: return PairOutcome.Failed("无法读取设备公钥")

        val candidates = buildOrderedCandidates(payload)
        val bodyJson = MiniJson.stringify(
            linkedMapOf(
                "code" to payload.pairCode,
                "csr" to csrPem,
                "name" to deviceName
            )
        )

        var matchedAddr: HostPort? = null
        var initResp: HttpResponse? = null
        var sawFingerprintMismatch = false

        for (addr in candidates) {
            if (isCancelled()) return PairOutcome.Cancelled
            try {
                val resp = httpsJsonRequest(
                    address = addr,
                    method = "POST",
                    path = "/pair/app",
                    jsonBody = bodyJson,
                    expectedSpkiFingerprint = payload.webFingerprint,
                    keyManagers = null,
                    cookieHeader = null,
                    hostHeader = addr.format(),
                    connectTimeoutMs = connectTimeoutMs,
                    readTimeoutMs = readTimeoutMs,
                    requireTls13 = false // Web port (47822) allows TLS 1.2+ per phone.py
                )
                matchedAddr = addr
                initResp = resp
                break
            } catch (e: Exception) {
                if (hasFingerprintMismatchCause(e)) {
                    sawFingerprintMismatch = true
                }
            }
        }

        if (matchedAddr == null || initResp == null) {
            return if (sawFingerprintMismatch) {
                PairOutcome.WrongComputer()
            } else {
                PairOutcome.Failed("局域网内连不上电脑，请确认手机和电脑在同一个 Wi‑Fi 下")
            }
        }

        if (initResp.status !in 200..299) {
            val serverErr = extractErrorString(initResp.body)
            return if (initResp.status == 400 || initResp.status == 410) {
                PairOutcome.Expired(serverErr ?: "二维码已过期或已被使用，请在电脑上重新打开")
            } else {
                PairOutcome.Failed(serverErr ?: "发起配对失败（状态码 ${initResp.status}）")
            }
        }

        val initObj = try {
            MiniJson.parseObject(initResp.body)
        } catch (_: Exception) {
            return PairOutcome.Failed("电脑返回的数据格式异常")
        }

        val reqId = (initObj["id"] as? String)?.takeIf { it.isNotEmpty() }
            ?: return PairOutcome.Failed("电脑未返回配对请求编号")
        val waitSecret = (initObj["wait"] as? String)?.takeIf { it.isNotEmpty() }
            ?: return PairOutcome.Failed("电脑未返回等待凭证")

        val sasCode = ProtocolCrypto.computeSasCode(
            pairCode = payload.pairCode,
            webFingerprintK = payload.webFingerprint,
            devicePublicKeySpkiDer = deviceSpkiDer
        )
        onSasReady(sasCode, matchedAddr)

        val waitBodyJson = MiniJson.stringify(
            linkedMapOf(
                "id" to reqId,
                "wait" to waitSecret
            )
        )

        val deadlineMs = System.currentTimeMillis() + maxWaitMs
        var consecutiveErrors = 0

        while (System.currentTimeMillis() < deadlineMs) {
            if (isCancelled()) return PairOutcome.Cancelled

            val resp = try {
                httpsJsonRequest(
                    address = matchedAddr,
                    method = "POST",
                    path = "/pair/app/wait",
                    jsonBody = waitBodyJson,
                    expectedSpkiFingerprint = payload.webFingerprint,
                    keyManagers = null,
                    cookieHeader = null,
                    hostHeader = matchedAddr.format(),
                    connectTimeoutMs = connectTimeoutMs,
                    readTimeoutMs = readTimeoutMs,
                    requireTls13 = false
                )
            } catch (e: Exception) {
                if (hasFingerprintMismatchCause(e)) {
                    return PairOutcome.WrongComputer()
                }
                consecutiveErrors++
                if (consecutiveErrors >= 5) {
                    return PairOutcome.Failed("等待电脑确认时连接中断，请重试")
                }
                if (!sleepInterruptibly(pollIntervalMs, isCancelled)) return PairOutcome.Cancelled
                continue
            }

            consecutiveErrors = 0

            if (resp.status !in 200..299) {
                val errMsg = extractErrorString(resp.body)
                return if (resp.status == 400 || resp.status == 404 || resp.status == 410) {
                    PairOutcome.Expired(errMsg ?: "配对请求已过期，请重新扫码")
                } else {
                    PairOutcome.Failed(errMsg ?: "配对状态查询失败（状态码 ${resp.status}）")
                }
            }

            val obj = try {
                MiniJson.parseObject(resp.body)
            } catch (_: Exception) {
                return PairOutcome.Failed("电脑返回的配对结果格式异常")
            }

            when (obj["state"] as? String) {
                "waiting" -> {
                    if (!sleepInterruptibly(pollIntervalMs, isCancelled)) return PairOutcome.Cancelled
                }
                "denied" -> return PairOutcome.Denied()
                "expired" -> return PairOutcome.Expired()
                "ok" -> return parseApprovedOutcome(obj, devicePublicKey, matchedAddr.host)
                else -> return PairOutcome.Failed("电脑返回了未知的配对状态")
            }
        }

        return PairOutcome.Expired("等待电脑确认超时，请重新扫码")
    }

    /**
     * Fetches updated relay configuration from Mac's App port via the local tunnel:
     * `GET https://127.0.0.1:<tunnelPort>/api/app/relay` with mTLS client cert + Cookie + `ak` pinning.
     */
    fun fetchUpdatedRelay(
        tunnelPort: Int,
        appFingerprint: String,
        keyManagers: Array<KeyManager>,
        cookieHeader: String,
        currentToken: String? = null,
        connectTimeoutMs: Int = 3_000,
        readTimeoutMs: Int = 6_000
    ): RelayFetchResult {
        if (tunnelPort !in 1..65535 || cookieHeader.isBlank()) return RelayFetchResult.Failed
        val addr = HostPort("127.0.0.1", tunnelPort)
        return try {
            val resp = httpsJsonRequest(
                address = addr,
                method = "GET",
                // The Mac keeps only a hash of our token; ask for a new one when we hold none.
                path = if (currentToken == null) "/api/app/relay?need=1" else "/api/app/relay",
                jsonBody = null,
                expectedSpkiFingerprint = appFingerprint,
                keyManagers = keyManagers,
                cookieHeader = cookieHeader,
                hostHeader = addr.format(),
                connectTimeoutMs = connectTimeoutMs,
                readTimeoutMs = readTimeoutMs,
                requireTls13 = true
            )
            if (resp.status !in 200..299) return RelayFetchResult.Failed
            val obj = MiniJson.parseObject(resp.body)
            if (!obj.containsKey("relay")) return RelayFetchResult.Failed
            val rawRelay = obj["relay"] ?: return RelayFetchResult.Updated(null)
            @Suppress("UNCHECKED_CAST")
            val map = rawRelay as? Map<String, Any?> ?: return RelayFetchResult.Failed
            val full = if (map["t"] == null) map + ("t" to currentToken) else map
            val parsed = RelayConfig.fromJsonMap(full) ?: return RelayFetchResult.Failed
            RelayFetchResult.Updated(parsed)
        } catch (_: Exception) {
            RelayFetchResult.Failed
        }
    }

    private fun parseApprovedOutcome(
        obj: Map<String, Any?>,
        expectedDevicePublicKey: PublicKey,
        pairedLanHost: String
    ): PairOutcome {
        val certPem = (obj["cert"] as? String)?.takeIf { it.isNotBlank() }
            ?: return PairOutcome.Failed("电脑未返回客户端证书")
        val chain = try {
            ProtocolCrypto.parseCertChainPem(certPem)
        } catch (_: Exception) {
            return PairOutcome.Failed("客户端证书格式无效")
        }

        // Verify the leaf certificate actually binds our device's public key
        val expectedSpki = expectedDevicePublicKey.encoded
        val certSpki = chain[0].publicKey.encoded
        if (expectedSpki == null || certSpki == null || !ProtocolCrypto.constantTimeEquals(expectedSpki, certSpki)) {
            return PairOutcome.Failed("电脑签发的证书与本机公钥不匹配")
        }

        val cookie = (obj["cookie"] as? String)?.trim()
        if (cookie.isNullOrEmpty() || !cookie.contains('=') ||
            cookie.any { it == '\r' || it == '\n' || it.code < 0x20 }
        ) {
            return PairOutcome.Failed("电脑未返回有效的会话凭证")
        }

        val appPort = (obj["app"] as? Number)?.toInt()
        if (appPort == null || appPort !in 1..65535) {
            return PairOutcome.Failed("电脑未返回有效的 App 端口")
        }

        val ak = obj["ak"] as? String
        if (ak.isNullOrBlank() || !ProtocolCrypto.isValidBase64UrlOfByteLen(ak, 32)) {
            return PairOutcome.Failed("电脑未返回有效的 App 端口公钥指纹")
        }

        val rawRelay = obj["relay"]
        val relay: RelayConfig? = if (rawRelay == null) {
            null
        } else {
            @Suppress("UNCHECKED_CAST")
            val relayMap = rawRelay as? Map<String, Any?>
                ?: return PairOutcome.Failed("转发服务器配置格式错误")
            RelayConfig.fromJsonMap(relayMap)
                ?: return PairOutcome.Failed("转发服务器配置无效")
        }

        return PairOutcome.Approved(
            clientCertPem = certPem,
            cookie = cookie,
            appPort = appPort,
            appFingerprint = ak,
            relay = relay,
            pairedLanHost = pairedLanHost
        )
    }

    private fun buildOrderedCandidates(payload: PairingPayload): List<HostPort> {
        val out = ArrayList<HostPort>(payload.lanAddresses.size)
        if (payload.originHostPort in payload.lanAddresses) {
            out.add(payload.originHostPort)
        }
        for (addr in payload.lanAddresses) {
            if (addr !in out) out.add(addr)
        }
        return out
    }

    internal fun extractErrorString(body: String): String? {
        return try {
            val obj = MiniJson.parseObject(body)
            (obj["error"] as? String)?.trim()?.takeIf { it.isNotEmpty() }
        } catch (_: Exception) {
            null
        }
    }

    private fun sleepInterruptibly(ms: Long, isCancelled: () -> Boolean): Boolean {
        val end = System.currentTimeMillis() + ms
        while (System.currentTimeMillis() < end) {
            if (isCancelled()) return false
            val remain = (end - System.currentTimeMillis()).coerceAtMost(100L)
            if (remain > 0) {
                try {
                    Thread.sleep(remain)
                } catch (_: InterruptedException) {
                    Thread.currentThread().interrupt()
                    return false
                }
            }
        }
        return !isCancelled()
    }

    /**
     * Minimal HTTP/1.1 over pinned TLS client (pure JVM, zero external HTTP library).
     * Uses `Connection: close` and supports both Content-Length and chunked responses.
     */
    @Throws(IOException::class)
    internal fun httpsJsonRequest(
        address: HostPort,
        method: String,
        path: String,
        jsonBody: String?,
        expectedSpkiFingerprint: String,
        keyManagers: Array<KeyManager>?,
        cookieHeader: String?,
        hostHeader: String,
        connectTimeoutMs: Int,
        readTimeoutMs: Int,
        requireTls13: Boolean
    ): HttpResponse {
        val raw = Socket()
        var sslSock: SSLSocket? = null
        try {
            raw.connect(InetSocketAddress(address.host, address.port), connectTimeoutMs)
            raw.tcpNoDelay = true
            raw.soTimeout = readTimeoutMs

            val ctx = ProtocolCrypto.createSpkiPinningSslContext(expectedSpkiFingerprint, keyManagers)
            sslSock = ctx.socketFactory.createSocket(raw, address.host, address.port, true) as SSLSocket
            if (requireTls13) {
                ProtocolCrypto.configureTls13Only(sslSock)
            }
            sslSock.soTimeout = readTimeoutMs
            sslSock.startHandshake()

            val bodyBytes = jsonBody?.toByteArray(StandardCharsets.UTF_8) ?: ByteArray(0)
            val req = StringBuilder()
            req.append(method).append(' ').append(path).append(" HTTP/1.1\r\n")
            req.append("Host: ").append(hostHeader).append("\r\n")
            req.append("Origin: https://").append(hostHeader).append("\r\n")
            req.append("Accept: application/json\r\n")
            if (!cookieHeader.isNullOrEmpty()) {
                req.append("Cookie: ").append(cookieHeader).append("\r\n")
            }
            if (jsonBody != null) {
                req.append("Content-Type: application/json; charset=utf-8\r\n")
                req.append("Content-Length: ").append(bodyBytes.size).append("\r\n")
            }
            req.append("Connection: close\r\n\r\n")

            val out = sslSock.outputStream
            out.write(req.toString().toByteArray(StandardCharsets.US_ASCII))
            if (bodyBytes.isNotEmpty()) {
                out.write(bodyBytes)
            }
            out.flush()

            return readHttpResponse(sslSock.inputStream)
        } finally {
            try {
                sslSock?.close()
            } catch (_: Exception) {
            }
            try {
                raw.close()
            } catch (_: Exception) {
            }
        }
    }

    @Throws(IOException::class)
    private fun readHttpResponse(input: java.io.InputStream): HttpResponse {
        val headerBuf = ByteArrayOutputStream(512)
        var prev3 = -1
        var prev2 = -1
        var prev1 = -1
        while (true) {
            val b = input.read()
            if (b == -1) throw IOException("Unexpected EOF in HTTP response headers")
            headerBuf.write(b)
            if (headerBuf.size() > 16 * 1024) throw IOException("HTTP headers too large")
            if (prev3 == '\r'.code && prev2 == '\n'.code && prev1 == '\r'.code && b == '\n'.code) {
                break
            }
            prev3 = prev2
            prev2 = prev1
            prev1 = b
        }

        val headerStr = String(headerBuf.toByteArray(), StandardCharsets.ISO_8859_1)
        val lines = headerStr.split("\r\n")
        val statusLine = lines.firstOrNull() ?: throw IOException("Empty HTTP status line")
        val parts = statusLine.split(' ')
        val status = parts.getOrNull(1)?.toIntOrNull()
            ?: throw IOException("Invalid HTTP status line")

        var contentLength: Int? = null
        var isChunked = false
        for (i in 1 until lines.size) {
            val line = lines[i]
            val colon = line.indexOf(':')
            if (colon <= 0) continue
            val name = line.substring(0, colon).trim().lowercase(Locale.US)
            val value = line.substring(colon + 1).trim()
            if (name == "content-length") {
                contentLength = value.toIntOrNull()
            } else if (name == "transfer-encoding" && value.lowercase(Locale.US).contains("chunked")) {
                isChunked = true
            }
        }

        val bodyBytes = when {
            isChunked -> readChunkedBody(input)
            contentLength != null -> {
                if (contentLength < 0 || contentLength > MAX_RESPONSE_BYTES) {
                    throw IOException("HTTP body exceeds limit")
                }
                val buf = ByteArray(contentLength)
                var read = 0
                while (read < contentLength) {
                    val n = input.read(buf, read, contentLength - read)
                    if (n < 0) throw IOException("Truncated HTTP body")
                    read += n
                }
                buf
            }
            else -> {
                val out = ByteArrayOutputStream()
                val chunk = ByteArray(4096)
                while (true) {
                    val n = input.read(chunk)
                    if (n < 0) break
                    if (out.size() + n > MAX_RESPONSE_BYTES) {
                        throw IOException("HTTP body exceeds limit")
                    }
                    out.write(chunk, 0, n)
                }
                out.toByteArray()
            }
        }

        return HttpResponse(status, String(bodyBytes, StandardCharsets.UTF_8))
    }

    @Throws(IOException::class)
    private fun readChunkedBody(input: java.io.InputStream): ByteArray {
        val out = ByteArrayOutputStream()
        while (true) {
            val sizeLine = RelayHandshake.readLineStrict(input, 128).trim()
            val semi = sizeLine.indexOf(';')
            val hex = if (semi >= 0) sizeLine.substring(0, semi).trim() else sizeLine
            val chunkSize = hex.toIntOrNull(16) ?: throw IOException("Invalid chunk size")
            if (chunkSize == 0) {
                break
            }
            if (out.size() + chunkSize > MAX_RESPONSE_BYTES) {
                throw IOException("Chunked body exceeds limit")
            }
            val buf = ByteArray(chunkSize)
            var read = 0
            while (read < chunkSize) {
                val n = input.read(buf, read, chunkSize - read)
                if (n < 0) throw IOException("Truncated chunk")
                read += n
            }
            out.write(buf)
            // Consume trailing CRLF after chunk data
            val cr = input.read()
            val lf = input.read()
            if (cr != '\r'.code || lf != '\n'.code) {
                throw IOException("Malformed chunk terminator")
            }
        }
        return out.toByteArray()
    }

    private fun hasFingerprintMismatchCause(t: Throwable?): Boolean {
        var cur = t
        while (cur != null) {
            if (cur is ProtocolCrypto.FingerprintMismatchException) return true
            cur = cur.cause
        }
        return false
    }
}
