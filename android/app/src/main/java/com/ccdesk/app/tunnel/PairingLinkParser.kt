package com.ccdesk.app.tunnel

import java.net.URI
import java.nio.charset.StandardCharsets

sealed class PairingParseResult {
    data class Success(val payload: PairingPayload) : PairingParseResult()
    data class Failure(val reason: String) : PairingParseResult()
}

/**
 * Strictly parses CCDesk v2 pairing QR / pasted URLs per PROTOCOL.md §2:
 *   https://<LAN_IP>:47822/pair#<pairCode>.<base64url(compactJson)>
 *   JSON: {"v":2,"n":"电脑名","k":"<web cert SPKI SHA-256 base64url>","a":["192.168.1.5:47822"]}
 *
 * Rejects v1 QR codes, tampered JSON, missing/invalid fingerprints, and empty LAN address lists.
 */
object PairingLinkParser {
    const val EXPECTED_VERSION = 2
    private val ALLOWED_KEYS = setOf("v", "n", "k", "a")
    private val PAIR_CODE_PATTERN = Regex("^[A-Za-z0-9_-]{4,128}$")

    fun parse(rawInput: String): PairingParseResult {
        val text = rawInput.trim()
        if (text.isEmpty()) {
            return PairingParseResult.Failure("链接为空，请扫描或粘贴 CCDesk 连接链接")
        }

        val uri = try {
            URI(text)
        } catch (_: Exception) {
            return PairingParseResult.Failure("这不是 CCDesk 的连接二维码或链接")
        }

        if (!"https".equals(uri.scheme, ignoreCase = true)) {
            return PairingParseResult.Failure("这不是 CCDesk 的连接二维码或链接")
        }
        val host = uri.host
        val port = uri.port
        if (host.isNullOrBlank() || port !in 1..65535) {
            return PairingParseResult.Failure("这不是 CCDesk 的连接二维码或链接")
        }
        if (uri.path != "/pair") {
            return PairingParseResult.Failure("这不是 CCDesk 的连接二维码或链接")
        }
        if (!uri.rawQuery.isNullOrEmpty() || !uri.rawUserInfo.isNullOrEmpty()) {
            return PairingParseResult.Failure("连接链接格式不正确")
        }

        val fragment = uri.rawFragment ?: ""
        val dotIndex = fragment.indexOf('.')
        if (dotIndex <= 0 || dotIndex >= fragment.length - 1) {
            return PairingParseResult.Failure("连接信息不完整，请在电脑上重新打开二维码")
        }

        val pairCode = fragment.substring(0, dotIndex)
        val extraB64 = fragment.substring(dotIndex + 1)
        if (!PAIR_CODE_PATTERN.matches(pairCode)) {
            return PairingParseResult.Failure("连接码格式不正确")
        }
        if (extraB64.contains('.')) {
            return PairingParseResult.Failure("连接信息格式不正确")
        }

        val extraJson = try {
            val decoded = ProtocolCrypto.base64UrlDecode(extraB64)
            String(decoded, StandardCharsets.UTF_8)
        } catch (_: Exception) {
            return PairingParseResult.Failure("连接信息无法解析，请重新扫码")
        }

        val obj = try {
            MiniJson.parseObject(extraJson)
        } catch (_: Exception) {
            return PairingParseResult.Failure("连接信息格式错误，请重新扫码")
        }

        val versionNum = obj["v"] as? Number
        val version = if (versionNum is Long || versionNum is Int) versionNum.toInt() else null
        if (version != EXPECTED_VERSION) {
            return PairingParseResult.Failure("此二维码版本不受支持（需要第 2 版），请升级电脑端 CCDesk 后重新生成")
        }

        // Reject unexpected keys (e.g. legacy v1 relay secrets or tampered fields)
        if (obj.keys.any { it !in ALLOWED_KEYS }) {
            return PairingParseResult.Failure("二维码内容异常，请在电脑上重新生成")
        }

        val rawName = obj["n"] as? String
            ?: return PairingParseResult.Failure("二维码缺少电脑名称")
        val name = rawName.trim().take(64).ifEmpty { "这台电脑" }

        val fingerprint = obj["k"] as? String
        if (fingerprint.isNullOrBlank() || !ProtocolCrypto.isValidBase64UrlOfByteLen(fingerprint, 32)) {
            return PairingParseResult.Failure("缺少有效的电脑安全指纹")
        }

        val rawAddrs = obj["a"]
        if (rawAddrs !is List<*> || rawAddrs.isEmpty()) {
            return PairingParseResult.Failure("二维码里没有可用的局域网地址")
        }
        val lanAddresses = ArrayList<HostPort>(rawAddrs.size)
        for (item in rawAddrs) {
            val s = item as? String
                ?: return PairingParseResult.Failure("局域网地址格式错误")
            val hp = HostPort.parse(s)
                ?: return PairingParseResult.Failure("局域网地址格式错误")
            if (hp !in lanAddresses) {
                lanAddresses.add(hp)
            }
        }

        return PairingParseResult.Success(
            PairingPayload(
                pairCode = pairCode,
                name = name,
                webFingerprint = fingerprint,
                lanAddresses = lanAddresses,
                originHostPort = HostPort(host, port)
            )
        )
    }
}
