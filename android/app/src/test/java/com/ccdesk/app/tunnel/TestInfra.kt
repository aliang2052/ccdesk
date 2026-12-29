package com.ccdesk.app.tunnel

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.math.BigInteger
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.PrivateKey
import java.security.PublicKey
import java.security.SecureRandom
import java.security.Signature
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.security.spec.ECGenParameterSpec
import java.text.SimpleDateFormat
import java.util.Collections
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import javax.net.ssl.KeyManager
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLServerSocket
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509TrustManager

/**
 * Pure-JVM cryptographic certificate builder + Fake Relay (outer TLS 1.3) + Fake Mac
 * (Web pairing port + mTLS 1.3 App port) strictly conforming to PROTOCOL.md v2.
 */
object TestCertUtil {
    private val rng = SecureRandom()

    private val OID_COMMON_NAME = byteArrayOf(0x06, 0x03, 0x55, 0x04, 0x03)
    private val OID_ECDSA_WITH_SHA256 = byteArrayOf(
        0x06, 0x08, 0x2A, 0x86.toByte(), 0x48, 0xCE.toByte(), 0x3D, 0x04, 0x03, 0x02
    )
    // 2.5.29.19 basicConstraints
    private val OID_BASIC_CONSTRAINTS = byteArrayOf(0x06, 0x03, 0x55, 0x1D, 0x13)
    // 2.5.29.37 extKeyUsage
    private val OID_EXT_KEY_USAGE = byteArrayOf(0x06, 0x03, 0x55, 0x1D, 0x25)
    // 1.3.6.1.5.5.7.3.1 serverAuth
    private val OID_EKU_SERVER_AUTH = byteArrayOf(0x06, 0x08, 0x2B, 0x06, 0x01, 0x05, 0x05, 0x07, 0x03, 0x01)
    // 1.3.6.1.5.5.7.3.2 clientAuth
    private val OID_EKU_CLIENT_AUTH = byteArrayOf(0x06, 0x08, 0x2B, 0x06, 0x01, 0x05, 0x05, 0x07, 0x03, 0x02)

    fun generateEcP256KeyPair(): KeyPair {
        val kpg = KeyPairGenerator.getInstance("EC")
        kpg.initialize(ECGenParameterSpec("secp256r1"), rng)
        return kpg.generateKeyPair()
    }

    fun signX509Cert(
        subjectCn: String,
        subjectPublicKey: PublicKey,
        issuerCn: String,
        issuerPrivateKey: PrivateKey,
        isCa: Boolean = false,
        clientAuthOnly: Boolean = false
    ): X509Certificate {
        val serial = BigInteger(120, rng).abs().add(BigInteger.ONE)
        val version = derTlv(0xA0, byteArrayOf(0x02, 0x01, 0x02)) // v3
        val serialDer = derInteger(serial.toByteArray())
        val sigAlg = derSequence(OID_ECDSA_WITH_SHA256)
        val issuerName = derName(issuerCn)
        val subjectName = derName(subjectCn)

        val now = System.currentTimeMillis()
        val notBefore = derUtcTime(Date(now - 60_000L))
        val notAfter = derUtcTime(Date(now + 365L * 86400_000L))
        val validity = derSequence(notBefore, notAfter)

        val spki = subjectPublicKey.encoded

        val exts = ArrayList<ByteArray>()
        if (isCa) {
            val bcValue = derSequence(byteArrayOf(0x01, 0x01, 0xFF.toByte())) // cA = TRUE
            exts.add(derSequence(OID_BASIC_CONSTRAINTS, byteArrayOf(0x01, 0x01, 0xFF.toByte()), derOctetString(bcValue)))
        } else {
            val bcValue = derSequence() // cA = FALSE
            exts.add(derSequence(OID_BASIC_CONSTRAINTS, byteArrayOf(0x01, 0x01, 0xFF.toByte()), derOctetString(bcValue)))
            val ekuOid = if (clientAuthOnly) OID_EKU_CLIENT_AUTH else OID_EKU_SERVER_AUTH
            exts.add(derSequence(OID_EXT_KEY_USAGE, derOctetString(derSequence(ekuOid))))
        }
        val extsDer = derTlv(0xA3, derSequence(*exts.toTypedArray()))

        val tbs = derSequence(version, serialDer, sigAlg, issuerName, validity, subjectName, spki, extsDer)
        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(issuerPrivateKey)
        signer.update(tbs)
        val sig = signer.sign()

        val certDer = derSequence(tbs, sigAlg, derBitString(sig))
        val cf = CertificateFactory.getInstance("X.509")
        return cf.generateCertificate(ByteArrayInputStream(certDer)) as X509Certificate
    }

    fun toPem(cert: X509Certificate): String = ProtocolCrypto.encodePemBlock(cert.encoded, "CERTIFICATE")

    fun randomToken32(): String {
        val b = ByteArray(32)
        rng.nextBytes(b)
        return ProtocolCrypto.base64UrlEncode(b)
    }

    fun randomRoom16(): String {
        val b = ByteArray(16)
        rng.nextBytes(b)
        return ProtocolCrypto.base64UrlEncode(b)
    }

    fun createServerSslContext(
        serverKey: PrivateKey,
        serverChain: Array<X509Certificate>,
        clientCaCert: X509Certificate? = null,
        allowedClientCertHashes: Set<String>? = null
    ): SSLContext {
        val km = object : javax.net.ssl.X509ExtendedKeyManager() {
            private val alias = "srv"
            override fun getClientAliases(keyType: String?, issuers: Array<out java.security.Principal>?) = null
            override fun chooseClientAlias(keyType: Array<out String>?, issuers: Array<out java.security.Principal>?, socket: Socket?) = null
            override fun getServerAliases(keyType: String?, issuers: Array<out java.security.Principal>?) = arrayOf(alias)
            override fun chooseServerAlias(keyType: String?, issuers: Array<out java.security.Principal>?, socket: Socket?) = alias
            override fun chooseEngineServerAlias(keyType: String?, issuers: Array<out java.security.Principal>?, engine: javax.net.ssl.SSLEngine?) = alias
            override fun getCertificateChain(alias: String?) = if (alias == this.alias) serverChain.copyOf() else null
            override fun getPrivateKey(alias: String?) = if (alias == this.alias) serverKey else null
        }

        val tms: Array<javax.net.ssl.TrustManager>? = if (clientCaCert != null) {
            arrayOf(object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                    if (chain.isNullOrEmpty()) throw CertificateException("No client certificate")
                    val leaf = chain[0]
                    try {
                        leaf.verify(clientCaCert.publicKey)
                    } catch (e: Exception) {
                        throw CertificateException("Client cert not issued by Mac CA", e)
                    }
                    if (allowedClientCertHashes != null) {
                        val hash = ProtocolCrypto.certSha256Fingerprint(leaf)
                        if (hash !in allowedClientCertHashes) {
                            throw CertificateException("Client cert revoked or not allowed")
                        }
                    }
                }

                override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                    throw CertificateException("Server check not supported")
                }

                override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf(clientCaCert)
            })
        } else {
            null
        }

        val ctx = SSLContext.getInstance("TLSv1.3")
        ctx.init(arrayOf(km), tms, rng)
        return ctx
    }

    private fun derName(cn: String): ByteArray {
        val cnUtf8 = derTlv(0x0C, cn.toByteArray(StandardCharsets.UTF_8))
        return derSequence(derSet(derSequence(OID_COMMON_NAME, cnUtf8)))
    }

    private fun derUtcTime(date: Date): ByteArray {
        val fmt = SimpleDateFormat("yyMMddHHmmss'Z'", Locale.US).apply {
            timeZone = TimeZone.getTimeZone("UTC")
        }
        return derTlv(0x17, fmt.format(date).toByteArray(StandardCharsets.US_ASCII))
    }

    private fun derInteger(bytes: ByteArray): ByteArray = derTlv(0x02, bytes)
    private fun derOctetString(bytes: ByteArray): ByteArray = derTlv(0x04, bytes)
    private fun derBitString(bytes: ByteArray): ByteArray {
        val out = ByteArray(bytes.size + 1)
        out[0] = 0
        System.arraycopy(bytes, 0, out, 1, bytes.size)
        return derTlv(0x03, out)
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

    private fun derTlv(tag: Int, content: ByteArray): ByteArray {
        val len = content.size
        val lenBytes = when {
            len < 0x80 -> byteArrayOf(len.toByte())
            len < 0x100 -> byteArrayOf(0x81.toByte(), len.toByte())
            else -> byteArrayOf(0x82.toByte(), (len shr 8).toByte(), (len and 0xFF).toByte())
        }
        val out = ByteArrayOutputStream(1 + lenBytes.size + len)
        out.write(tag)
        out.write(lenBytes)
        out.write(content)
        return out.toByteArray()
    }
}

/**
 * Protocol v2 Fake Relay Server (outer TLS 1.3, client-speaks-first, hashed room/host/dev tokens,
 * silent close on auth error, offline/busy errors, optional sticky payload test mode).
 */
class FakeRelayServer(
    val room: String,
    val hostToken: String,
    private val authRejectDelayMs: Long = 60L
) : AutoCloseable {
    val keyPair = TestCertUtil.generateEcP256KeyPair()
    val cert = TestCertUtil.signX509Cert("ccdesk-relay", keyPair.public, "ccdesk-relay", keyPair.private)
    val certSha256: String = ProtocolCrypto.certSha256Fingerprint(cert)

    private val hostTokenHash = ProtocolCrypto.sha256Base64Url(hostToken.toByteArray(StandardCharsets.UTF_8))
    private val allowedDevHashes: MutableSet<String> = Collections.newSetFromMap(ConcurrentHashMap())

    @Volatile
    var forceBusy: Boolean = false

    @Volatile
    var stickyBytesAfterOk: ByteArray? = null

    @Volatile
    private var hostSocket: SSLSocket? = null
    private val hostWriteLock = Any()

    private val pendingCids = ConcurrentHashMap<String, PendingPair>()
    private val activePhoneSockets: MutableSet<Socket> = Collections.newSetFromMap(ConcurrentHashMap())
    private val running = AtomicBoolean(false)
    private val pool: ExecutorService = Executors.newCachedThreadPool()
    private lateinit var serverSocket: SSLServerSocket

    val port: Int
        get() = serverSocket.localPort

    private class PendingPair(val phoneSocket: SSLSocket) {
        val latch = CountDownLatch(1)
        @Volatile
        var dataSocket: SSLSocket? = null
    }

    fun start(): Int {
        val ctx = TestCertUtil.createServerSslContext(keyPair.private, arrayOf(cert))
        serverSocket = ctx.serverSocketFactory.createServerSocket(0, 128, InetAddress.getByName("127.0.0.1")) as SSLServerSocket
        serverSocket.enabledProtocols = arrayOf("TLSv1.3")
        running.set(true)
        pool.execute { acceptLoop() }
        return serverSocket.localPort
    }

    fun setAllowedDeviceTokens(tokens: Collection<String>) {
        allowedDevHashes.clear()
        for (t in tokens) {
            allowedDevHashes.add(ProtocolCrypto.sha256Base64Url(t.toByteArray(StandardCharsets.UTF_8)))
        }
    }

    fun disconnectHost() {
        val h = hostSocket
        hostSocket = null
        try {
            h?.close()
        } catch (_: Exception) {
        }
    }

    private fun acceptLoop() {
        while (running.get()) {
            val client = try {
                serverSocket.accept() as SSLSocket
            } catch (_: IOException) {
                if (!running.get()) break
                continue
            }
            pool.execute { handleConn(client) }
        }
    }

    private fun handleConn(sock: SSLSocket) {
        try {
            sock.soTimeout = 5_000
            sock.startHandshake()
            sock.soTimeout = 3_000
            val line = RelayHandshake.readLineStrict(sock.inputStream, 512)
            val obj = MiniJson.parseObject(line)
            val role = obj["role"] as? String
            val r = obj["room"] as? String
            val tok = obj["tok"] as? String
            if (r != room || tok.isNullOrEmpty()) {
                silentReject(sock)
                return
            }
            val tokHash = ProtocolCrypto.sha256Base64Url(tok.toByteArray(StandardCharsets.UTF_8))
            when (role) {
                "host" -> {
                    if (!ProtocolCrypto.constantTimeEquals(tokHash, hostTokenHash)) {
                        silentReject(sock)
                        return
                    }
                    handleHost(sock)
                }
                "data" -> {
                    val cid = obj["cid"] as? String
                    if (!ProtocolCrypto.constantTimeEquals(tokHash, hostTokenHash) || cid.isNullOrEmpty()) {
                        silentReject(sock)
                        return
                    }
                    handleData(sock, cid)
                }
                "phone" -> {
                    if (tokHash !in allowedDevHashes) {
                        silentReject(sock)
                        return
                    }
                    handlePhone(sock)
                }
                else -> silentReject(sock)
            }
        } catch (_: Exception) {
            closeQuietly(sock)
        }
    }

    private fun handleHost(sock: SSLSocket) {
        val old = hostSocket
        hostSocket = sock
        closeQuietly(old)

        writeLine(sock, """{"ok":true}""")
        sock.soTimeout = 0
        try {
            while (running.get() && hostSocket === sock) {
                val line = RelayHandshake.readLineStrict(sock.inputStream, 4096)
                val obj = MiniJson.parseObject(line)
                val allow = obj["allow"] as? List<*>
                if (allow != null) {
                    val next = HashSet<String>()
                    for (item in allow) {
                        if (item is String) next.add(item)
                    }
                    allowedDevHashes.clear()
                    allowedDevHashes.addAll(next)
                }
            }
        } catch (_: Exception) {
        } finally {
            if (hostSocket === sock) hostSocket = null
            closeQuietly(sock)
        }
    }

    private fun handleData(dataSock: SSLSocket, cid: String) {
        val pending = pendingCids.remove(cid)
        if (pending == null) {
            silentReject(dataSock)
            return
        }
        pending.dataSocket = dataSock
        pending.latch.countDown()
    }

    private fun handlePhone(phoneSock: SSLSocket) {
        if (forceBusy) {
            writeLine(phoneSock, """{"err":"busy"}""")
            closeQuietly(phoneSock)
            return
        }

        // Special mode: stickyBytesAfterOk tests phone reading {"ok":true}\n glued with payload bytes
        val sticky = stickyBytesAfterOk
        if (sticky != null) {
            val combined = ByteArrayOutputStream()
            combined.write("{\"ok\":true}\n".toByteArray(StandardCharsets.UTF_8))
            combined.write(sticky)
            phoneSock.outputStream.write(combined.toByteArray())
            phoneSock.outputStream.flush()
            phoneSock.soTimeout = 0
            try {
                // Keep open briefly until client finishes reading sticky bytes
                phoneSock.inputStream.read()
            } catch (_: Exception) {
            } finally {
                closeQuietly(phoneSock)
            }
            return
        }

        val h = hostSocket
        if (h == null || h.isClosed) {
            writeLine(phoneSock, """{"err":"offline"}""")
            closeQuietly(phoneSock)
            return
        }

        val cid = TestCertUtil.randomRoom16()
        val pending = PendingPair(phoneSock)
        pendingCids[cid] = pending

        try {
            synchronized(hostWriteLock) {
                writeLine(h, MiniJson.stringify(linkedMapOf("open" to cid, "ip" to "127.0.0.1")))
            }
        } catch (_: Exception) {
            pendingCids.remove(cid)
            writeLine(phoneSock, """{"err":"offline"}""")
            closeQuietly(phoneSock)
            return
        }

        val ok = pending.latch.await(5, TimeUnit.SECONDS)
        val dataSock = pending.dataSocket
        if (!ok || dataSock == null) {
            pendingCids.remove(cid)
            writeLine(phoneSock, """{"err":"busy"}""")
            closeQuietly(phoneSock)
            return
        }

        activePhoneSockets.add(phoneSock)
        try {
            writeLine(phoneSock, """{"ok":true}""")
            writeLine(dataSock, """{"ok":true}""")
            phoneSock.soTimeout = 0
            dataSock.soTimeout = 0
            StreamBridge.bridge(phoneSock, dataSock, pool)
        } finally {
            activePhoneSockets.remove(phoneSock)
            closeQuietly(phoneSock)
            closeQuietly(dataSock)
        }
    }

    private fun silentReject(sock: Socket) {
        try {
            Thread.sleep(authRejectDelayMs)
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        }
        closeQuietly(sock)
    }

    private fun writeLine(sock: Socket, json: String) {
        val out = sock.outputStream
        out.write((json + "\n").toByteArray(StandardCharsets.UTF_8))
        out.flush()
    }

    private fun closeQuietly(s: Socket?) {
        try {
            s?.close()
        } catch (_: Exception) {
        }
    }

    override fun close() {
        running.set(false)
        closeQuietly(hostSocket)
        for (s in activePhoneSockets.toList()) closeQuietly(s)
        try {
            serverSocket.close()
        } catch (_: Exception) {
        }
        pool.shutdownNow()
    }
}

/**
 * Protocol v2 Fake Mac Server:
 * - Private CA that signs device CSRs (only taking CSR public key, clientAuth EKU).
 * - Web port (TLS 1.3/1.2) serving `/pair/app` and `/pair/app/wait` with SAS calculation & one-time codes.
 * - App port (TLS 1.3, CERT_REQUIRED, Mac CA + cert SHA-256 allowlist) serving both LAN direct and
 *   Relay host+data outbound connections.
 */
class FakeMacServer(
    val computerName: String = "TestMac"
) : AutoCloseable {
    val caKeyPair = TestCertUtil.generateEcP256KeyPair()
    val caCert = TestCertUtil.signX509Cert("CCDesk-Mac-CA", caKeyPair.public, "CCDesk-Mac-CA", caKeyPair.private, isCa = true)

    val webKeyPair = TestCertUtil.generateEcP256KeyPair()
    val webCert = TestCertUtil.signX509Cert("CCDesk-Web", webKeyPair.public, "CCDesk-Mac-CA", caKeyPair.private)
    val webFingerprintK: String = ProtocolCrypto.spkiFingerprint(webCert)

    val appKeyPair = TestCertUtil.generateEcP256KeyPair()
    val appCert = TestCertUtil.signX509Cert("CCDesk-App", appKeyPair.public, "CCDesk-Mac-CA", caKeyPair.private)
    val appFingerprintAk: String = ProtocolCrypto.spkiFingerprint(appCert)

    val allowedClientCertHashes: MutableSet<String> = CopyOnWriteArraySet()
    val validCookies: MutableSet<String> = CopyOnWriteArraySet()

    @Volatile
    var relayConfigToDeliver: RelayConfig? = null

    @Volatile
    var nextPairDecision: String = "ok" // "ok", "denied", "expired"

    @Volatile
    var waitPollsBeforeDecision: Int = 1

    @Volatile
    var appStreamHandler: ((SSLSocket) -> Unit)? = null

    @Volatile
    var verifyTreatRequestAsLan: Boolean = true

    @Volatile
    var verifyDeviceId: String = "dev-123"

    @Volatile
    var verifyEnrolledPubKey: PublicKey? = null

    @Volatile
    var verifyOk: Boolean = false

    private val activeVerifyNonce = AtomicReference<String?>(null)

    val lastComputedSas = AtomicReference<String?>(null)

    private val activePairCodes = ConcurrentHashMap<String, Boolean>()
    private val pendingPairRequests = ConcurrentHashMap<String, PairRequest>()
    private val running = AtomicBoolean(false)
    private val pool = Executors.newCachedThreadPool()

    private lateinit var webServerSocket: SSLServerSocket
    private lateinit var appServerSocket: SSLServerSocket
    private lateinit var appSslContext: SSLContext

    @Volatile
    private var relayControlSock: SSLSocket? = null

    val webPort: Int get() = webServerSocket.localPort
    val appPort: Int get() = appServerSocket.localPort

    private class PairRequest(
        val id: String,
        val waitSecret: String,
        val devicePubKey: PublicKey,
        val deviceName: String,
        var polls: Int = 0,
        var delivered: Boolean = false
    )

    fun start() {
        val webCtx = TestCertUtil.createServerSslContext(webKeyPair.private, arrayOf(webCert))
        webServerSocket = webCtx.serverSocketFactory.createServerSocket(0, 64, InetAddress.getByName("127.0.0.1")) as SSLServerSocket

        appSslContext = TestCertUtil.createServerSslContext(
            serverKey = appKeyPair.private,
            serverChain = arrayOf(appCert),
            clientCaCert = caCert,
            allowedClientCertHashes = allowedClientCertHashes
        )
        appServerSocket = appSslContext.serverSocketFactory.createServerSocket(0, 128, InetAddress.getByName("127.0.0.1")) as SSLServerSocket
        appServerSocket.enabledProtocols = arrayOf("TLSv1.3")
        appServerSocket.needClientAuth = true

        running.set(true)
        pool.execute { acceptWebLoop() }
        pool.execute { acceptAppLoop() }
    }

    fun issuePairCode(code: String = TestCertUtil.randomToken32()): String {
        activePairCodes[code] = true
        return code
    }

    fun buildQrUrl(code: String, host: String = "127.0.0.1"): String {
        val payload = MiniJson.stringify(
            linkedMapOf(
                "v" to 2,
                "n" to computerName,
                "k" to webFingerprintK,
                "a" to listOf("$host:$webPort")
            )
        )
        val b64 = ProtocolCrypto.base64UrlEncode(payload.toByteArray(StandardCharsets.UTF_8))
        return "https://$host:$webPort/pair#$code.$b64"
    }

    /**
     * Provisions a device directly (for tunnel unit tests) and returns (certPem, certHash, cookie).
     */
    fun provisionDevice(devicePublicKey: PublicKey): Triple<String, String, String> {
        val cert = TestCertUtil.signX509Cert(
            subjectCn = "ccdesk-device",
            subjectPublicKey = devicePublicKey,
            issuerCn = "CCDesk-Mac-CA",
            issuerPrivateKey = caKeyPair.private,
            isCa = false,
            clientAuthOnly = true
        )
        val certHash = ProtocolCrypto.certSha256Fingerprint(cert)
        allowedClientCertHashes.add(certHash)
        val cookie = "__Host-ccphone=dev1.${TestCertUtil.randomToken32()}"
        validCookies.add(cookie)
        return Triple(TestCertUtil.toPem(cert), certHash, cookie)
    }

    /**
     * Connects this FakeMac as `host` to a [FakeRelayServer] and spawns `data` connections
     * forwarded directly to our App port (mTLS 1.3).
     */
    fun connectToRelay(relay: FakeRelayServer, allowedDevTokens: List<String>) {
        val ctx = ProtocolCrypto.createCertSha256PinningSslContext(relay.certSha256)
        val sock = ctx.socketFactory.createSocket("127.0.0.1", relay.port) as SSLSocket
        ProtocolCrypto.configureTls13Only(sock)
        sock.startHandshake()
        relayControlSock = sock

        val hostHello = MiniJson.stringify(
            linkedMapOf("role" to "host", "room" to relay.room, "tok" to relay.hostToken)
        ) + "\n"
        sock.outputStream.write(hostHello.toByteArray(StandardCharsets.UTF_8))
        sock.outputStream.flush()

        val resp = RelayHandshake.readLineStrict(sock.inputStream, 512)
        require(MiniJson.parseObject(resp)["ok"] == true) { "Host login failed: $resp" }

        val allowHashes = allowedDevTokens.map {
            ProtocolCrypto.sha256Base64Url(it.toByteArray(StandardCharsets.UTF_8))
        }
        val allowMsg = MiniJson.stringify(linkedMapOf("allow" to allowHashes)) + "\n"
        sock.outputStream.write(allowMsg.toByteArray(StandardCharsets.UTF_8))
        sock.outputStream.flush()

        pool.execute {
            try {
                while (running.get() && !sock.isClosed) {
                    val line = RelayHandshake.readLineStrict(sock.inputStream, 1024)
                    val obj = MiniJson.parseObject(line)
                    val cid = obj["open"] as? String
                    if (cid != null) {
                        pool.execute { openRelayDataToAppPort(relay, cid) }
                    }
                }
            } catch (_: Exception) {
            }
        }
    }

    private fun openRelayDataToAppPort(relay: FakeRelayServer, cid: String) {
        var dataSock: SSLSocket? = null
        var localApp: Socket? = null
        try {
            val ctx = ProtocolCrypto.createCertSha256PinningSslContext(relay.certSha256)
            dataSock = ctx.socketFactory.createSocket("127.0.0.1", relay.port) as SSLSocket
            ProtocolCrypto.configureTls13Only(dataSock)
            dataSock.startHandshake()

            val msg = MiniJson.stringify(
                linkedMapOf("role" to "data", "room" to relay.room, "cid" to cid, "tok" to relay.hostToken)
            ) + "\n"
            dataSock.outputStream.write(msg.toByteArray(StandardCharsets.UTF_8))
            dataSock.outputStream.flush()

            val okLine = RelayHandshake.readLineStrict(dataSock.inputStream, 512)
            if (MiniJson.parseObject(okLine)["ok"] != true) return

            localApp = Socket()
            localApp.connect(InetSocketAddress("127.0.0.1", appPort), 2_000)
            localApp.tcpNoDelay = true
            StreamBridge.bridge(dataSock, localApp, pool)
        } catch (_: Exception) {
        } finally {
            try {
                dataSock?.close()
            } catch (_: Exception) {
            }
            try {
                localApp?.close()
            } catch (_: Exception) {
            }
        }
    }

    private fun acceptWebLoop() {
        while (running.get()) {
            val sock = try {
                webServerSocket.accept() as SSLSocket
            } catch (_: IOException) {
                if (!running.get()) break
                continue
            }
            pool.execute { handleWebHttp(sock) }
        }
    }

    private fun acceptAppLoop() {
        while (running.get()) {
            val sock = try {
                appServerSocket.accept() as SSLSocket
            } catch (_: IOException) {
                if (!running.get()) break
                continue
            }
            pool.execute { handleAppClient(sock) }
        }
    }

    private fun handleAppClient(sock: SSLSocket) {
        try {
            sock.soTimeout = 10_000
            sock.startHandshake()
            val custom = appStreamHandler
            if (custom != null) {
                custom(sock)
                return
            }
            // Default minimal HTTP handler on App port (verifies Cookie + serves /api/app/relay)
            val req = readSimpleHttpRequest(sock.inputStream) ?: return
            val cookie = req.headers["cookie"] ?: ""
            if (validCookies.none { cookie.contains(it) }) {
                writeHttpJson(sock.outputStream, 403, """{"error":"forbidden"}""")
                return
            }
            when (req.path) {
                "/api/app/relay", "/api/app/relay?need=1" -> {
                    // Like the real Mac: the token is only handed out when the phone says it has none.
                    val map = relayConfigToDeliver?.toJsonMap()
                    val out = if (req.path.endsWith("need=1")) map else map?.minus("t")
                    val body = MiniJson.stringify(linkedMapOf("relay" to out))
                    writeHttpJson(sock.outputStream, 200, body)
                }
                "/api/app/verify" -> handleAppVerify(req, sock.outputStream)
                else -> {
                    writeHttpJson(sock.outputStream, 200, """{"ok":true}""")
                }
            }
        } catch (_: Exception) {
        } finally {
            try {
                sock.close()
            } catch (_: Exception) {
            }
        }
    }

    private fun handleAppVerify(req: SimpleHttpReq, out: java.io.OutputStream) {
        if (req.method == "GET") {
            val nonce = TestCertUtil.randomToken32()
            activeVerifyNonce.set(nonce)
            val body = MiniJson.stringify(
                linkedMapOf(
                    "id" to verifyDeviceId,
                    "enrolled" to (verifyEnrolledPubKey != null),
                    "ok" to verifyOk,
                    "nonce" to nonce
                )
            )
            writeHttpJson(out, 200, body)
            return
        }
        if (req.method != "POST") {
            writeHttpJson(out, 405, """{"error":"method not allowed"}""")
            return
        }
        val obj = try {
            MiniJson.parseObject(req.body)
        } catch (_: Exception) {
            writeHttpJson(out, 400, """{"error":"bad json"}""")
            return
        }
        val nonce = obj["nonce"] as? String ?: ""
        val sigB64 = obj["sig"] as? String ?: ""
        val expectedNonce = activeVerifyNonce.getAndSet(null)
        if (expectedNonce == null || !ProtocolCrypto.constantTimeEquals(expectedNonce, nonce)) {
            writeHttpJson(out, 400, """{"error":"验证挑战已失效，请重试"}""")
            return
        }
        val sigBytes = try {
            ProtocolCrypto.base64UrlDecode(sigB64)
        } catch (_: Exception) {
            writeHttpJson(out, 400, """{"error":"签名格式错误"}""")
            return
        }
        val enrollB64 = obj["enroll"] as? String
        if (enrollB64 != null) {
            if (!verifyTreatRequestAsLan) {
                writeHttpJson(out, 403, """{"error":"只能在局域网内登记"}""")
                return
            }
            val pubKey = try {
                val spki = ProtocolCrypto.base64UrlDecode(enrollB64)
                java.security.KeyFactory.getInstance("EC")
                    .generatePublic(java.security.spec.X509EncodedKeySpec(spki))
            } catch (_: Exception) {
                writeHttpJson(out, 400, """{"error":"公钥格式错误"}""")
                return
            }
            val msg = VerifyProtocol.enrollSigningInput(verifyDeviceId, nonce).toByteArray(StandardCharsets.UTF_8)
            val v = Signature.getInstance("SHA256withECDSA")
            v.initVerify(pubKey)
            v.update(msg)
            if (!v.verify(sigBytes)) {
                writeHttpJson(out, 400, """{"error":"登记签名无效"}""")
                return
            }
            verifyEnrolledPubKey = pubKey
            writeHttpJson(out, 200, """{"ok":true}""")
        } else {
            val pubKey = verifyEnrolledPubKey
            if (pubKey == null) {
                writeHttpJson(out, 403, """{"error":"尚未登记验证密钥"}""")
                return
            }
            val msg = VerifyProtocol.verifySigningInput(verifyDeviceId, nonce).toByteArray(StandardCharsets.UTF_8)
            val v = Signature.getInstance("SHA256withECDSA")
            v.initVerify(pubKey)
            v.update(msg)
            if (!v.verify(sigBytes)) {
                writeHttpJson(out, 403, """{"error":"签名校验失败"}""")
                return
            }
            verifyOk = true
            writeHttpJson(out, 200, """{"ok":true,"until":1800}""")
        }
    }

    private fun handleWebHttp(sock: SSLSocket) {
        try {
            sock.soTimeout = 5_000
            sock.startHandshake()
            val req = readSimpleHttpRequest(sock.inputStream) ?: return
            val bodyObj = try {
                MiniJson.parseObject(req.body)
            } catch (_: Exception) {
                writeHttpJson(sock.outputStream, 400, """{"error":"bad json"}""")
                return
            }

            when (req.path) {
                "/pair/app" -> {
                    val code = bodyObj["code"] as? String ?: ""
                    val csrPem = bodyObj["csr"] as? String ?: ""
                    val name = bodyObj["name"] as? String ?: "Phone"
                    if (activePairCodes.remove(code) == null) {
                        writeHttpJson(sock.outputStream, 400, """{"error":"二维码已过期或已被使用"}""")
                        return
                    }
                    val pubKey = try {
                        ProtocolCrypto.verifyCsrPem(csrPem)
                    } catch (_: Exception) {
                        writeHttpJson(sock.outputStream, 400, """{"error":"CSR 无效"}""")
                        return
                    }
                    val sas = ProtocolCrypto.computeSasCode(code, webFingerprintK, pubKey.encoded)
                    lastComputedSas.set(sas)

                    val id = TestCertUtil.randomRoom16()
                    val wait = TestCertUtil.randomToken32()
                    pendingPairRequests[id] = PairRequest(id, wait, pubKey, name)
                    writeHttpJson(sock.outputStream, 200, MiniJson.stringify(linkedMapOf("id" to id, "wait" to wait)))
                }
                "/pair/app/wait" -> {
                    val id = bodyObj["id"] as? String ?: ""
                    val wait = bodyObj["wait"] as? String ?: ""
                    val pr = pendingPairRequests[id]
                    if (pr == null || !ProtocolCrypto.constantTimeEquals(pr.waitSecret, wait) || pr.delivered) {
                        writeHttpJson(sock.outputStream, 200, """{"state":"expired"}""")
                        return
                    }
                    pr.polls++
                    if (pr.polls <= waitPollsBeforeDecision) {
                        writeHttpJson(sock.outputStream, 200, """{"state":"waiting"}""")
                        return
                    }
                    pr.delivered = true
                    pendingPairRequests.remove(id)
                    when (nextPairDecision) {
                        "denied" -> writeHttpJson(sock.outputStream, 200, """{"state":"denied"}""")
                        "expired" -> writeHttpJson(sock.outputStream, 200, """{"state":"expired"}""")
                        else -> {
                            val (certPem, _, cookie) = provisionDevice(pr.devicePubKey)
                            val resp = linkedMapOf<String, Any?>(
                                "state" to "ok",
                                "cert" to certPem,
                                "cookie" to cookie,
                                "app" to appPort,
                                "ak" to appFingerprintAk,
                                "relay" to relayConfigToDeliver?.toJsonMap()
                            )
                            writeHttpJson(sock.outputStream, 200, MiniJson.stringify(resp))
                        }
                    }
                }
                else -> writeHttpJson(sock.outputStream, 404, """{"error":"not found"}""")
            }
        } catch (_: Exception) {
        } finally {
            try {
                sock.close()
            } catch (_: Exception) {
            }
        }
    }

    private data class SimpleHttpReq(val method: String, val path: String, val headers: Map<String, String>, val body: String)

    private fun readSimpleHttpRequest(input: java.io.InputStream): SimpleHttpReq? {
        val headerBuf = ByteArrayOutputStream()
        var p3 = -1; var p2 = -1; var p1 = -1
        while (true) {
            val b = input.read()
            if (b == -1) return null
            headerBuf.write(b)
            if (p3 == '\r'.code && p2 == '\n'.code && p1 == '\r'.code && b == '\n'.code) break
            p3 = p2; p2 = p1; p1 = b
        }
        val lines = String(headerBuf.toByteArray(), StandardCharsets.ISO_8859_1).split("\r\n")
        val first = lines.firstOrNull()?.split(' ') ?: return null
        if (first.size < 2) return null
        val headers = LinkedHashMap<String, String>()
        for (i in 1 until lines.size) {
            val idx = lines[i].indexOf(':')
            if (idx > 0) {
                headers[lines[i].substring(0, idx).trim().lowercase(Locale.US)] = lines[i].substring(idx + 1).trim()
            }
        }
        val cl = headers["content-length"]?.toIntOrNull() ?: 0
        val bodyBytes = ByteArray(cl)
        var read = 0
        while (read < cl) {
            val n = input.read(bodyBytes, read, cl - read)
            if (n < 0) break
            read += n
        }
        return SimpleHttpReq(first[0], first[1], headers, String(bodyBytes, StandardCharsets.UTF_8))
    }

    private fun writeHttpJson(out: java.io.OutputStream, status: Int, json: String) {
        val bytes = json.toByteArray(StandardCharsets.UTF_8)
        val hdr = "HTTP/1.1 $status OK\r\nContent-Type: application/json\r\nContent-Length: ${bytes.size}\r\nConnection: close\r\n\r\n"
        out.write(hdr.toByteArray(StandardCharsets.US_ASCII))
        out.write(bytes)
        out.flush()
    }

    override fun close() {
        running.set(false)
        try {
            relayControlSock?.close()
        } catch (_: Exception) {
        }
        try {
            webServerSocket.close()
        } catch (_: Exception) {
        }
        try {
            appServerSocket.close()
        } catch (_: Exception) {
        }
        pool.shutdownNow()
    }
}
