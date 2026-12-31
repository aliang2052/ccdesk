package com.ccdesk.app.tunnel

import java.net.URI
import java.nio.charset.StandardCharsets
import java.security.PrivateKey
import java.security.Signature
import java.util.concurrent.atomic.AtomicBoolean
import javax.net.ssl.KeyManager

/**
 * Pure-JVM protocol rules for VERIFY.md:
 * - Signing payload formats for enroll and verify
 * - Strict `ccdesk://verify` URL & origin/state gate
 * - Single-flight deduplication so concurrent triggers open at most one prompt
 * - RFC 8259 / JS-safe JSON string escaping for `window.ccVerified(...)`
 */
object VerifyProtocol {
    const val VERIFY_SCHEME = "ccdesk"
    const val VERIFY_HOST = "verify"
    private const val MAX_REQUEST_BODY_BYTES = 2048
    private val b64UrlPattern = Regex("^[A-Za-z0-9_-]+$")

    fun enrollSigningInput(deviceId: String, nonce: String): String =
        "ccdesk-enroll|$deviceId|$nonce"

    fun verifySigningInput(deviceId: String, nonce: String): String =
        "ccdesk-verify|$deviceId|$nonce"

    fun isValidNonce(nonce: String?): Boolean =
        !nonce.isNullOrEmpty() && b64UrlPattern.matches(nonce)

    fun isVerifyUrl(rawUrl: String?): Boolean {
        if (rawUrl.isNullOrBlank()) return false
        val uri = try {
            URI(rawUrl.trim())
        } catch (_: Exception) {
            return false
        }
        val path = uri.rawPath
        return VERIFY_SCHEME.equals(uri.scheme, ignoreCase = true) &&
            VERIFY_HOST.equals(uri.host, ignoreCase = true) &&
            uri.port == -1 &&
            uri.rawUserInfo == null &&
            (path.isNullOrEmpty() || path == "/") &&
            uri.rawQuery == null &&
            uri.rawFragment == null
    }

    fun isAllowedTunnelPageOrigin(pageUrl: String?, allowedPort: Int): Boolean {
        if (pageUrl.isNullOrBlank() || allowedPort !in 1..65535) return false
        val uri = try {
            URI(pageUrl.trim())
        } catch (_: Exception) {
            return false
        }
        return "https".equals(uri.scheme, ignoreCase = true) &&
            uri.host == "127.0.0.1" &&
            uri.port == allowedPort &&
            uri.rawUserInfo == null
    }

    fun shouldAcceptVerifyTrigger(
        targetUrl: String?,
        isMainWebView: Boolean,
        isForMainFrame: Boolean,
        currentPageUrl: String?,
        allowedTunnelPort: Int,
        isForeground: Boolean,
        isAppLocked: Boolean
    ): Boolean {
        return isVerifyUrl(targetUrl) &&
            isMainWebView &&
            isForMainFrame &&
            isForeground &&
            !isAppLocked &&
            isAllowedTunnelPageOrigin(currentPageUrl, allowedTunnelPort)
    }

    /**
     * Escapes [text] as a JSON string literal safe for direct inclusion inside WebView
     * `evaluateJavascript(...)` calls (escaping quotes, backslashes, control chars,
     * HTML angle brackets, and U+2028/U+2029 line/paragraph separators).
     */
    fun escapeJsonString(text: String): String {
        val sb = StringBuilder(text.length + 2)
        sb.append('"')
        for (ch in text) {
            when (ch) {
                '"' -> sb.append("\\\"")
                '\\' -> sb.append("\\\\")
                '\b' -> sb.append("\\b")
                '\u000C' -> sb.append("\\f")
                '\n' -> sb.append("\\n")
                '\r' -> sb.append("\\r")
                '\t' -> sb.append("\\t")
                '<' -> sb.append("\\u003c")
                '>' -> sb.append("\\u003e")
                '\u2028' -> sb.append("\\u2028")
                '\u2029' -> sb.append("\\u2029")
                else -> {
                    if (ch.code < 0x20) {
                        sb.append(String.format("\\u%04x", ch.code))
                    } else {
                        sb.append(ch)
                    }
                }
            }
        }
        sb.append('"')
        return sb.toString()
    }

    fun buildVerifiedCallbackJs(ok: Boolean, reason: String? = null): String {
        if (ok) return "window.ccVerified&&window.ccVerified(true)"
        val msg = reason?.takeIf { it.isNotBlank() } ?: "验证失败"
        return "window.ccVerified&&window.ccVerified(false,${escapeJsonString(msg)})"
    }

    internal fun ensureWithinBodyLimit(bodyJson: String) {
        val len = bodyJson.toByteArray(StandardCharsets.UTF_8).size
        require(len <= MAX_REQUEST_BODY_BYTES) { "Verify request body exceeds 2KB ($len bytes)" }
    }
}

/**
 * Combines source/state validation with a single-flight lock so repeated `ccdesk://verify`
 * triggers while a verification is already running only launch one prompt.
 */
class VerifyTriggerController {
    private val inFlight = AtomicBoolean(false)

    fun isInFlight(): Boolean = inFlight.get()

    fun tryStart(
        targetUrl: String?,
        isMainWebView: Boolean,
        isForMainFrame: Boolean,
        currentPageUrl: String?,
        allowedTunnelPort: Int,
        isForeground: Boolean,
        isAppLocked: Boolean
    ): Boolean {
        if (!VerifyProtocol.shouldAcceptVerifyTrigger(
                targetUrl = targetUrl,
                isMainWebView = isMainWebView,
                isForMainFrame = isForMainFrame,
                currentPageUrl = currentPageUrl,
                allowedTunnelPort = allowedTunnelPort,
                isForeground = isForeground,
                isAppLocked = isAppLocked
            )
        ) {
            return false
        }
        return inFlight.compareAndSet(false, true)
    }

    fun finish() {
        inFlight.set(false)
    }
}

/**
 * Pure-JVM client for `/api/app/verify` over the existing local loopback tunnel
 * (TLS 1.3, SPKI pinning against `ak`, mTLS device certificate, and device Cookie).
 */
object VerifyClient {
    private const val PATH_VERIFY = "/api/app/verify"
    private const val DEFAULT_CONNECT_TIMEOUT_MS = 3_000
    private const val DEFAULT_READ_TIMEOUT_MS = 8_000

    data class VerifyStatus(
        val deviceId: String,
        val enrolled: Boolean,
        val ok: Boolean,
        val nonce: String
    )

    sealed class StatusResult {
        data class Ok(val status: VerifyStatus) : StatusResult()
        data class HttpError(val statusCode: Int, val message: String?) : StatusResult()
        data class NetworkError(val message: String) : StatusResult()
    }

    sealed class SubmitResult {
        data class Ok(val untilSeconds: Long?) : SubmitResult()
        data class HttpError(val statusCode: Int, val message: String?) : SubmitResult()
        data class NetworkError(val message: String) : SubmitResult()
    }

    fun signUtf8(privateKey: PrivateKey, message: String): ByteArray {
        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(privateKey)
        signer.update(message.toByteArray(StandardCharsets.UTF_8))
        return signer.sign()
    }

    fun fetchStatus(
        tunnelPort: Int,
        appFingerprint: String,
        keyManagers: Array<KeyManager>,
        cookieHeader: String,
        connectTimeoutMs: Int = DEFAULT_CONNECT_TIMEOUT_MS,
        readTimeoutMs: Int = DEFAULT_READ_TIMEOUT_MS
    ): StatusResult {
        if (tunnelPort !in 1..65535 || cookieHeader.isBlank()) {
            return StatusResult.NetworkError("连接状态异常")
        }
        val addr = HostPort("127.0.0.1", tunnelPort)
        val resp = try {
            PairingClient.httpsJsonRequest(
                address = addr,
                method = "GET",
                path = PATH_VERIFY,
                jsonBody = null,
                expectedSpkiFingerprint = appFingerprint,
                keyManagers = keyManagers,
                cookieHeader = cookieHeader,
                hostHeader = addr.format(),
                connectTimeoutMs = connectTimeoutMs,
                readTimeoutMs = readTimeoutMs,
                requireTls13 = true
            )
        } catch (_: Exception) {
            return StatusResult.NetworkError("连接电脑失败，请稍后重试")
        }

        if (resp.status !in 200..299) {
            return StatusResult.HttpError(resp.status, PairingClient.extractErrorString(resp.body))
        }

        val obj = try {
            MiniJson.parseObject(resp.body)
        } catch (_: Exception) {
            return StatusResult.NetworkError("电脑返回的数据格式异常")
        }

        val deviceId = (obj["id"] as? String)?.takeIf { it.isNotBlank() }
            ?: return StatusResult.NetworkError("电脑未返回设备编号")
        val enrolled = obj["enrolled"] as? Boolean
            ?: return StatusResult.NetworkError("电脑返回的数据缺少登记状态")
        val ok = obj["ok"] as? Boolean
            ?: return StatusResult.NetworkError("电脑返回的数据缺少验证状态")
        val nonce = (obj["nonce"] as? String)?.takeIf { VerifyProtocol.isValidNonce(it) }
            ?: return StatusResult.NetworkError("电脑未返回有效的随机挑战")

        return StatusResult.Ok(VerifyStatus(deviceId, enrolled, ok, nonce))
    }

    fun submitEnroll(
        tunnelPort: Int,
        appFingerprint: String,
        keyManagers: Array<KeyManager>,
        cookieHeader: String,
        spkiDer: ByteArray,
        signatureDer: ByteArray,
        nonce: String,
        connectTimeoutMs: Int = DEFAULT_CONNECT_TIMEOUT_MS,
        readTimeoutMs: Int = DEFAULT_READ_TIMEOUT_MS
    ): SubmitResult {
        val body = MiniJson.stringify(
            linkedMapOf(
                "enroll" to ProtocolCrypto.base64UrlEncode(spkiDer),
                "sig" to ProtocolCrypto.base64UrlEncode(signatureDer),
                "nonce" to nonce
            )
        )
        return postVerifyJson(
            tunnelPort = tunnelPort,
            appFingerprint = appFingerprint,
            keyManagers = keyManagers,
            cookieHeader = cookieHeader,
            bodyJson = body,
            requireOkTrue = false,
            connectTimeoutMs = connectTimeoutMs,
            readTimeoutMs = readTimeoutMs
        )
    }

    fun submitVerify(
        tunnelPort: Int,
        appFingerprint: String,
        keyManagers: Array<KeyManager>,
        cookieHeader: String,
        signatureDer: ByteArray,
        nonce: String,
        connectTimeoutMs: Int = DEFAULT_CONNECT_TIMEOUT_MS,
        readTimeoutMs: Int = DEFAULT_READ_TIMEOUT_MS
    ): SubmitResult {
        val body = MiniJson.stringify(
            linkedMapOf(
                "nonce" to nonce,
                "sig" to ProtocolCrypto.base64UrlEncode(signatureDer)
            )
        )
        return postVerifyJson(
            tunnelPort = tunnelPort,
            appFingerprint = appFingerprint,
            keyManagers = keyManagers,
            cookieHeader = cookieHeader,
            bodyJson = body,
            requireOkTrue = true,
            connectTimeoutMs = connectTimeoutMs,
            readTimeoutMs = readTimeoutMs
        )
    }

    private fun postVerifyJson(
        tunnelPort: Int,
        appFingerprint: String,
        keyManagers: Array<KeyManager>,
        cookieHeader: String,
        bodyJson: String,
        requireOkTrue: Boolean,
        connectTimeoutMs: Int,
        readTimeoutMs: Int
    ): SubmitResult {
        if (tunnelPort !in 1..65535 || cookieHeader.isBlank()) {
            return SubmitResult.NetworkError("连接状态异常")
        }
        try {
            VerifyProtocol.ensureWithinBodyLimit(bodyJson)
        } catch (_: Exception) {
            return SubmitResult.NetworkError("验证数据超出大小限制")
        }
        val addr = HostPort("127.0.0.1", tunnelPort)
        val resp = try {
            PairingClient.httpsJsonRequest(
                address = addr,
                method = "POST",
                path = PATH_VERIFY,
                jsonBody = bodyJson,
                expectedSpkiFingerprint = appFingerprint,
                keyManagers = keyManagers,
                cookieHeader = cookieHeader,
                hostHeader = addr.format(),
                connectTimeoutMs = connectTimeoutMs,
                readTimeoutMs = readTimeoutMs,
                requireTls13 = true
            )
        } catch (_: Exception) {
            return SubmitResult.NetworkError("提交验证失败，请稍后重试")
        }

        if (resp.status !in 200..299) {
            return SubmitResult.HttpError(resp.status, PairingClient.extractErrorString(resp.body))
        }

        val obj = try {
            if (resp.body.isBlank()) emptyMap() else MiniJson.parseObject(resp.body)
        } catch (_: Exception) {
            if (requireOkTrue) return SubmitResult.NetworkError("电脑返回的验证结果格式异常")
            emptyMap()
        }

        val okVal = obj["ok"] as? Boolean
        if (requireOkTrue && okVal != true) {
            return SubmitResult.HttpError(resp.status, PairingClient.extractErrorString(resp.body))
        }
        if (!requireOkTrue && okVal == false) {
            return SubmitResult.HttpError(resp.status, PairingClient.extractErrorString(resp.body))
        }
        val until = (obj["until"] as? Number)?.toLong()
        return SubmitResult.Ok(until)
    }

    data class AppUpdateInfo(
        val serverVersion: String,
        val latestVersionCode: Int,
        val latestVersionName: String,
        val apkReady: Boolean,
        val apkSize: Long,
        val downloadPath: String
    )

    sealed class UpdateResult {
        data class Ok(val info: AppUpdateInfo) : UpdateResult()
        data class Error(val message: String) : UpdateResult()
    }

    fun fetchAppUpdate(
        tunnelPort: Int,
        appFingerprint: String,
        keyManagers: Array<KeyManager>,
        cookieHeader: String,
        connectTimeoutMs: Int = DEFAULT_CONNECT_TIMEOUT_MS,
        readTimeoutMs: Int = DEFAULT_READ_TIMEOUT_MS
    ): UpdateResult {
        if (tunnelPort !in 1..65535 || cookieHeader.isBlank()) {
            return UpdateResult.Error("尚未连接电脑，请先连接后再检查更新")
        }
        val addr = HostPort("127.0.0.1", tunnelPort)
        val resp = try {
            PairingClient.httpsJsonRequest(
                address = addr,
                method = "GET",
                path = "/api/app/update",
                jsonBody = null,
                expectedSpkiFingerprint = appFingerprint,
                keyManagers = keyManagers,
                cookieHeader = cookieHeader,
                hostHeader = addr.format(),
                connectTimeoutMs = connectTimeoutMs,
                readTimeoutMs = readTimeoutMs,
                requireTls13 = true
            )
        } catch (_: Exception) {
            return UpdateResult.Error("无法连接到电脑，请检查网络后重试")
        }
        if (resp.status == 404) {
            return UpdateResult.Error("电脑端版本较旧，请先更新电脑端 CCDesk")
        }
        if (resp.status !in 200..299) {
            return UpdateResult.Error(PairingClient.extractErrorString(resp.body) ?: "检查更新失败（${resp.status}）")
        }
        val obj = try {
            MiniJson.parseObject(resp.body)
        } catch (_: Exception) {
            return UpdateResult.Error("电脑返回的更新信息格式异常")
        }
        return UpdateResult.Ok(
            AppUpdateInfo(
                serverVersion = (obj["server_version"] as? String).orEmpty(),
                latestVersionCode = (obj["version_code"] as? Number)?.toInt() ?: 0,
                latestVersionName = (obj["version_name"] as? String).orEmpty(),
                apkReady = obj["apk_ready"] as? Boolean ?: false,
                apkSize = (obj["apk_size"] as? Number)?.toLong() ?: 0L,
                downloadPath = (obj["download_url"] as? String).orEmpty()
            )
        )
    }
}
