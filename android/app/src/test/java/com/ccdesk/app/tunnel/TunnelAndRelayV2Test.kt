package com.ccdesk.app.tunnel

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.util.Random
import java.util.concurrent.Callable
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import javax.net.ssl.KeyManager
import javax.net.ssl.SSLSocket

/**
 * Full end-to-end JVM tests for PROTOCOL.md v2 LocalTunnelServer, RouteSelector, LanProbe,
 * RelayHandshake (outer TLS 1.3), and mutual TLS 1.3 against FakeRelayServer + FakeMacServer.
 */
class TunnelAndRelayV2Test {

    private data class TestFixture(
        val mac: FakeMacServer,
        val relay: FakeRelayServer,
        val devKeyPair: java.security.KeyPair,
        val devCertPem: String,
        val devCertHash: String,
        val devToken: String,
        val cookie: String,
        val peer: PeerProfile,
        val keyManagers: Array<KeyManager>
    ) : AutoCloseable {
        override fun close() {
            mac.close()
            relay.close()
        }
    }

    private fun createFixture(includeLan: Boolean = true, includeRelay: Boolean = true): TestFixture {
        val room = TestCertUtil.randomRoom16()
        val hostTok = TestCertUtil.randomToken32()
        val devTok = TestCertUtil.randomToken32()

        val relay = FakeRelayServer(room = room, hostToken = hostTok)
        relay.start()

        val mac = FakeMacServer("MacBook-Pro")
        mac.start()

        val devKp = TestCertUtil.generateEcP256KeyPair()
        val (certPem, certHash, cookie) = mac.provisionDevice(devKp.public)
        val chain = ProtocolCrypto.parseCertChainPem(certPem)
        val kms = arrayOf<KeyManager>(ProtocolCrypto.createSingleIdentityKeyManager(devKp.private, chain))

        if (includeRelay) {
            mac.connectToRelay(relay, listOf(devTok))
            // Wait briefly for relay host connection to settle
            Thread.sleep(60)
        }

        val relayCfg = if (includeRelay) {
            RelayConfig(HostPort("127.0.0.1", relay.port), relay.certSha256, room, devTok)
        } else {
            null
        }
        val lanAddrs = if (includeLan) listOf(HostPort("127.0.0.1", mac.appPort)) else emptyList()

        val peer = PeerProfile(
            id = "peer-1",
            name = mac.computerName,
            keyAlias = "alias-1",
            clientCertPem = certPem,
            appPort = mac.appPort,
            appFingerprint = mac.appFingerprintAk,
            lanAddresses = lanAddrs,
            lastGoodLan = lanAddrs.firstOrNull(),
            relay = relayCfg,
            addedAt = System.currentTimeMillis()
        )
        return TestFixture(mac, relay, devKp, certPem, certHash, devTok, cookie, peer, kms)
    }

    private fun connectInnerMtls(
        port: Int,
        expectedAk: String,
        keyManagers: Array<KeyManager>?
    ): SSLSocket {
        val ctx = ProtocolCrypto.createSpkiPinningSslContext(expectedAk, keyManagers)
        val sock = ctx.socketFactory.createSocket("127.0.0.1", port) as SSLSocket
        ProtocolCrypto.configureTls13Only(sock)
        sock.soTimeout = 15_000
        sock.startHandshake()
        return sock
    }

    @Test
    fun relayHandshake_rejectsWrongRelayCertHash() {
        createFixture(includeLan = false, includeRelay = true).use { fx ->
            val badRk = ProtocolCrypto.sha256Base64Url("wrong-relay-cert".toByteArray())
            val badRelay = fx.peer.relay!!.copy(certSha256 = badRk)
            try {
                RelayHandshake.openPhoneTunnel(badRelay)
                fail("Expected RelayCertMismatch to be rejected")
            } catch (e: TunnelException) {
                assertEquals(TunnelError.RELAY_UNREACHABLE, e.error)
                assertTrue(e.message!!.contains("证书"))
            }
        }
    }

    @Test
    fun relayHandshake_handlesSilentClose_offline_andBusy() {
        createFixture(includeLan = false, includeRelay = true).use { fx ->
            // 1. Revoked / unknown device token -> relay silently closes after delay -> RELAY_REFUSED
            val badTokRelay = fx.peer.relay!!.copy(token = TestCertUtil.randomToken32())
            try {
                RelayHandshake.openPhoneTunnel(badTokRelay)
                fail("Expected RELAY_REFUSED on silent close")
            } catch (e: TunnelException) {
                assertEquals(TunnelError.RELAY_REFUSED, e.error)
            }

            // 2. Relay busy -> RELAY_UNREACHABLE
            fx.relay.forceBusy = true
            try {
                RelayHandshake.openPhoneTunnel(fx.peer.relay)
                fail("Expected RELAY_UNREACHABLE on busy")
            } catch (e: TunnelException) {
                assertEquals(TunnelError.RELAY_UNREACHABLE, e.error)
            } finally {
                fx.relay.forceBusy = false
            }

            // 3. Mac host offline -> MAC_OFFLINE
            fx.relay.disconnectHost()
            Thread.sleep(50)
            try {
                RelayHandshake.openPhoneTunnel(fx.peer.relay)
                fail("Expected MAC_OFFLINE when host disconnected")
            } catch (e: TunnelException) {
                assertEquals(TunnelError.MAC_OFFLINE, e.error)
            }
        }
    }

    @Test
    fun relayHandshake_preservesStickyBytesImmediatelyFollowingOkLine() {
        createFixture(includeLan = false, includeRelay = true).use { fx ->
            val expectedSticky = byteArrayOf(
                0x16, 0x03, 0x03, 0x00, 0x05, 0x01, 0x02, 0x03, 0x04, 0x05,
                'H'.code.toByte(), 'E'.code.toByte(), 'L'.code.toByte(), 'L'.code.toByte(), 'O'.code.toByte()
            )
            fx.relay.stickyBytesAfterOk = expectedSticky

            val opened = RelayHandshake.openPhoneTunnel(fx.peer.relay!!)
            opened.socket.use { sock ->
                sock.soTimeout = 3_000
                val got = ByteArray(expectedSticky.size)
                DataInputStream(sock.inputStream).readFully(got)
                assertArrayEquals("Sticky bytes after {\"ok\":true}\\n must not be lost", expectedSticky, got)
            }
        }
    }

    @Test
    fun appFingerprintMismatch_rejectedOnLanAndRelay() {
        createFixture(includeLan = true, includeRelay = true).use { fx ->
            val wrongAk = ProtocolCrypto.spkiFingerprintFromSpkiDer(TestCertUtil.generateEcP256KeyPair().public.encoded)

            // 1. Direct LAN probe detects wrong fingerprint
            val lanRes = LanProbe.probe(HostPort("127.0.0.1", fx.mac.appPort), wrongAk, fx.keyManagers)
            assertTrue("Expected FingerprintMismatch, got $lanRes", lanRes is LanProbeResult.FingerprintMismatch)

            // 2. Same LAN IP serving wrong Mac: with no relay -> WRONG_COMPUTER; with relay -> falls back to relay!
            val wrongLanOnlyPeer = fx.peer.copy(appFingerprint = wrongAk, relay = null)
            val selectorNoRelay = RouteSelector(peerProvider = { wrongLanOnlyPeer }, clientKeyManagersProvider = { fx.keyManagers })
            try {
                selectorNoRelay.selectRoute(forceRefresh = true)
                fail("Expected WRONG_COMPUTER")
            } catch (e: TunnelException) {
                assertEquals(TunnelError.WRONG_COMPUTER, e.error)
            } finally {
                selectorNoRelay.shutdown()
            }

            // 3. Same LAN IP is another machine (different Mac), real Mac reachable via Relay -> RouteSelector skips wrong LAN and picks Relay!
            FakeMacServer("Other-Machine-Same-LAN-IP").use { impostorMac ->
                impostorMac.start()
                val peerWithImpostorLan = fx.peer.copy(
                    lanAddresses = listOf(HostPort("127.0.0.1", impostorMac.appPort)),
                    lastGoodLan = HostPort("127.0.0.1", impostorMac.appPort)
                )
                val selector = RouteSelector(
                    peerProvider = { peerWithImpostorLan },
                    clientKeyManagersProvider = { fx.keyManagers }
                )
                try {
                    val route = selector.probeConnectionStatus(forceRefresh = true)
                    assertEquals("Must fall back to RELAY when LAN IP belongs to a different Mac", RouteKind.RELAY, route.kind)
                } finally {
                    selector.shutdown()
                }
            }

            // 4. Wrong `ak` behind Relay -> WRONG_COMPUTER
            val wrongAkRelayPeer = fx.peer.copy(lanAddresses = emptyList(), lastGoodLan = null, appFingerprint = wrongAk)
            val selectorRelay = RouteSelector(
                peerProvider = { wrongAkRelayPeer },
                clientKeyManagersProvider = { fx.keyManagers }
            )
            try {
                selectorRelay.probeConnectionStatus(forceRefresh = true)
                fail("Expected WRONG_COMPUTER behind relay")
            } catch (e: TunnelException) {
                assertEquals(TunnelError.WRONG_COMPUTER, e.error)
            } finally {
                selectorRelay.shutdown()
            }
        }
    }

    @Test
    fun noClientCertificate_andRevokedClientCertificate_rejectedByMacThroughLocalTunnel() {
        createFixture(includeLan = false, includeRelay = true).use { fx ->
            fx.mac.appStreamHandler = { ssl ->
                // Read 1 byte to ensure post-handshake TLS 1.3 client cert check completes
                ssl.inputStream.read()
                ssl.outputStream.write("OK".toByteArray())
                ssl.outputStream.flush()
            }

            val selector = RouteSelector(
                peerProvider = { fx.peer },
                clientKeyManagersProvider = { fx.keyManagers }
            )
            val tunnel = LocalTunnelServer(selector, preferredPort = 0)
            val localPort = tunnel.start()
            try {
                // 1. Connecting to local tunnel WITHOUT any client certificate MUST fail at Mac's App port
                try {
                    connectInnerMtls(localPort, fx.mac.appFingerprintAk, keyManagers = null).use { sock ->
                        sock.outputStream.write(1)
                        sock.outputStream.flush()
                        val b = sock.inputStream.read()
                        if (b != -1) fail("Expected Mac to reject client without certificate")
                    }
                } catch (_: Exception) {
                    // Expected TLS alert (certificate_required) / connection closed
                }

                // 2. Valid client certificate succeeds
                connectInnerMtls(localPort, fx.mac.appFingerprintAk, keyManagers = fx.keyManagers).use { sock ->
                    sock.outputStream.write(1)
                    sock.outputStream.flush()
                    val buf = ByteArray(2)
                    DataInputStream(sock.inputStream).readFully(buf)
                    assertEquals("OK", String(buf, StandardCharsets.US_ASCII))
                }

                // 3. Revoke client certificate on Mac -> subsequent connection MUST fail
                fx.mac.allowedClientCertHashes.remove(fx.devCertHash)
                try {
                    connectInnerMtls(localPort, fx.mac.appFingerprintAk, keyManagers = fx.keyManagers).use { sock ->
                        sock.outputStream.write(1)
                        sock.outputStream.flush()
                        val b = sock.inputStream.read()
                        if (b != -1) fail("Expected Mac to reject revoked client certificate")
                    }
                } catch (_: Exception) {
                    // Expected TLS alert / closed
                }
            } finally {
                tunnel.stop()
                selector.shutdown()
            }
        }
    }

    @Test
    fun closeWithoutLosingData_overBothLanAndRelay() {
        for (useRelay in listOf(false, true)) {
            createFixture(includeLan = !useRelay, includeRelay = useRelay).use { fx ->
                val payload = ByteArray(512 * 1024)
                Random(42L + if (useRelay) 1 else 0).nextBytes(payload)
                val expectedHash = ProtocolCrypto.sha256(payload)

                // Server sends 512KB then immediately closes socket
                fx.mac.appStreamHandler = { ssl ->
                    ssl.outputStream.write(payload)
                    ssl.outputStream.flush()
                    ssl.close()
                }

                val selector = RouteSelector(
                    peerProvider = { fx.peer },
                    clientKeyManagersProvider = { fx.keyManagers }
                )
                val tunnel = LocalTunnelServer(selector, preferredPort = 0)
                val localPort = tunnel.start()
                try {
                    connectInnerMtls(localPort, fx.mac.appFingerprintAk, fx.keyManagers).use { sock ->
                        val received = ByteArrayOutputStream(payload.size)
                        val buf = ByteArray(16 * 1024)
                        while (true) {
                            val n = sock.inputStream.read(buf)
                            if (n < 0) break
                            received.write(buf, 0, n)
                        }
                        val gotBytes = received.toByteArray()
                        assertEquals("Size mismatch (useRelay=$useRelay)", payload.size, gotBytes.size)
                        assertArrayEquals("Hash mismatch (useRelay=$useRelay)", expectedHash, ProtocolCrypto.sha256(gotBytes))
                    }
                } finally {
                    tunnel.stop()
                    selector.shutdown()
                }
            }
        }
    }

    @Test
    fun tenMegabyteBidirectionalSha256_throughLocalTunnelAndOuterTls13RelayAndInnerMtls13() {
        createFixture(includeLan = false, includeRelay = true).use { fx ->
            val totalBytes = 10 * 1024 * 1024 // 10 MiB each direction
            val clientSeed = 0x11223344L
            val serverSeed = 0x55667788L

            val expectedClientHash = deterministicStreamSha256(totalBytes, clientSeed)
            val expectedServerHash = deterministicStreamSha256(totalBytes, serverSeed)

            val serverReceivedHashRef = java.util.concurrent.atomic.AtomicReference<ByteArray?>()
            val serverErrRef = java.util.concurrent.atomic.AtomicReference<Throwable?>()

            fx.mac.appStreamHandler = { ssl ->
                val exec = Executors.newSingleThreadExecutor()
                try {
                    val readerFut = exec.submit(Callable {
                        readExactAndSha256(ssl.inputStream, totalBytes)
                    })
                    writeDeterministicStream(ssl.outputStream, totalBytes, serverSeed)
                    serverReceivedHashRef.set(readerFut.get(30, TimeUnit.SECONDS))
                } catch (t: Throwable) {
                    serverErrRef.set(t)
                } finally {
                    exec.shutdownNow()
                    try {
                        ssl.close()
                    } catch (_: Exception) {
                    }
                }
            }

            val selector = RouteSelector(
                peerProvider = { fx.peer },
                clientKeyManagersProvider = { fx.keyManagers }
            )
            val tunnel = LocalTunnelServer(selector, preferredPort = 0)
            val localPort = tunnel.start()
            val clientExec = Executors.newSingleThreadExecutor()
            try {
                connectInnerMtls(localPort, fx.mac.appFingerprintAk, fx.keyManagers).use { sock ->
                    val clientReadFut = clientExec.submit(Callable {
                        readExactAndSha256(sock.inputStream, totalBytes)
                    })
                    writeDeterministicStream(sock.outputStream, totalBytes, clientSeed)
                    val clientGotHash = clientReadFut.get(30, TimeUnit.SECONDS)
                    assertArrayEquals("Client->Mac->Client 10MB download hash mismatch", expectedServerHash, clientGotHash)
                }
                Thread.sleep(100)
                if (serverErrRef.get() != null) {
                    throw AssertionError("Server stream failed", serverErrRef.get())
                }
                assertArrayEquals("Client->Mac 10MB upload hash mismatch", expectedClientHash, serverReceivedHashRef.get())
            } finally {
                clientExec.shutdownNow()
                tunnel.stop()
                selector.shutdown()
            }
        }
    }

    @Test
    fun fiftyConcurrentConnections_doNotStallOrCorruptData() {
        createFixture(includeLan = false, includeRelay = true).use { fx ->
            fx.mac.appStreamHandler = { ssl ->
                val din = DataInputStream(ssl.inputStream)
                val dout = DataOutputStream(ssl.outputStream)
                val len = din.readInt()
                val data = ByteArray(len)
                din.readFully(data)
                val hash = ProtocolCrypto.sha256(data)
                dout.writeInt(hash.size)
                dout.write(hash)
                dout.flush()
            }

            val selector = RouteSelector(
                peerProvider = { fx.peer },
                clientKeyManagersProvider = { fx.keyManagers }
            )
            val tunnel = LocalTunnelServer(selector, preferredPort = 0)
            val localPort = tunnel.start()
            val pool = Executors.newFixedThreadPool(50)
            try {
                val tasks = (1..50).map { idx ->
                    Callable {
                        val payload = ByteArray(8 * 1024)
                        Random(idx.toLong() * 997L).nextBytes(payload)
                        val expectedHash = ProtocolCrypto.sha256(payload)
                        connectInnerMtls(localPort, fx.mac.appFingerprintAk, fx.keyManagers).use { sock ->
                            val dout = DataOutputStream(sock.outputStream)
                            val din = DataInputStream(sock.inputStream)
                            dout.writeInt(payload.size)
                            dout.write(payload)
                            dout.flush()
                            val respLen = din.readInt()
                            val respHash = ByteArray(respLen)
                            din.readFully(respHash)
                            assertArrayEquals("Hash mismatch on worker $idx", expectedHash, respHash)
                        }
                        idx
                    }
                }
                val futures = tasks.map { pool.submit(it) }
                val completed = futures.map { it.get(30, TimeUnit.SECONDS) }
                assertEquals(50, completed.size)
            } finally {
                pool.shutdownNow()
                tunnel.stop()
                selector.shutdown()
            }
        }
    }

    @Test
    fun networkChange_invalidatesCacheAndSwitchesBetweenLanAndRelay() {
        createFixture(includeLan = true, includeRelay = true).use { fx ->
            var currentPeer = fx.peer
            val selector = RouteSelector(
                peerProvider = { currentPeer },
                clientKeyManagersProvider = { fx.keyManagers },
                lanConnectTimeoutMs = 300,
                lanHandshakeTimeoutMs = 500
            )
            try {
                // Initially on Wi-Fi -> selects LAN
                val r1 = selector.selectRoute(forceRefresh = true)
                assertEquals(RouteKind.LAN, r1.kind)

                // Simulate leaving Wi-Fi (LAN unreachable -> unreachable port)
                currentPeer = fx.peer.copy(
                    lanAddresses = listOf(HostPort("127.0.0.1", 1)),
                    lastGoodLan = HostPort("127.0.0.1", 1)
                )
                // Before network change, cache still returns LAN
                assertEquals(RouteKind.LAN, selector.selectRoute(forceRefresh = false).kind)

                // Network changes -> cache invalidated -> switches to RELAY
                selector.onNetworkChanged()
                val r2 = selector.selectRoute(forceRefresh = false)
                assertEquals(RouteKind.RELAY, r2.kind)

                // Back home on Wi-Fi -> network changes -> switches back to LAN
                currentPeer = fx.peer
                selector.onNetworkChanged()
                val r3 = selector.selectRoute(forceRefresh = false)
                assertEquals(RouteKind.LAN, r3.kind)
            } finally {
                selector.shutdown()
            }
        }
    }

    private fun writeDeterministicStream(out: java.io.OutputStream, totalBytes: Int, seed: Long) {
        val rng = Random(seed)
        val buf = ByteArray(32 * 1024)
        var remaining = totalBytes
        while (remaining > 0) {
            val chunk = minOf(buf.size, remaining)
            rng.nextBytes(buf)
            out.write(buf, 0, chunk)
            remaining -= chunk
        }
        out.flush()
    }

    private fun deterministicStreamSha256(totalBytes: Int, seed: Long): ByteArray {
        val md = MessageDigest.getInstance("SHA-256")
        val rng = Random(seed)
        val buf = ByteArray(32 * 1024)
        var remaining = totalBytes
        while (remaining > 0) {
            val chunk = minOf(buf.size, remaining)
            rng.nextBytes(buf)
            md.update(buf, 0, chunk)
            remaining -= chunk
        }
        return md.digest()
    }

    private fun readExactAndSha256(input: java.io.InputStream, totalBytes: Int): ByteArray {
        val md = MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(32 * 1024)
        var remaining = totalBytes
        while (remaining > 0) {
            val n = input.read(buf, 0, minOf(buf.size, remaining))
            if (n < 0) throw AssertionError("Unexpected EOF with $remaining bytes remaining")
            md.update(buf, 0, n)
            remaining -= n
        }
        return md.digest()
    }
}
