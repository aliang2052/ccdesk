package com.ccdesk.app.tunnel

import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.Callable
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.KeyManager

fun interface NetworkChecker {
    fun isNetworkAvailable(): Boolean
}

/**
 * Selects between verified LAN direct connection (Mac App port, verifying `ak`) and Relay tunnel
 * (outer TLS 1.3 pinned to `rk`), caching the decision for a short TTL and re-evaluating
 * automatically when the network changes.
 *
 * Security invariant: `openUpstream()` returns a raw transport socket carrying ZERO client TLS
 * identity; inner mTLS 1.3 is always performed end-to-end by WebView / TunnelDownloader.
 */
class RouteSelector(
    private val peerProvider: () -> PeerProfile?,
    private val clientKeyManagersProvider: (PeerProfile) -> Array<KeyManager>? = { null },
    private val onLastGoodLanUpdated: (HostPort) -> Unit = {},
    private val networkChecker: NetworkChecker = NetworkChecker { true },
    private val lanConnectTimeoutMs: Int = LanProbe.DEFAULT_CONNECT_TIMEOUT_MS,
    private val lanHandshakeTimeoutMs: Int = LanProbe.DEFAULT_HANDSHAKE_TIMEOUT_MS,
    private val relayConnectTimeoutMs: Int = RelayHandshake.DEFAULT_CONNECT_TIMEOUT_MS,
    private val relayTlsHandshakeTimeoutMs: Int = RelayHandshake.DEFAULT_TLS_HANDSHAKE_TIMEOUT_MS,
    private val relayWaitTimeoutMs: Int = RelayHandshake.DEFAULT_RELAY_WAIT_TIMEOUT_MS,
    private val cacheTtlMs: Long = 30_000L,
    // Away from home every LAN probe has to time out first, so remember "use the relay" longer.
    private val relayCacheTtlMs: Long = 120_000L,
    private val clockMs: () -> Long = { System.currentTimeMillis() },
    private val lanProber: (HostPort, String, Array<KeyManager>?, Int, Int) -> LanProbeResult =
        { addr, ak, kms, ct, ht -> LanProbe.probe(addr, ak, kms, ct, ht) }
) {
    private val lock = Any()
    private val resolveLock = Any()
    private var cachedRoute: RouteInfo? = null
    private var cachedGen: Int = -1
    private val networkGen = AtomicInteger(0)

    private val probePool: ExecutorService = Executors.newCachedThreadPool { r ->
        Thread(r, "ccdesk-probe").apply { isDaemon = true }
    }

    private fun ttl(r: RouteInfo) = if (r.kind == RouteKind.RELAY) relayCacheTtlMs else cacheTtlMs

    fun onNetworkChanged() {
        networkGen.incrementAndGet()
        synchronized(lock) {
            cachedRoute = null
            cachedGen = -1
        }
    }

    fun invalidateCache() {
        synchronized(lock) {
            cachedRoute = null
            cachedGen = -1
        }
    }

    fun currentCachedRoute(): RouteInfo? {
        val now = clockMs()
        val gen = networkGen.get()
        synchronized(lock) {
            val r = cachedRoute ?: return null
            if (cachedGen == gen && now - r.resolvedAtMs < ttl(r)) {
                return r
            }
            return null
        }
    }

    /**
     * Resolves the best route (verifying LAN candidates via TLS 1.3 SPKI == `ak`),
     * falling back to Relay configuration when LAN fails or points to a different device.
     */
    @Throws(TunnelException::class)
    fun selectRoute(forceRefresh: Boolean = false): RouteInfo {
        if (!networkChecker.isNetworkAvailable()) {
            throw TunnelException(TunnelError.NO_NETWORK, "手机当前没有网络连接")
        }

        val peer = peerProvider()
            ?: throw TunnelException(TunnelError.PAIRING_REVOKED, "尚未配对电脑")

        val gen = networkGen.get()
        if (forceRefresh) return resolveRoute(peer, gen, allowDowngrade = true)
        currentCachedRoute()?.let { return it }
        // A page opens several connections at once; let the first one probe for all of them.
        synchronized(resolveLock) {
            return currentCachedRoute() ?: resolveRoute(peer, gen, allowDowngrade = false)
        }
    }

    /**
     * Background LAN probe used to upgrade active relay connections back to LAN.
     * Reuses [lanProber] (default [LanProbe.probe] with SPKI fingerprint pinning).
     * Never throws, never clears an existing relay cache on failure.
     */
    fun probeLanForUpgrade(): RouteInfo? {
        if (!networkChecker.isNetworkAvailable()) return null
        val peer = peerProvider() ?: return null
        val candidates = buildLanCandidates(peer)
        if (candidates.isEmpty()) return null

        val gen = networkGen.get()
        val kms = safeKeyManagers(peer)
        val results = probeLanCandidates(candidates, peer.appFingerprint, kms)
        for (res in results) {
            if (res is LanProbeResult.Matched) {
                val info = RouteInfo(RouteKind.LAN, res.address, res.latencyMs, clockMs())
                if (storeCache(info, gen, allowDowngrade = true)) {
                    if (peer.lastGoodLan != res.address) {
                        onLastGoodLanUpdated(res.address)
                    }
                    return info
                }
                return null
            }
        }
        return null
    }

    private fun resolveRoute(peer: PeerProfile, gen: Int, allowDowngrade: Boolean): RouteInfo {

        val candidates = buildLanCandidates(peer)
        var sawFingerprintMismatch = false
        var sawClientCertRejected = false

        if (candidates.isNotEmpty()) {
            val kms = safeKeyManagers(peer)
            val probeResults = probeLanCandidates(candidates, peer.appFingerprint, kms)
            for (res in probeResults) {
                when (res) {
                    is LanProbeResult.Matched -> {
                        val info = RouteInfo(RouteKind.LAN, res.address, res.latencyMs, clockMs())
                        storeCache(info, gen, allowDowngrade = true)
                        if (peer.lastGoodLan != res.address) {
                            onLastGoodLanUpdated(res.address)
                        }
                        return info
                    }
                    is LanProbeResult.ClientCertRejected -> sawClientCertRejected = true
                    is LanProbeResult.FingerprintMismatch -> sawFingerprintMismatch = true
                    is LanProbeResult.Unreachable -> {}
                }
            }
        }

        if (sawClientCertRejected) {
            throw TunnelException(TunnelError.PAIRING_REVOKED, "这台手机的配对已被电脑取消")
        }

        val relay = peer.relay
        if (relay != null) {
            val info = RouteInfo(RouteKind.RELAY, relay.address, -1L, clockMs())
            storeCache(info, gen, allowDowngrade = allowDowngrade)
            return info
        }

        if (sawFingerprintMismatch) {
            throw TunnelException(TunnelError.WRONG_COMPUTER, "这不是你配对的那台电脑")
        }
        throw TunnelException(TunnelError.MAC_OFFLINE, "局域网内找不到电脑，且未配置远程转发")
    }

    /**
     * Actively probes end-to-end connectivity and latency for initial connection / status screen.
     * For Relay, opens an outer TLS 1.3 tunnel (verifying `rk`) and runs an inner TLS 1.3 probe
     * verifying `ak` (and client cert if available), then closes the probe socket.
     */
    @Throws(TunnelException::class)
    fun probeConnectionStatus(forceRefresh: Boolean = true): RouteInfo {
        if (!networkChecker.isNetworkAvailable()) {
            throw TunnelException(TunnelError.NO_NETWORK, "手机当前没有网络连接")
        }
        val peer = peerProvider()
            ?: throw TunnelException(TunnelError.PAIRING_REVOKED, "尚未配对电脑")

        val gen = networkGen.get()
        val route = selectRoute(forceRefresh = forceRefresh)
        if (route.kind == RouteKind.LAN) {
            return route
        }

        val relay = peer.relay
            ?: throw TunnelException(TunnelError.MAC_OFFLINE, "未配置远程转发")

        val startNs = System.nanoTime()
        val opened = RelayHandshake.openPhoneTunnel(
            relay = relay,
            connectTimeoutMs = relayConnectTimeoutMs,
            tlsHandshakeTimeoutMs = relayTlsHandshakeTimeoutMs,
            relayWaitTimeoutMs = relayWaitTimeoutMs
        )
        val verified = LanProbe.verifyOverExistingSocket(
            socket = opened.socket,
            expectedAppFingerprint = peer.appFingerprint,
            keyManagers = safeKeyManagers(peer),
            handshakeTimeoutMs = relayTlsHandshakeTimeoutMs
        )
        if (!verified) {
            throw TunnelException(TunnelError.MAC_OFFLINE, "电脑端服务响应异常")
        }
        val totalMs = ((System.nanoTime() - startNs) / 1_000_000L).coerceAtLeast(1L)
        val measured = RouteInfo(RouteKind.RELAY, relay.address, totalMs, clockMs())
        storeCache(measured, gen)
        return measured
    }

    /**
     * Opens a raw transport upstream socket to Mac's App port (either plain TCP over LAN, or
     * outer-TLS-1.3 SSLSocket via Relay). Carries ZERO inner client certificate identity.
     */
    @Throws(TunnelException::class)
    fun openUpstream(): Pair<Socket, RouteInfo> {
        val peer = peerProvider()
            ?: throw TunnelException(TunnelError.PAIRING_REVOKED, "尚未配对电脑")

        val firstRoute = selectRoute(forceRefresh = false)
        return try {
            openForRoute(firstRoute, peer)
        } catch (e: TunnelException) {
            if (firstRoute.kind == RouteKind.LAN) {
                invalidateCache()
                val fallbackRoute = selectRoute(forceRefresh = true)
                openForRoute(fallbackRoute, peer)
            } else {
                invalidateCache()
                throw e
            }
        }
    }

    private fun openForRoute(route: RouteInfo, peer: PeerProfile): Pair<Socket, RouteInfo> {
        return when (route.kind) {
            RouteKind.LAN -> {
                val sock = Socket()
                try {
                    val connectTimeout = maxOf(lanConnectTimeoutMs, 2_000)
                    sock.connect(InetSocketAddress(route.target.host, route.target.port), connectTimeout)
                    sock.tcpNoDelay = true
                    sock.keepAlive = true
                    sock.soTimeout = 0
                    sock to route
                } catch (e: Exception) {
                    try {
                        sock.close()
                    } catch (_: Exception) {
                    }
                    throw TunnelException(TunnelError.MAC_OFFLINE, "局域网连接失败", e)
                }
            }
            RouteKind.RELAY -> {
                val relay = peer.relay
                    ?: throw TunnelException(TunnelError.RELAY_UNREACHABLE, "缺少转发配置")
                val res = RelayHandshake.openPhoneTunnel(
                    relay = relay,
                    connectTimeoutMs = relayConnectTimeoutMs,
                    tlsHandshakeTimeoutMs = relayTlsHandshakeTimeoutMs,
                    relayWaitTimeoutMs = relayWaitTimeoutMs
                )
                val updated = route.copy(latencyMs = res.latencyMs)
                synchronized(lock) {
                    if (cachedRoute?.kind == RouteKind.RELAY) {
                        cachedRoute = updated
                    }
                }
                res.socket to updated
            }
        }
    }

    private fun safeKeyManagers(peer: PeerProfile): Array<KeyManager>? {
        return try {
            clientKeyManagersProvider(peer)
        } catch (_: Exception) {
            null
        }
    }

    private fun storeCache(info: RouteInfo, expectedGen: Int, allowDowngrade: Boolean = true): Boolean {
        synchronized(lock) {
            if (networkGen.get() != expectedGen) return false
            if (!allowDowngrade &&
                info.kind == RouteKind.RELAY &&
                cachedGen == expectedGen &&
                cachedRoute?.kind == RouteKind.LAN
            ) {
                return false
            }
            cachedRoute = info
            cachedGen = expectedGen
            return true
        }
    }

    private fun buildLanCandidates(peer: PeerProfile): List<HostPort> {
        val out = ArrayList<HostPort>(peer.lanAddresses.size + 1)
        peer.lastGoodLan?.let { out.add(it) }
        for (addr in peer.lanAddresses) {
            if (addr !in out) out.add(addr)
        }
        return out
    }

    private fun probeLanCandidates(
        candidates: List<HostPort>,
        appFingerprint: String,
        keyManagers: Array<KeyManager>?
    ): List<LanProbeResult> {
        if (candidates.size == 1) {
            return listOf(
                lanProber(
                    candidates[0],
                    appFingerprint,
                    keyManagers,
                    lanConnectTimeoutMs,
                    lanHandshakeTimeoutMs
                )
            )
        }
        val futures = try {
            candidates.map { addr ->
                probePool.submit(Callable {
                    lanProber(
                        addr,
                        appFingerprint,
                        keyManagers,
                        lanConnectTimeoutMs,
                        lanHandshakeTimeoutMs
                    )
                })
            }
        } catch (e: Exception) {
            return candidates.map { LanProbeResult.Unreachable(it, e) }
        }
        val waitMs = (lanConnectTimeoutMs + lanHandshakeTimeoutMs + 500).toLong()
        return futures.mapIndexed { idx, f ->
            try {
                f.get(waitMs, TimeUnit.MILLISECONDS)
            } catch (e: Exception) {
                f.cancel(true)
                LanProbeResult.Unreachable(candidates[idx], e)
            }
        }
    }

    fun shutdown() {
        probePool.shutdownNow()
    }
}
