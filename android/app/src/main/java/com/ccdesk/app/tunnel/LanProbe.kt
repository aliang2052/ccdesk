package com.ccdesk.app.tunnel

import java.net.InetSocketAddress
import java.net.Socket
import javax.net.ssl.KeyManager
import javax.net.ssl.SSLException
import javax.net.ssl.SSLHandshakeException
import javax.net.ssl.SSLSocket

sealed class LanProbeResult {
    data class Matched(val address: HostPort, val latencyMs: Long) : LanProbeResult()
    data class FingerprintMismatch(val address: HostPort) : LanProbeResult()
    data class ClientCertRejected(val address: HostPort) : LanProbeResult()
    data class Unreachable(val address: HostPort, val cause: Throwable?) : LanProbeResult()
}

/**
 * Probes a candidate LAN App-port address by completing a TLS 1.3 handshake and verifying the peer's
 * SubjectPublicKeyInfo SHA-256 fingerprint equals `ak`.
 *
 * Prevents connecting to a different device sharing the same LAN IP on another Wi-Fi network.
 * When [keyManagers] is supplied, presents the device's mTLS client certificate during the probe
 * so Mac's CERT_REQUIRED App port completes the handshake cleanly.
 */
object LanProbe {
    const val DEFAULT_CONNECT_TIMEOUT_MS = 800
    const val DEFAULT_HANDSHAKE_TIMEOUT_MS = 1_500

    fun probe(
        address: HostPort,
        expectedAppFingerprint: String,
        keyManagers: Array<KeyManager>? = null,
        connectTimeoutMs: Int = DEFAULT_CONNECT_TIMEOUT_MS,
        handshakeTimeoutMs: Int = DEFAULT_HANDSHAKE_TIMEOUT_MS
    ): LanProbeResult {
        val startNs = System.nanoTime()
        var rawSocket: Socket? = null
        var sslSocket: SSLSocket? = null
        try {
            rawSocket = Socket()
            rawSocket.connect(InetSocketAddress(address.host, address.port), connectTimeoutMs)
            rawSocket.soTimeout = handshakeTimeoutMs
            rawSocket.tcpNoDelay = true

            val sslCtx = ProtocolCrypto.createSpkiPinningSslContext(expectedAppFingerprint, keyManagers)
            sslSocket = sslCtx.socketFactory.createSocket(
                rawSocket,
                address.host,
                address.port,
                true
            ) as SSLSocket
            ProtocolCrypto.configureTls13Only(sslSocket)
            sslSocket.soTimeout = handshakeTimeoutMs
            sslSocket.startHandshake()

            val elapsedMs = ((System.nanoTime() - startNs) / 1_000_000L).coerceAtLeast(1L)
            return LanProbeResult.Matched(address, elapsedMs)
        } catch (e: SSLHandshakeException) {
            return classifySslError(address, e)
        } catch (e: SSLException) {
            return classifySslError(address, e)
        } catch (e: Exception) {
            return if (hasFingerprintMismatchCause(e)) {
                LanProbeResult.FingerprintMismatch(address)
            } else {
                LanProbeResult.Unreachable(address, e)
            }
        } finally {
            try {
                sslSocket?.close()
            } catch (_: Exception) {
            }
            try {
                rawSocket?.close()
            } catch (_: Exception) {
            }
        }
    }

    /**
     * Verifies an already-open tunnel socket (e.g. a probe relay SSLSocket) by running an inner
     * TLS 1.3 handshake verifying `ak` (and presenting [keyManagers] if supplied).
     * Closes the socket when done.
     */
    fun verifyOverExistingSocket(
        socket: Socket,
        expectedAppFingerprint: String,
        keyManagers: Array<KeyManager>? = null,
        handshakeTimeoutMs: Int = 5_000
    ): Boolean {
        var innerSsl: SSLSocket? = null
        return try {
            socket.soTimeout = handshakeTimeoutMs
            val sslCtx = ProtocolCrypto.createSpkiPinningSslContext(expectedAppFingerprint, keyManagers)
            innerSsl = sslCtx.socketFactory.createSocket(socket, "127.0.0.1", 47823, true) as SSLSocket
            ProtocolCrypto.configureTls13Only(innerSsl)
            innerSsl.soTimeout = handshakeTimeoutMs
            innerSsl.startHandshake()
            true
        } catch (e: Exception) {
            if (hasFingerprintMismatchCause(e)) {
                throw TunnelException(TunnelError.WRONG_COMPUTER, "这不是你配对的那台电脑", e)
            }
            if (isClientCertRejectedError(e)) {
                throw TunnelException(TunnelError.PAIRING_REVOKED, "这台手机的配对已失效，请重新扫码", e)
            }
            false
        } finally {
            try {
                innerSsl?.close()
            } catch (_: Exception) {
            }
            try {
                socket.close()
            } catch (_: Exception) {
            }
        }
    }

    private fun classifySslError(address: HostPort, e: Exception): LanProbeResult {
        if (hasFingerprintMismatchCause(e)) {
            return LanProbeResult.FingerprintMismatch(address)
        }
        if (isClientCertRejectedError(e)) {
            return LanProbeResult.ClientCertRejected(address)
        }
        return LanProbeResult.Unreachable(address, e)
    }

    private fun isClientCertRejectedError(t: Throwable?): Boolean {
        var cur = t
        while (cur != null) {
            val msg = cur.message?.lowercase() ?: ""
            if (msg.contains("certificate_required") ||
                msg.contains("bad_certificate") ||
                msg.contains("unknown_ca") ||
                msg.contains("certificate_revoked")
            ) {
                return true
            }
            cur = cur.cause
        }
        return false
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
