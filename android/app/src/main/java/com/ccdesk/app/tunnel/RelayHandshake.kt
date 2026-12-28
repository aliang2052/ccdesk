package com.ccdesk.app.tunnel

import java.io.ByteArrayOutputStream
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.nio.charset.StandardCharsets
import javax.net.ssl.SSLSocket

/**
 * Implements the CCDesk v2 phone-side relay handshake per PROTOCOL.md §4:
 * 1. Outer TLS 1.3 connection to relay, pinning ONLY the relay certificate's DER SHA-256 (`rk`),
 *    handshake completed within 5 seconds.
 * 2. Client speaks FIRST (no server greeting): sends 1 JSON line (<= 512 bytes, within 3 seconds):
 *      {"role":"phone","room":R,"tok":T_dev}\n
 * 3. Reads 1 response line strictly byte-by-byte (<= 512 bytes) without buffering past `\n`,
 *    so inner TLS 1.3 bytes immediately following `{"ok":true}\n` are NEVER over-read or lost.
 *    - {"ok":true}\n       -> tunnel open (returns the outer TLS 1.3 SSLSocket)
 *    - {"err":"offline"}\n -> TunnelError.MAC_OFFLINE
 *    - {"err":"busy"}\n    -> TunnelError.RELAY_UNREACHABLE
 *    - silent close (EOF)  -> TunnelError.PAIRING_REVOKED (relay rejects bad tok/room silently after 0.5-1.5s)
 */
object RelayHandshake {
    const val MAX_LINE_BYTES = 512
    const val DEFAULT_CONNECT_TIMEOUT_MS = 4_000
    const val DEFAULT_TLS_HANDSHAKE_TIMEOUT_MS = 5_000
    const val DEFAULT_RELAY_WAIT_TIMEOUT_MS = 12_000

    data class RelayOpenResult(
        val socket: SSLSocket,
        val latencyMs: Long
    )

    /**
     * Reads a single `\n`-terminated UTF-8 line from [input] without reading a single byte past `\n`.
     * Enforces PROTOCOL.md §4 limit: single line <= 512 bytes.
     */
    @Throws(IOException::class)
    fun readLineStrict(input: InputStream, maxBytes: Int = MAX_LINE_BYTES): String {
        val out = ByteArrayOutputStream(128)
        var total = 0
        while (true) {
            val b = input.read()
            if (b == -1) {
                throw EOFException("Unexpected EOF while reading handshake line")
            }
            total++
            if (total > maxBytes) {
                throw IOException("Handshake line exceeded $maxBytes bytes")
            }
            if (b == '\n'.code) {
                return String(out.toByteArray(), StandardCharsets.UTF_8)
            }
            out.write(b)
        }
    }

    @Throws(TunnelException::class)
    fun openPhoneTunnel(
        relay: RelayConfig,
        connectTimeoutMs: Int = DEFAULT_CONNECT_TIMEOUT_MS,
        tlsHandshakeTimeoutMs: Int = DEFAULT_TLS_HANDSHAKE_TIMEOUT_MS,
        relayWaitTimeoutMs: Int = DEFAULT_RELAY_WAIT_TIMEOUT_MS
    ): RelayOpenResult {
        val startNs = System.nanoTime()
        val rawSocket = Socket()
        var sslSocket: SSLSocket? = null
        try {
            rawSocket.connect(InetSocketAddress(relay.address.host, relay.address.port), connectTimeoutMs)
            rawSocket.tcpNoDelay = true
            rawSocket.soTimeout = tlsHandshakeTimeoutMs

            // Outer TLS 1.3 pinned strictly to relay certificate SHA-256 (`rk`)
            val sslCtx = ProtocolCrypto.createCertSha256PinningSslContext(relay.certSha256)
            sslSocket = sslCtx.socketFactory.createSocket(
                rawSocket,
                relay.address.host,
                relay.address.port,
                true
            ) as SSLSocket
            ProtocolCrypto.configureTls13Only(sslSocket)
            sslSocket.soTimeout = tlsHandshakeTimeoutMs
            sslSocket.startHandshake()

            // Outer TLS 1.3 verified. Client speaks FIRST within 3s, <= 512 bytes.
            val req = LinkedHashMap<String, Any>()
            req["role"] = "phone"
            req["room"] = relay.room
            req["tok"] = relay.token
            val reqBytes = (MiniJson.stringify(req) + "\n").toByteArray(StandardCharsets.UTF_8)
            if (reqBytes.size > MAX_LINE_BYTES) {
                throw TunnelException(TunnelError.RELAY_UNREACHABLE, "转发握手请求超过长度限制")
            }

            sslSocket.soTimeout = relayWaitTimeoutMs
            val output = sslSocket.outputStream
            output.write(reqBytes)
            output.flush()

            // Read 1 response line strictly byte-by-byte without over-reading!
            val respLine = try {
                readLineStrict(sslSocket.inputStream, MAX_LINE_BYTES)
            } catch (eof: EOFException) {
                // Per PROTOCOL.md §4: relay silently closes (after 0.5-1.5s) on invalid/revoked tok or room.
                // It also does so until the Mac has sent its device list, so this is not proof of revocation.
                throw TunnelException(TunnelError.RELAY_REFUSED, "转发鉴权未通过", eof)
            }

            val resp = parseJsonOrThrow(respLine)
            if (resp["ok"] == true) {
                sslSocket.soTimeout = 0
                sslSocket.keepAlive = true
                val elapsedMs = ((System.nanoTime() - startNs) / 1_000_000L).coerceAtLeast(1L)
                return RelayOpenResult(sslSocket, elapsedMs)
            }

            val errCode = resp["err"] as? String
            throw mapRelayError(errCode)
        } catch (e: TunnelException) {
            closeQuietly(sslSocket)
            closeQuietly(rawSocket)
            throw e
        } catch (e: Exception) {
            closeQuietly(sslSocket)
            closeQuietly(rawSocket)
            if (hasRelayCertMismatchCause(e)) {
                throw TunnelException(TunnelError.RELAY_UNREACHABLE, "转发服务器证书与配对信息不符，已拒绝连接", e)
            }
            throw TunnelException(TunnelError.RELAY_UNREACHABLE, "无法连接转发服务器", e)
        }
    }

    private fun parseJsonOrThrow(line: String): Map<String, Any?> {
        return try {
            MiniJson.parseObject(line)
        } catch (e: Exception) {
            throw TunnelException(TunnelError.RELAY_UNREACHABLE, "转发服务器返回了无法识别的数据", e)
        }
    }

    private fun mapRelayError(code: String?): TunnelException {
        return when (code) {
            "offline" -> TunnelException(TunnelError.MAC_OFFLINE, "电脑未在线或已休眠")
            "busy" -> TunnelException(TunnelError.RELAY_UNREACHABLE, "转发通道繁忙或电脑未响应，请稍后再试")
            else -> TunnelException(TunnelError.RELAY_UNREACHABLE, "转发服务器连接失败")
        }
    }

    private fun hasRelayCertMismatchCause(t: Throwable?): Boolean {
        var cur = t
        while (cur != null) {
            if (cur is ProtocolCrypto.RelayCertMismatchException) return true
            cur = cur.cause
        }
        return false
    }

    private fun closeQuietly(socket: Socket?) {
        try {
            socket?.close()
        } catch (_: Exception) {
        }
    }
}
