package com.ccdesk.app.tunnel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.DataInputStream
import java.io.DataOutputStream
import java.util.PriorityQueue
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.KeyManager
import javax.net.ssl.SSLSocket

/**
 * Unit and integration tests for background LAN upgrade monitoring:
 * - Idle relay connection switches to LAN and closes old relay socket
 * - Active transfer is never interrupted; closes only after >= 1.5s idle
 * - Cellular network never probes; Wi-Fi / Ethernet / VPN probe normally
 * - Fingerprint mismatch does not switch, does not clear relay cache, does not report errors
 * - Wi-Fi switch probes immediately, then retries at 2s, 5s, and every 15s
 * - Background pauses probing; stop() cancels timers and prevents any further probes
 * - Single-flight: at most one probe runs concurrently
 */
class LanUpgradeMonitorTest {

    private class FakeClock(var nowMs: Long = 10_000L) {
        fun now(): Long = nowMs
        fun advance(ms: Long) {
            require(ms >= 0L)
            nowMs += ms
        }
    }

    private class FakeScheduler(private val clock: FakeClock) : MonitorScheduler {
        private class Entry(
            val dueAtMs: Long,
            val seq: Long,
            val task: Runnable
        ) : Comparable<Entry> {
            @Volatile
            var cancelled = false
            override fun compareTo(other: Entry): Int {
                val cmp = dueAtMs.compareTo(other.dueAtMs)
                return if (cmp != 0) cmp else seq.compareTo(other.seq)
            }
        }

        private val queue = PriorityQueue<Entry>()
        private var seqGen = 0L
        var isShutdown = false
            private set

        @Synchronized
        override fun schedule(delayMs: Long, task: Runnable): TaskHandle {
            if (isShutdown) return TaskHandle {}
            val entry = Entry(clock.nowMs + delayMs.coerceAtLeast(0L), ++seqGen, task)
            queue.add(entry)
            return TaskHandle {
                synchronized(this@FakeScheduler) {
                    entry.cancelled = true
                }
            }
        }

        @Synchronized
        override fun shutdown() {
            isShutdown = true
            for (e in queue) e.cancelled = true
            queue.clear()
        }

        @Synchronized
        fun pendingCount(): Int = queue.count { !it.cancelled }

        fun runDue() = advanceBy(0L)

        fun advanceBy(ms: Long) {
            val target = clock.nowMs + ms
            while (true) {
                val next = synchronized(this) {
                    while (queue.isNotEmpty() && queue.peek()!!.cancelled) {
                        queue.poll()
                    }
                    val head = queue.peek()
                    if (head != null && head.dueAtMs <= target) {
                        queue.poll()
                    } else {
                        null
                    }
                } ?: break
                if (next.dueAtMs > clock.nowMs) {
                    clock.nowMs = next.dueAtMs
                }
                if (!next.cancelled) {
                    next.task.run()
                }
            }
            if (target > clock.nowMs) {
                clock.nowMs = target
            }
        }
    }

    private data class LiveFixture(
        val mac: FakeMacServer,
        val relay: FakeRelayServer,
        val peer: PeerProfile,
        val keyManagers: Array<KeyManager>
    ) : AutoCloseable {
        override fun close() {
            mac.close()
            relay.close()
        }
    }

    private fun createLiveFixture(): LiveFixture {
        val room = TestCertUtil.randomRoom16()
        val hostTok = TestCertUtil.randomToken32()
        val devTok = TestCertUtil.randomToken32()

        val relay = FakeRelayServer(room = room, hostToken = hostTok)
        relay.start()

        val mac = FakeMacServer("Home-Mac")
        mac.start()

        val devKp = TestCertUtil.generateEcP256KeyPair()
        val (certPem, _, _) = mac.provisionDevice(devKp.public)
        val chain = ProtocolCrypto.parseCertChainPem(certPem)
        val kms = arrayOf<KeyManager>(ProtocolCrypto.createSingleIdentityKeyManager(devKp.private, chain))

        mac.connectToRelay(relay, listOf(devTok))
        Thread.sleep(60)

        val relayCfg = RelayConfig(HostPort("127.0.0.1", relay.port), relay.certSha256, room, devTok)
        val lanAddr = HostPort("127.0.0.1", mac.appPort)
        val peer = PeerProfile(
            id = "peer-home",
            name = mac.computerName,
            keyAlias = "alias-home",
            clientCertPem = certPem,
            appPort = mac.appPort,
            appFingerprint = mac.appFingerprintAk,
            lanAddresses = listOf(lanAddr),
            lastGoodLan = lanAddr,
            relay = relayCfg,
            addedAt = System.currentTimeMillis()
        )
        return LiveFixture(mac, relay, peer, kms)
    }

    private fun connectInnerMtls(port: Int, expectedAk: String, kms: Array<KeyManager>): SSLSocket {
        val ctx = ProtocolCrypto.createSpkiPinningSslContext(expectedAk, kms)
        val sock = ctx.socketFactory.createSocket("127.0.0.1", port) as SSLSocket
        ProtocolCrypto.configureTls13Only(sock)
        sock.soTimeout = 5_000
        sock.startHandshake()
        return sock
    }

    private fun installEchoHandler(mac: FakeMacServer) {
        mac.appStreamHandler = { ssl ->
            val din = DataInputStream(ssl.inputStream)
            val dout = DataOutputStream(ssl.outputStream)
            try {
                while (true) {
                    val v = din.readInt()
                    dout.writeInt(v + 1)
                    dout.flush()
                }
            } catch (_: Exception) {
            }
        }
    }

    private fun awaitCondition(timeoutMs: Long = 3_000L, predicate: () -> Boolean) {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < deadline) {
            if (predicate()) return
            Thread.sleep(10)
        }
        assertTrue("Condition not met within ${timeoutMs}ms", predicate())
    }

    @Test
    fun idleRelayConnection_switchesToLanAndClosesOldRelaySocket() {
        createLiveFixture().use { fx ->
            installEchoHandler(fx.mac)
            val clock = FakeClock(10_000L)
            val scheduler = FakeScheduler(clock)
            var netType = NetworkType.WIFI
            val lanReachable = AtomicBoolean(false)
            val tunnelErrors = mutableListOf<TunnelException>()

            val selector = RouteSelector(
                peerProvider = { fx.peer },
                clientKeyManagersProvider = { fx.keyManagers },
                clockMs = clock::now,
                lanProber = { addr, ak, kms, ct, ht ->
                    if (lanReachable.get()) {
                        LanProbe.probe(addr, ak, kms, ct, ht)
                    } else {
                        LanProbeResult.Unreachable(addr, null)
                    }
                }
            )
            lateinit var monitor: LanUpgradeMonitor
            val tunnel = LocalTunnelServer(
                routeSelector = selector,
                preferredPort = 0,
                onTunnelError = { tunnelErrors.add(it) },
                clockMs = clock::now,
                onRelayConnectionsChanged = { monitor.onRelayConnectionsChanged() },
                onStopped = { monitor.stop() }
            )
            monitor = LanUpgradeMonitor(
                routeSelector = selector,
                tunnelServer = tunnel,
                networkTypeProvider = { netType },
                clockMs = clock::now,
                scheduler = scheduler,
                initialForeground = true
            )
            val localPort = tunnel.start()
            try {
                // First connection fails LAN probe -> caches RELAY (120s) and opens a relay socket
                connectInnerMtls(localPort, fx.mac.appFingerprintAk, fx.keyManagers).use { sock ->
                    val dout = DataOutputStream(sock.outputStream)
                    val din = DataInputStream(sock.inputStream)
                    dout.writeInt(41)
                    dout.flush()
                    assertEquals(42, din.readInt())

                    assertEquals(RouteKind.RELAY, selector.currentCachedRoute()?.kind)
                    assertTrue(tunnel.hasActiveRelayConnections())

                    // Now LAN becomes reachable; advance 15s (so connection is idle >= 1.5s)
                    lanReachable.set(true)
                    scheduler.advanceBy(15_000L)

                    assertEquals(RouteKind.LAN, selector.currentCachedRoute()?.kind)
                    // Idle relay connection must have been closed
                    val eofOrError = try {
                        sock.soTimeout = 1_500
                        sock.inputStream.read() == -1
                    } catch (_: Exception) {
                        true
                    }
                    assertTrue("Idle relay socket should be closed after LAN switch", eofOrError)
                }

                awaitCondition { !tunnel.hasActiveRelayConnections() }

                // Subsequent reconnect automatically uses LAN
                connectInnerMtls(localPort, fx.mac.appFingerprintAk, fx.keyManagers).use { sock2 ->
                    val dout = DataOutputStream(sock2.outputStream)
                    val din = DataInputStream(sock2.inputStream)
                    dout.writeInt(99)
                    dout.flush()
                    assertEquals(100, din.readInt())
                    assertFalse("New connection must use LAN, not RELAY", tunnel.hasActiveRelayConnections())
                }
                assertTrue("Background switch must not emit tunnel errors", tunnelErrors.isEmpty())
            } finally {
                tunnel.stop()
                selector.shutdown()
            }
        }
    }

    @Test
    fun activeTransfer_isNotInterrupted_andClosesOnceIdleFor1500ms() {
        createLiveFixture().use { fx ->
            installEchoHandler(fx.mac)
            val clock = FakeClock(10_000L)
            val scheduler = FakeScheduler(clock)
            val lanReachable = AtomicBoolean(false)

            val selector = RouteSelector(
                peerProvider = { fx.peer },
                clientKeyManagersProvider = { fx.keyManagers },
                clockMs = clock::now,
                lanProber = { addr, ak, kms, ct, ht ->
                    if (lanReachable.get()) {
                        LanProbe.probe(addr, ak, kms, ct, ht)
                    } else {
                        LanProbeResult.Unreachable(addr, null)
                    }
                }
            )
            lateinit var monitor: LanUpgradeMonitor
            val tunnel = LocalTunnelServer(
                routeSelector = selector,
                preferredPort = 0,
                clockMs = clock::now,
                onRelayConnectionsChanged = { monitor.onRelayConnectionsChanged() },
                onStopped = { monitor.stop() }
            )
            monitor = LanUpgradeMonitor(
                routeSelector = selector,
                tunnelServer = tunnel,
                networkTypeProvider = { NetworkType.WIFI },
                clockMs = clock::now,
                scheduler = scheduler,
                initialForeground = true
            )
            val localPort = tunnel.start()
            try {
                connectInnerMtls(localPort, fx.mac.appFingerprintAk, fx.keyManagers).use { sock ->
                    val dout = DataOutputStream(sock.outputStream)
                    val din = DataInputStream(sock.inputStream)
                    dout.writeInt(1)
                    dout.flush()
                    assertEquals(2, din.readInt())
                    assertTrue(tunnel.hasActiveRelayConnections())

                    // Advance to 14.5s and actively send/receive data (lastActivityMs = 24_500)
                    scheduler.advanceBy(14_500L)
                    dout.writeInt(10)
                    dout.flush()
                    assertEquals(11, din.readInt())

                    // LAN becomes reachable and 15s probe runs at 25_000 (only 500ms idle < 1500ms)
                    lanReachable.set(true)
                    scheduler.advanceBy(500L)

                    assertEquals(RouteKind.LAN, selector.currentCachedRoute()?.kind)
                    assertTrue("Busy relay connection must stay open", tunnel.hasActiveRelayConnections())
                    assertTrue("Busy relay connection must be marked retiring", tunnel.hasRetiringRelayConnections())

                    // Transfer continues cleanly at +400ms (25_400) -> updates lastActivityMs to 25_400
                    scheduler.advanceBy(400L)
                    dout.writeInt(20)
                    dout.flush()
                    assertEquals(21, din.readInt())

                    // Advance 1_400ms (26_800, still < 1_500ms idle) -> MUST still be open and usable
                    scheduler.advanceBy(1_400L)
                    assertTrue("Connection idle for 1400ms must not be closed yet", tunnel.hasActiveRelayConnections())
                    dout.writeInt(30)
                    dout.flush()
                    assertEquals(31, din.readInt())

                    // Now stop transmitting and advance 1_500ms -> idle threshold reached -> closed!
                    scheduler.advanceBy(1_500L)
                    val closed = try {
                        sock.soTimeout = 1_500
                        sock.inputStream.read() == -1
                    } catch (_: Exception) {
                        true
                    }
                    assertTrue("Retiring relay connection must close after 1.5s idle", closed)
                }
                awaitCondition { !tunnel.hasActiveRelayConnections() }
            } finally {
                tunnel.stop()
                selector.shutdown()
            }
        }
    }

    @Test
    fun pendingReply_isNotCutOff_evenWhenTheComputerTakesTenSeconds() {
        createLiveFixture().use { fx ->
            val answer = CountDownLatch(1)
            fx.mac.appStreamHandler = { ssl ->
                val input = DataInputStream(ssl.inputStream)
                val output = DataOutputStream(ssl.outputStream)
                try {
                    while (true) {
                        val v = input.readInt()
                        if (v == 99) answer.await(5, TimeUnit.SECONDS)
                        output.writeInt(v + 1)
                        output.flush()
                    }
                } catch (_: Exception) {
                }
            }
            val clock = FakeClock(10_000L)
            val scheduler = FakeScheduler(clock)
            val lanReachable = AtomicBoolean(false)

            val selector = RouteSelector(
                peerProvider = { fx.peer },
                clientKeyManagersProvider = { fx.keyManagers },
                clockMs = clock::now,
                lanProber = { addr, ak, kms, ct, ht ->
                    if (lanReachable.get()) {
                        LanProbe.probe(addr, ak, kms, ct, ht)
                    } else {
                        LanProbeResult.Unreachable(addr, null)
                    }
                }
            )
            lateinit var monitor: LanUpgradeMonitor
            val tunnel = LocalTunnelServer(
                routeSelector = selector,
                preferredPort = 0,
                clockMs = clock::now,
                onRelayConnectionsChanged = { monitor.onRelayConnectionsChanged() },
                onStopped = { monitor.stop() }
            )
            monitor = LanUpgradeMonitor(
                routeSelector = selector,
                tunnelServer = tunnel,
                networkTypeProvider = { NetworkType.WIFI },
                clockMs = clock::now,
                scheduler = scheduler,
                initialForeground = true
            )
            val localPort = tunnel.start()
            try {
                connectInnerMtls(localPort, fx.mac.appFingerprintAk, fx.keyManagers).use { sock ->
                    val dout = DataOutputStream(sock.outputStream)
                    val din = DataInputStream(sock.inputStream)
                    dout.writeInt(1)
                    dout.flush()
                    assertEquals(2, din.readInt())
                    assertTrue(tunnel.hasActiveRelayConnections())

                    scheduler.advanceBy(14_500L)
                    dout.writeInt(99)
                    dout.flush()
                    Thread.sleep(200)
                    lanReachable.set(true)
                    scheduler.advanceBy(10_500L)
                    assertEquals(RouteKind.LAN, selector.currentCachedRoute()?.kind)
                    assertTrue("Request without a reply must stay open", tunnel.hasRetiringRelayConnections())
                    answer.countDown()
                    assertEquals(100, din.readInt())

                    // Now stop transmitting and advance 1_500ms -> idle threshold reached -> closed!
                    scheduler.advanceBy(3_000L)
                    val closed = try {
                        sock.soTimeout = 1_500
                        sock.inputStream.read() == -1
                    } catch (_: Exception) {
                        true
                    }
                    assertTrue("Retiring relay connection must close after the reply", closed)
                }
                awaitCondition { !tunnel.hasActiveRelayConnections() }
            } finally {
                tunnel.stop()
                selector.shutdown()
            }
        }
    }

    @Test
    fun networkChange_closesOldConnections_evenWhileWaitingForAReply() {
        createLiveFixture().use { fx ->
            val answer = CountDownLatch(1)
            fx.mac.appStreamHandler = { ssl ->
                val input = DataInputStream(ssl.inputStream)
                val output = DataOutputStream(ssl.outputStream)
                try {
                    while (true) {
                        val v = input.readInt()
                        if (v == 99) answer.await(5, TimeUnit.SECONDS)
                        output.writeInt(v + 1)
                        output.flush()
                    }
                } catch (_: Exception) {
                }
            }
            val clock = FakeClock(10_000L)
            val scheduler = FakeScheduler(clock)
            val lanReachable = AtomicBoolean(false)

            val selector = RouteSelector(
                peerProvider = { fx.peer },
                clientKeyManagersProvider = { fx.keyManagers },
                clockMs = clock::now,
                lanProber = { addr, ak, kms, ct, ht ->
                    if (lanReachable.get()) {
                        LanProbe.probe(addr, ak, kms, ct, ht)
                    } else {
                        LanProbeResult.Unreachable(addr, null)
                    }
                }
            )
            lateinit var monitor: LanUpgradeMonitor
            val tunnel = LocalTunnelServer(
                routeSelector = selector,
                preferredPort = 0,
                clockMs = clock::now,
                onRelayConnectionsChanged = { monitor.onRelayConnectionsChanged() },
                onStopped = { monitor.stop() }
            )
            monitor = LanUpgradeMonitor(
                routeSelector = selector,
                tunnelServer = tunnel,
                networkTypeProvider = { NetworkType.WIFI },
                clockMs = clock::now,
                scheduler = scheduler,
                initialForeground = true
            )
            val localPort = tunnel.start()
            try {
                connectInnerMtls(localPort, fx.mac.appFingerprintAk, fx.keyManagers).use { sock ->
                    val dout = DataOutputStream(sock.outputStream)
                    val din = DataInputStream(sock.inputStream)
                    dout.writeInt(1)
                    dout.flush()
                    assertEquals(2, din.readInt())
                    assertTrue(tunnel.hasActiveRelayConnections())

                    dout.writeInt(99)
                    dout.flush()
                    Thread.sleep(200)
                    tunnel.onNetworkChanged()
                    clock.advance(LocalTunnelServer.STALE_REPLY_WAIT_MS - 1)
                    Thread.sleep(700)
                    assertTrue("The reply may still come over the old network", tunnel.hasActiveRelayConnections())
                    clock.advance(1)
                    val closed = try {
                        sock.soTimeout = 1_500
                        sock.inputStream.read() == -1
                    } catch (_: Exception) {
                        true
                    }
                    assertTrue("Retiring relay connection must close once the old network is given up", closed)
                }
                answer.countDown()
                awaitCondition { !tunnel.hasActiveRelayConnections() }
            } finally {
                tunnel.stop()
                selector.shutdown()
            }
        }
    }

    @Test
    fun cellularNetwork_neverProbes_whileEthernetAndVpnProbe() {
        val clock = FakeClock(1_000L)
        val scheduler = FakeScheduler(clock)
        var netType = NetworkType.CELLULAR
        val probeCount = AtomicInteger(0)

        val monitor = LanUpgradeMonitor(
            probeLan = {
                probeCount.incrementAndGet()
                false
            },
            hasActiveRelay = { true },
            hasUnretiredRelay = { true },
            hasRetiringRelay = { false },
            retireRelayConnections = { null },
            closeIdleRetiringRelay = { null },
            cancelRelayRetirement = {},
            networkTypeProvider = { netType },
            clockMs = clock::now,
            scheduler = scheduler,
            initialForeground = true
        )

        monitor.onRelayConnectionsChanged()
        scheduler.advanceBy(120_000L)
        assertEquals("Cellular must never probe LAN", 0, probeCount.get())

        // Switch to Ethernet -> probes every 15s
        netType = NetworkType.ETHERNET
        monitor.onNetworkChanged(NetworkType.ETHERNET)
        scheduler.advanceBy(15_000L)
        assertEquals("Ethernet should probe after 15s", 1, probeCount.get())

        // Switch to VPN -> probes every 15s
        netType = NetworkType.VPN
        monitor.onNetworkChanged(NetworkType.VPN)
        scheduler.advanceBy(15_000L)
        assertEquals("VPN should probe after 15s", 2, probeCount.get())

        // Switch back to Cellular -> stops probing
        netType = NetworkType.CELLULAR
        monitor.onNetworkChanged(NetworkType.CELLULAR)
        scheduler.advanceBy(60_000L)
        assertEquals("Cellular must stop probing", 2, probeCount.get())
    }

    @Test
    fun fingerprintMismatch_doesNotSwitch_preservesRelayCacheAndConnection() {
        createLiveFixture().use { fx ->
            installEchoHandler(fx.mac)
            FakeMacServer("Impostor-Mac-On-Lan").use { impostor ->
                impostor.start()

                val clock = FakeClock(10_000L)
                val scheduler = FakeScheduler(clock)
                val probeCount = AtomicInteger(0)
                val tunnelErrors = mutableListOf<TunnelException>()

                // LAN address points to a different Mac with a different SPKI fingerprint (`ak`)
                val impostorLan = HostPort("127.0.0.1", impostor.appPort)
                val peerWithImpostor = fx.peer.copy(
                    lanAddresses = listOf(impostorLan),
                    lastGoodLan = impostorLan
                )

                val selector = RouteSelector(
                    peerProvider = { peerWithImpostor },
                    clientKeyManagersProvider = { fx.keyManagers },
                    clockMs = clock::now,
                    lanProber = { addr, ak, kms, ct, ht ->
                        probeCount.incrementAndGet()
                        LanProbe.probe(addr, ak, kms, ct, ht)
                    }
                )
                lateinit var monitor: LanUpgradeMonitor
                val tunnel = LocalTunnelServer(
                    routeSelector = selector,
                    preferredPort = 0,
                    onTunnelError = { tunnelErrors.add(it) },
                    clockMs = clock::now,
                    onRelayConnectionsChanged = { monitor.onRelayConnectionsChanged() },
                    onStopped = { monitor.stop() }
                )
                monitor = LanUpgradeMonitor(
                    routeSelector = selector,
                    tunnelServer = tunnel,
                    networkTypeProvider = { NetworkType.WIFI },
                    clockMs = clock::now,
                    scheduler = scheduler,
                    initialForeground = true
                )
                val localPort = tunnel.start()
                try {
                    connectInnerMtls(localPort, fx.mac.appFingerprintAk, fx.keyManagers).use { sock ->
                        val dout = DataOutputStream(sock.outputStream)
                        val din = DataInputStream(sock.inputStream)
                        dout.writeInt(7)
                        dout.flush()
                        assertEquals(8, din.readInt())

                        val initialRoute = selector.currentCachedRoute()
                        assertNotNull(initialRoute)
                        assertEquals(RouteKind.RELAY, initialRoute!!.kind)

                        val probesBefore = probeCount.get()
                        // Advance 15s -> background probe runs real LanProbe against impostor Mac -> FingerprintMismatch
                        scheduler.advanceBy(15_000L)
                        assertTrue("Expected background LAN probe to execute", probeCount.get() > probesBefore)

                        // Cache must still be the exact same RELAY route; connection stays alive; no UI error
                        assertEquals(initialRoute, selector.currentCachedRoute())
                        assertTrue(tunnel.hasActiveRelayConnections())
                        assertTrue(tunnelErrors.isEmpty())

                        dout.writeInt(55)
                        dout.flush()
                        assertEquals(56, din.readInt())
                    }
                } finally {
                    tunnel.stop()
                    selector.shutdown()
                }
            }
        }
    }

    @Test
    fun stop_cancelsTimersAndPreventsFutureProbes() {
        val clock = FakeClock(1_000L)
        val scheduler = FakeScheduler(clock)
        val probeCount = AtomicInteger(0)

        val monitor = LanUpgradeMonitor(
            probeLan = {
                probeCount.incrementAndGet()
                false
            },
            hasActiveRelay = { true },
            hasUnretiredRelay = { true },
            hasRetiringRelay = { false },
            retireRelayConnections = { null },
            closeIdleRetiringRelay = { null },
            cancelRelayRetirement = {},
            networkTypeProvider = { NetworkType.WIFI },
            clockMs = clock::now,
            scheduler = scheduler,
            initialForeground = true
        )

        monitor.onRelayConnectionsChanged()
        assertEquals(1, scheduler.pendingCount())

        monitor.stop()
        assertTrue(monitor.isStopped())
        assertTrue(scheduler.isShutdown)
        assertEquals(0, scheduler.pendingCount())

        // Subsequent events and time progression must never trigger any probe
        monitor.onNetworkChanged(NetworkType.WIFI)
        monitor.onForegroundChanged(false)
        monitor.onForegroundChanged(true)
        monitor.onRelayConnectionsChanged()
        scheduler.advanceBy(60_000L)
        assertEquals(0, probeCount.get())
    }

    @Test
    fun wifiSwitch_probesImmediately_thenRetriesAt2s_5s_andEvery15s() {
        val clock = FakeClock(1_000L)
        val scheduler = FakeScheduler(clock)
        var netType = NetworkType.CELLULAR
        val probeTimes = mutableListOf<Long>()

        val monitor = LanUpgradeMonitor(
            probeLan = {
                probeTimes.add(clock.nowMs)
                false
            },
            hasActiveRelay = { true },
            hasUnretiredRelay = { true },
            hasRetiringRelay = { false },
            retireRelayConnections = { null },
            closeIdleRetiringRelay = { null },
            cancelRelayRetirement = {},
            networkTypeProvider = { netType },
            clockMs = clock::now,
            scheduler = scheduler,
            initialForeground = true
        )

        monitor.onRelayConnectionsChanged()
        scheduler.advanceBy(30_000L)
        assertTrue(probeTimes.isEmpty())

        // Switch to Wi-Fi at t = 31_000 -> immediate (0s), +2s (33_000), +5s (38_000), +15s (53_000), +15s (68_000)
        netType = NetworkType.WIFI
        monitor.onNetworkChanged(NetworkType.WIFI)
        scheduler.advanceBy(37_000L)

        assertEquals(
            listOf(31_000L, 33_000L, 38_000L, 53_000L, 68_000L),
            probeTimes
        )
    }

    @Test
    fun background_pausesProbing_andForegroundResumes() {
        val clock = FakeClock(1_000L)
        val scheduler = FakeScheduler(clock)
        val probeCount = AtomicInteger(0)

        val monitor = LanUpgradeMonitor(
            probeLan = {
                probeCount.incrementAndGet()
                false
            },
            hasActiveRelay = { true },
            hasUnretiredRelay = { true },
            hasRetiringRelay = { false },
            retireRelayConnections = { null },
            closeIdleRetiringRelay = { null },
            cancelRelayRetirement = {},
            networkTypeProvider = { NetworkType.WIFI },
            clockMs = clock::now,
            scheduler = scheduler,
            initialForeground = true
        )

        monitor.onRelayConnectionsChanged()
        monitor.onForegroundChanged(false)
        assertEquals(0, scheduler.pendingCount())
        scheduler.advanceBy(60_000L)
        assertEquals("Must not probe in background", 0, probeCount.get())

        monitor.onForegroundChanged(true)
        scheduler.advanceBy(15_000L)
        assertEquals("Must resume probing in foreground", 1, probeCount.get())
    }

    @Test
    fun singleFlight_allowsAtMostOneProbeAtATime() {
        val clock = FakeClock(1_000L)
        val firstProbeEntered = CountDownLatch(1)
        val releaseFirstProbe = CountDownLatch(1)
        val secondProbeDone = CountDownLatch(1)
        val runningProbes = AtomicInteger(0)
        val maxConcurrent = AtomicInteger(0)
        val totalProbes = AtomicInteger(0)

        val pool = Executors.newCachedThreadPool()
        val concurrentScheduler = object : MonitorScheduler {
            override fun schedule(delayMs: Long, task: Runnable): TaskHandle {
                val fut = pool.submit(task)
                return TaskHandle { fut.cancel(false) }
            }

            override fun shutdown() {
                pool.shutdownNow()
            }
        }

        val monitor = LanUpgradeMonitor(
            probeLan = {
                val cur = runningProbes.incrementAndGet()
                maxConcurrent.accumulateAndGet(cur, ::maxOf)
                val n = totalProbes.incrementAndGet()
                try {
                    if (n == 1) {
                        firstProbeEntered.countDown()
                        releaseFirstProbe.await(5, TimeUnit.SECONDS)
                        false
                    } else {
                        secondProbeDone.countDown()
                        true
                    }
                } finally {
                    runningProbes.decrementAndGet()
                }
            },
            hasActiveRelay = { true },
            hasUnretiredRelay = { true },
            hasRetiringRelay = { false },
            retireRelayConnections = { null },
            closeIdleRetiringRelay = { null },
            cancelRelayRetirement = {},
            networkTypeProvider = { NetworkType.WIFI },
            clockMs = clock::now,
            scheduler = concurrentScheduler,
            initialForeground = true
        )

        try {
            monitor.onNetworkChanged(NetworkType.WIFI)
            assertTrue(firstProbeEntered.await(3, TimeUnit.SECONDS))

            // Fire multiple triggers while first probe is still running
            monitor.onNetworkChanged(NetworkType.WIFI)
            monitor.onRelayConnectionsChanged()
            monitor.onNetworkChanged(NetworkType.WIFI)

            assertEquals("Only one probe may run at once", 1, runningProbes.get())
            assertEquals(1, totalProbes.get())

            releaseFirstProbe.countDown()
            assertTrue(secondProbeDone.await(3, TimeUnit.SECONDS))
            assertEquals("Max concurrent probes must never exceed 1", 1, maxConcurrent.get())
        } finally {
            monitor.stop()
        }
    }

    @Test
    fun wifiSwitchBeforeRelayOpens_retriesAt2s_5s_andEvery15s() {
        val clock = FakeClock(1_000L)
        val scheduler = FakeScheduler(clock)
        var hasRelay = false
        val probeTimes = mutableListOf<Long>()

        val monitor = LanUpgradeMonitor(
            probeLan = {
                probeTimes.add(clock.nowMs)
                false
            },
            hasActiveRelay = { hasRelay },
            hasUnretiredRelay = { hasRelay },
            hasRetiringRelay = { false },
            retireRelayConnections = { null },
            closeIdleRetiringRelay = { null },
            cancelRelayRetirement = {},
            networkTypeProvider = { NetworkType.WIFI },
            clockMs = clock::now,
            scheduler = scheduler,
            initialForeground = true
        )

        // Wi-Fi connects before any relay socket is open (no immediate probe without active relay)
        monitor.onNetworkChanged(NetworkType.WIFI)
        scheduler.advanceBy(500L)
        assertTrue(probeTimes.isEmpty())

        // First RouteSelector LAN probe failed -> relay connection opens at t = 1_500
        hasRelay = true
        monitor.onRelayConnectionsChanged()
        scheduler.advanceBy(22_000L)

        // Retries at +2s (3_500), +5s (8_500), +15s (23_500)
        assertEquals(listOf(3_500L, 8_500L, 23_500L), probeTimes)
    }
}
