package com.ccdesk.app.tunnel

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.net.InetAddress
import java.net.Proxy
import java.net.Socket
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.KeyFactory
import java.security.MessageDigest
import java.security.Principal
import java.security.PrivateKey
import java.security.PublicKey
import java.security.SecureRandom
import java.security.Signature
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.security.spec.X509EncodedKeySpec
import java.util.Base64
import java.util.Locale
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.KeyManager
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLEngine
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory
import javax.net.ssl.X509ExtendedKeyManager
import javax.net.ssl.X509TrustManager

/**
 * Cryptographic primitives strictly conforming to PROTOCOL.md v2:
 * - Unpadded base64url encoding/decoding
 * - SPKI DER SHA-256 fingerprint (`k` for Mac web port, `ak` for Mac app port, device pubkey in SAS)
 * - Certificate DER SHA-256 fingerprint (`rk` for Relay server cert, client cert allowlist hash)
 * - 6-digit SAS verification number per PROTOCOL.md §3.3
 * - Pure-JVM ASN.1 DER PKCS#10 CSR generation (ECDSA with SHA-256) and verification
 * - Strict TLS 1.3 + certificate/SPKI pinning SSLContext builders (never trusts arbitrary certs)
 */
object ProtocolCrypto {
    private val secureRandom = SecureRandom()
    private val b64UrlEncoder = Base64.getUrlEncoder().withoutPadding()
    private val b64UrlDecoder = Base64.getUrlDecoder()
    private val b64StdEncoder = Base64.getMimeEncoder(64, byteArrayOf('\n'.code.toByte()))
    private val b64UrlPattern = Regex("^[A-Za-z0-9_-]+$")

    // OIDs in DER form
    // 2.5.4.3 (id-at-commonName)
    private val OID_COMMON_NAME = byteArrayOf(0x06, 0x03, 0x55, 0x04, 0x03)
    // 1.2.840.10045.4.3.2 (ecdsa-with-SHA256)
    private val OID_ECDSA_WITH_SHA256 = byteArrayOf(
        0x06, 0x08, 0x2A, 0x86.toByte(), 0x48, 0xCE.toByte(), 0x3D, 0x04, 0x03, 0x02
    )

    fun base64UrlEncode(bytes: ByteArray): String = b64UrlEncoder.encodeToString(bytes)

    fun base64UrlDecode(text: String): ByteArray {
        require(text.isNotEmpty() && b64UrlPattern.matches(text)) {
            "Invalid unpadded base64url string"
        }
        return b64UrlDecoder.decode(text)
    }

    fun isValidBase64UrlOfByteLen(value: String, expectedBytes: Int): Boolean {
        return try {
            base64UrlDecode(value).size == expectedBytes
        } catch (_: Exception) {
            false
        }
    }

    fun sha256(data: ByteArray): ByteArray = MessageDigest.getInstance("SHA-256").digest(data)

    fun sha256Base64Url(data: ByteArray): String = base64UrlEncode(sha256(data))

    fun constantTimeEquals(a: ByteArray, b: ByteArray): Boolean = MessageDigest.isEqual(a, b)

    fun constantTimeEquals(a: String, b: String): Boolean {
        return MessageDigest.isEqual(
            a.toByteArray(StandardCharsets.UTF_8),
            b.toByteArray(StandardCharsets.UTF_8)
        )
    }

    /**
     * Computes `base64url(SHA-256(SPKI_DER))` from an X509Certificate (`k` and `ak`).
     */
    fun spkiFingerprint(cert: X509Certificate): String {
        val spkiDer = cert.publicKey.encoded
            ?: throw IllegalStateException("Certificate public key has no DER encoding")
        return spkiFingerprintFromSpkiDer(spkiDer)
    }

    fun spkiFingerprintFromSpkiDer(spkiDer: ByteArray): String = sha256Base64Url(spkiDer)

    /**
     * Computes `base64url(SHA-256(CERT_DER))` from an X509Certificate (`rk` for Relay cert).
     */
    fun certSha256Fingerprint(cert: X509Certificate): String = certSha256FingerprintFromDer(cert.encoded)

    fun certSha256FingerprintFromDer(certDer: ByteArray): String = sha256Base64Url(certDer)

    fun verifySpkiFingerprint(cert: X509Certificate?, expectedSpkiFingerprint: String): Boolean {
        if (cert == null || expectedSpkiFingerprint.isEmpty()) return false
        return try {
            constantTimeEquals(spkiFingerprint(cert), expectedSpkiFingerprint)
        } catch (_: Exception) {
            false
        }
    }

    fun verifyCertSha256(cert: X509Certificate?, expectedCertSha256: String): Boolean {
        if (cert == null || expectedCertSha256.isEmpty()) return false
        return try {
            constantTimeEquals(certSha256Fingerprint(cert), expectedCertSha256)
        } catch (_: Exception) {
            false
        }
    }

    /**
     * Computes the 6-digit SAS verification number per PROTOCOL.md §3.3:
     *   SHA-256("ccdesk-sas|" + pairCode + "|" + k + "|" + base64url(SHA-256(deviceSpkiDer)))
     *   first 4 bytes as unsigned big-endian 32-bit integer mod 1_000_000, zero-padded to 6 digits.
     */
    fun computeSasCode(
        pairCode: String,
        webFingerprintK: String,
        devicePublicKeySpkiDer: ByteArray
    ): String {
        val devKeyFp = spkiFingerprintFromSpkiDer(devicePublicKeySpkiDer)
        val input = "ccdesk-sas|$pairCode|$webFingerprintK|$devKeyFp"
        val digest = sha256(input.toByteArray(StandardCharsets.UTF_8))
        val u32 = ((digest[0].toLong() and 0xFFL) shl 24) or
            ((digest[1].toLong() and 0xFFL) shl 16) or
            ((digest[2].toLong() and 0xFFL) shl 8) or
            (digest[3].toLong() and 0xFFL)
        val num = (u32 % 1_000_000L).toInt()
        return String.format(Locale.US, "%06d", num)
    }

    /**
     * Extracts raw DER bytes from a PEM block with the given header/footer type (e.g. "PUBLIC KEY").
     */
    fun decodePemBlock(pem: String, blockType: String): ByteArray {
        val startMarker = "-----BEGIN $blockType-----"
        val endMarker = "-----END $blockType-----"
        val startIdx = pem.indexOf(startMarker)
        val endIdx = pem.indexOf(endMarker)
        require(startIdx >= 0 && endIdx > startIdx) { "Missing PEM block: $blockType" }
        val body = pem.substring(startIdx + startMarker.length, endIdx)
            .replace(Regex("\\s+"), "")
        return Base64.getDecoder().decode(body)
    }

    fun encodePemBlock(der: ByteArray, blockType: String): String {
        val b64 = b64StdEncoder.encodeToString(der)
        return "-----BEGIN $blockType-----\n$b64\n-----END $blockType-----\n"
    }

    fun parsePublicKeySpkiFromPem(pem: String): ByteArray = decodePemBlock(pem, "PUBLIC KEY")

    /**
     * Parses one or more PEM-encoded X.509 certificates into a chain array (leaf first).
     */
    fun parseCertChainPem(pem: String): Array<X509Certificate> {
        val factory = CertificateFactory.getInstance("X.509")
        val certs = ArrayList<X509Certificate>()
        val regex = Regex(
            "-----BEGIN CERTIFICATE-----([\\s\\S]*?)-----END CERTIFICATE-----"
        )
        for (match in regex.findAll(pem)) {
            val block = match.value.toByteArray(StandardCharsets.US_ASCII)
            val cert = factory.generateCertificate(ByteArrayInputStream(block)) as X509Certificate
            certs.add(cert)
        }
        require(certs.isNotEmpty()) { "No X.509 certificates found in PEM" }
        return certs.toTypedArray()
    }

    /**
     * Builds a standards-compliant PKCS#10 CSR (PEM) signed with SHA256withECDSA using [privateKey]
     * (works with both JVM EC private keys and AndroidKeyStore EC P-256 keys).
     */
    fun buildEcP256CsrPem(
        publicKey: PublicKey,
        privateKey: PrivateKey,
        commonName: String = "ccdesk-app"
    ): String {
        val spkiDer = publicKey.encoded
            ?: throw IllegalStateException("Public key has no DER SPKI encoding")

        // CertificationRequestInfo ::= SEQUENCE {
        //   version       INTEGER { v1(0) },
        //   subject       Name,
        //   subjectPKInfo SubjectPublicKeyInfo,
        //   attributes    [0] IMPLICIT Attributes
        // }
        val versionDer = byteArrayOf(0x02, 0x01, 0x00)
        val cnBytes = commonName.toByteArray(StandardCharsets.UTF_8)
        val cnUtf8 = derTlv(0x0C, cnBytes)
        val atv = derSequence(OID_COMMON_NAME, cnUtf8)
        val rdn = derSet(atv)
        val subjectName = derSequence(rdn)
        val emptyAttrs = byteArrayOf(0xA0.toByte(), 0x00)

        val criDer = derSequence(versionDer, subjectName, spkiDer, emptyAttrs)

        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(privateKey)
        signer.update(criDer)
        val sigBytes = signer.sign()

        val sigAlgDer = derSequence(OID_ECDSA_WITH_SHA256)
        val sigBitString = derBitString(sigBytes)

        val csrDer = derSequence(criDer, sigAlgDer, sigBitString)
        return encodePemBlock(csrDer, "CERTIFICATE REQUEST")
    }

    /**
     * Parses a PKCS#10 ECDSA-SHA256 CSR PEM, cryptographically verifies its self-signature,
     * and returns the embedded EC PublicKey.
     */
    fun verifyCsrPem(csrPem: String): PublicKey {
        val csrDer = decodePemBlock(csrPem, "CERTIFICATE REQUEST")
        val root = readDerElement(csrDer, 0)
        require(root.tag == 0x30 && root.nextOffset == csrDer.size) { "Invalid CSR outer SEQUENCE" }

        // 1. CertificationRequestInfo (raw bytes for signature verification)
        val cri = readDerElement(csrDer, root.valueOffset)
        require(cri.tag == 0x30) { "Invalid CertificationRequestInfo" }
        val criRaw = csrDer.copyOfRange(cri.startOffset, cri.nextOffset)

        // 2. SignatureAlgorithm
        val sigAlg = readDerElement(csrDer, cri.nextOffset)
        require(sigAlg.tag == 0x30) { "Invalid CSR signatureAlgorithm" }

        // 3. Signature BIT STRING
        val sigBit = readDerElement(csrDer, sigAlg.nextOffset)
        require(sigBit.tag == 0x03 && sigBit.valueLength > 1) { "Invalid CSR signature BIT STRING" }
        require(csrDer[sigBit.valueOffset] == 0.toByte()) { "Unexpected unused bits in CSR signature" }
        val sigBytes = csrDer.copyOfRange(sigBit.valueOffset + 1, sigBit.nextOffset)

        // Inside CertificationRequestInfo: version, subject, subjectPKInfo, attributes
        val version = readDerElement(csrDer, cri.valueOffset)
        require(version.tag == 0x02) { "Invalid CSR version" }
        val subject = readDerElement(csrDer, version.nextOffset)
        require(subject.tag == 0x30) { "Invalid CSR subject" }
        val spki = readDerElement(csrDer, subject.nextOffset)
        require(spki.tag == 0x30) { "Invalid CSR SPKI" }
        val spkiDer = csrDer.copyOfRange(spki.startOffset, spki.nextOffset)

        val pubKey = KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(spkiDer))
        val verifier = Signature.getInstance("SHA256withECDSA")
        verifier.initVerify(pubKey)
        verifier.update(criRaw)
        require(verifier.verify(sigBytes)) { "CSR signature verification failed" }
        return pubKey
    }

    /**
     * Enforces TLS 1.3 only on the given [SSLSocket].
     */
    fun configureTls13Only(sslSocket: SSLSocket) {
        val supported = sslSocket.supportedProtocols
        require("TLSv1.3" in supported) { "TLSv1.3 is not supported by this runtime" }
        sslSocket.enabledProtocols = arrayOf("TLSv1.3")
    }

    /**
     * Creates an SSLContext that trusts ONLY a server whose leaf certificate's SPKI SHA-256
     * fingerprint matches [expectedSpkiFingerprint] in constant time.
     * Optionally supplies [keyManagers] for mutual TLS (mTLS).
     */
    fun createSpkiPinningSslContext(
        expectedSpkiFingerprint: String,
        keyManagers: Array<KeyManager>? = null
    ): SSLContext {
        val tm = SpkiPinningTrustManager(expectedSpkiFingerprint)
        val ctx = SSLContext.getInstance("TLSv1.3")
        ctx.init(keyManagers, arrayOf(tm), secureRandom)
        return ctx
    }

    /**
     * Opens an [HttpsURLConnection] to our local loopback tunnel (`127.0.0.1`) enforcing:
     * - TLS 1.3 only
     * - Strict SPKI SHA-256 pinning against [expectedSpkiFingerprint] (`ak`)
     * - Mutual TLS client authentication via [keyManagers]
     * - Direct connection (`Proxy.NO_PROXY`), no redirects, no URLConnection cache
     */
    fun openPinnedLoopbackHttpsConnection(
        url: String,
        expectedSpkiFingerprint: String,
        keyManagers: Array<KeyManager>,
        connectTimeoutMs: Int,
        readTimeoutMs: Int
    ): HttpsURLConnection {
        val sslCtx = createSpkiPinningSslContext(expectedSpkiFingerprint, keyManagers)
        val tls13Factory = Tls13OnlySocketFactory(sslCtx.socketFactory)
        return (URL(url).openConnection(Proxy.NO_PROXY) as HttpsURLConnection).apply {
            sslSocketFactory = tls13Factory
            setHostnameVerifier { hostname, _ -> hostname == "127.0.0.1" }
            instanceFollowRedirects = false
            useCaches = false
            connectTimeout = connectTimeoutMs
            readTimeout = readTimeoutMs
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
                configureTls13Only(socket)
            }
            return socket
        }
    }

    /**
     * Creates an SSLContext that trusts ONLY a relay server whose leaf certificate's DER SHA-256
     * matches [expectedCertSha256] in constant time.
     */
    fun createCertSha256PinningSslContext(expectedCertSha256: String): SSLContext {
        val tm = CertSha256PinningTrustManager(expectedCertSha256)
        val ctx = SSLContext.getInstance("TLSv1.3")
        ctx.init(null, arrayOf(tm), secureRandom)
        return ctx
    }

    /**
     * Builds an X509ExtendedKeyManager that always returns the single paired device identity
     * ([privateKey] + [certChain]) when a server requests client authentication.
     */
    fun createSingleIdentityKeyManager(
        privateKey: PrivateKey,
        certChain: Array<X509Certificate>
    ): X509ExtendedKeyManager {
        val chainCopy = certChain.copyOf()
        return object : X509ExtendedKeyManager() {
            private val alias = "ccdesk-client"

            override fun getClientAliases(keyType: String?, issuers: Array<out Principal>?): Array<String> =
                arrayOf(alias)

            override fun chooseClientAlias(
                keyType: Array<out String>?,
                issuers: Array<out Principal>?,
                socket: Socket?
            ): String = alias

            override fun chooseEngineClientAlias(
                keyType: Array<out String>?,
                issuers: Array<out Principal>?,
                engine: SSLEngine?
            ): String = alias

            override fun getServerAliases(keyType: String?, issuers: Array<out Principal>?): Array<String>? = null

            override fun chooseServerAlias(
                keyType: String?,
                issuers: Array<out Principal>?,
                socket: Socket?
            ): String? = null

            override fun getCertificateChain(alias: String?): Array<X509Certificate>? =
                if (alias == this.alias) chainCopy.copyOf() else null

            override fun getPrivateKey(alias: String?): PrivateKey? =
                if (alias == this.alias) privateKey else null
        }
    }

    class FingerprintMismatchException : CertificateException("Server public key fingerprint mismatch")
    class RelayCertMismatchException : CertificateException("Relay certificate SHA-256 mismatch")

    private class SpkiPinningTrustManager(
        private val expectedSpkiFingerprint: String
    ) : X509TrustManager {
        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            throw CertificateException("Client certificates are not checked by this TrustManager")
        }

        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            if (chain.isNullOrEmpty() || !verifySpkiFingerprint(chain[0], expectedSpkiFingerprint)) {
                throw FingerprintMismatchException()
            }
        }

        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }

    private class CertSha256PinningTrustManager(
        private val expectedCertSha256: String
    ) : X509TrustManager {
        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            throw CertificateException("Client certificates are not checked by this TrustManager")
        }

        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            if (chain.isNullOrEmpty() || !verifyCertSha256(chain[0], expectedCertSha256)) {
                throw RelayCertMismatchException()
            }
        }

        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }

    // ---- Minimal ASN.1 DER helpers for PKCS#10 CSR ----

    private fun derLength(len: Int): ByteArray {
        return when {
            len < 0x80 -> byteArrayOf(len.toByte())
            len < 0x100 -> byteArrayOf(0x81.toByte(), len.toByte())
            len < 0x10000 -> byteArrayOf(0x82.toByte(), (len shr 8).toByte(), (len and 0xFF).toByte())
            else -> byteArrayOf(
                0x83.toByte(),
                (len shr 16).toByte(),
                ((len shr 8) and 0xFF).toByte(),
                (len and 0xFF).toByte()
            )
        }
    }

    private fun derTlv(tag: Int, content: ByteArray): ByteArray {
        val lenBytes = derLength(content.size)
        val out = ByteArrayOutputStream(1 + lenBytes.size + content.size)
        out.write(tag)
        out.write(lenBytes)
        out.write(content)
        return out.toByteArray()
    }

    private fun derSequence(vararg items: ByteArray): ByteArray {
        val out = ByteArrayOutputStream()
        for (it in items) out.write(it)
        return derTlv(0x30, out.toByteArray())
    }

    private fun derSet(vararg items: ByteArray): ByteArray {
        val out = ByteArrayOutputStream()
        for (it in items) out.write(it)
        return derTlv(0x31, out.toByteArray())
    }

    private fun derBitString(bytes: ByteArray): ByteArray {
        val content = ByteArray(bytes.size + 1)
        content[0] = 0x00 // 0 unused bits
        System.arraycopy(bytes, 0, content, 1, bytes.size)
        return derTlv(0x03, content)
    }

    private data class DerElement(
        val tag: Int,
        val startOffset: Int,
        val valueOffset: Int,
        val valueLength: Int,
        val nextOffset: Int
    )

    private fun readDerElement(data: ByteArray, offset: Int): DerElement {
        require(offset + 2 <= data.size) { "Truncated DER element" }
        val tag = data[offset].toInt() and 0xFF
        val firstLen = data[offset + 1].toInt() and 0xFF
        val valueOffset: Int
        val valueLen: Int
        if (firstLen < 0x80) {
            valueOffset = offset + 2
            valueLen = firstLen
        } else {
            val numBytes = firstLen and 0x7F
            require(numBytes in 1..3 && offset + 2 + numBytes <= data.size) { "Invalid DER length" }
            var len = 0
            for (i in 0 until numBytes) {
                len = (len shl 8) or (data[offset + 2 + i].toInt() and 0xFF)
            }
            valueOffset = offset + 2 + numBytes
            valueLen = len
        }
        val nextOffset = valueOffset + valueLen
        require(nextOffset <= data.size) { "DER element exceeds buffer" }
        return DerElement(tag, offset, valueOffset, valueLen, nextOffset)
    }
}
