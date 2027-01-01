package com.ccdesk.app

import android.app.Activity
import android.app.Application
import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
import android.os.Bundle
import android.webkit.CookieManager
import android.webkit.WebStorage
import android.webkit.WebView
import androidx.appcompat.app.AppCompatDelegate
import com.ccdesk.app.storage.AppLockManager
import com.ccdesk.app.storage.DeviceIdentityStore
import com.ccdesk.app.storage.PeerRepository
import com.ccdesk.app.storage.VerifyKeyStore
import com.ccdesk.app.tunnel.LanUpgradeMonitor
import com.ccdesk.app.tunnel.LocalTunnelServer
import com.ccdesk.app.tunnel.NetworkChecker
import com.ccdesk.app.tunnel.NetworkType
import com.ccdesk.app.tunnel.PairingClient
import com.ccdesk.app.tunnel.PeerProfile
import com.ccdesk.app.tunnel.RouteInfo
import com.ccdesk.app.tunnel.RouteKind
import com.ccdesk.app.tunnel.RouteSelector
import com.ccdesk.app.tunnel.TunnelException
import com.ccdesk.app.web.DownloadManagerStore
import com.ccdesk.app.web.PageCache
import java.io.File

/**
 * Holds app-wide tunnel coordinator, encrypted peer repository, App Lock manager,
 * and network change listener.
 */
class CCDeskApp : Application() {

    lateinit var verifyKeyStore: VerifyKeyStore
        private set

    lateinit var peerRepository: PeerRepository
        private set

    lateinit var appLockManager: AppLockManager
        private set

    lateinit var routeSelector: RouteSelector
        private set

    lateinit var pageCache: PageCache
        private set

    lateinit var downloadManager: DownloadManagerStore
        private set

    @Volatile
    private var tunnelServer: LocalTunnelServer? = null

    @Volatile
    private var lanUpgradeMonitor: LanUpgradeMonitor? = null

    @Volatile
    var lastTunnelError: TunnelException? = null
        private set

    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private var startedActivities = 0

    @Volatile
    private var isAppInForeground = false

    /** Set by the visible screen, so "can't connect" clears itself once the phone is back online. */
    @Volatile
    var onNetworkAvailable: (() -> Unit)? = null

    override fun onCreate() {
        super.onCreate()
        AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM)

        pageCache = PageCache(File(noBackupFilesDir, "page_cache"))
        downloadManager = DownloadManagerStore(this)
        verifyKeyStore = VerifyKeyStore(this)
        peerRepository = PeerRepository(
            context = this,
            verifyKeyStore = verifyKeyStore,
            onPeerRemoved = { peerId -> pageCache.clearPeer(peerId) },
            onAllPeersCleared = { pageCache.clearAll() }
        )
        appLockManager = AppLockManager(this)
        routeSelector = RouteSelector(
            peerProvider = { peerRepository.getActivePeer() },
            clientKeyManagersProvider = { peer -> DeviceIdentityStore.buildKeyManagers(peer) },
            onLastGoodLanUpdated = { addr ->
                peerRepository.getActivePeer()?.let { peer ->
                    peerRepository.updateLastGoodLan(peer.id, addr)
                }
            },
            networkChecker = NetworkChecker { isNetworkOnline() }
        )

        registerNetworkObserver()
        registerAppLockLifecycleObserver()
    }

    fun currentNetworkType(): NetworkType {
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            ?: return NetworkType.NONE
        val active = cm.activeNetwork ?: return NetworkType.NONE
        return classifyNetworkCapabilities(cm.getNetworkCapabilities(active))
    }

    private fun classifyNetworkCapabilities(caps: NetworkCapabilities?): NetworkType {
        if (caps == null || !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) {
            return NetworkType.NONE
        }
        return when {
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> NetworkType.WIFI
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> NetworkType.ETHERNET
            caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) -> NetworkType.VPN
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> NetworkType.CELLULAR
            else -> NetworkType.NONE
        }
    }

    fun isNetworkOnline(): Boolean {
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return true
        val active = cm.activeNetwork ?: return false
        return classifyNetworkCapabilities(cm.getNetworkCapabilities(active)) != NetworkType.NONE
    }

    @Synchronized
    fun ensureTunnelStarted(): Int {
        check(!connectionPaused) { "连接已暂停" }
        val existing = tunnelServer
        if (existing != null && existing.isRunning() && existing.boundPort > 0) {
            ensureLanUpgradeMonitorLocked(existing)
            return existing.boundPort
        }
        val preferred = LocalTunnelServer.DEFAULT_PORT
        val server = LocalTunnelServer(
            routeSelector = routeSelector,
            preferredPort = preferred,
            onPortBound = { bound ->
                peerRepository.setRememberedTunnelPort(bound)
            },
            onTunnelError = { err ->
                lastTunnelError = err
            },
            onRelayConnectionsChanged = {
                lanUpgradeMonitor?.onRelayConnectionsChanged()
            },
            onStopped = {
                stopLanUpgradeMonitor()
            }
        )
        val port = server.start()
        tunnelServer = server
        ensureLanUpgradeMonitorLocked(server)
        return port
    }

    @Synchronized
    private fun ensureLanUpgradeMonitorIfTunnelRunning() {
        val server = tunnelServer ?: return
        if (server.isRunning()) {
            ensureLanUpgradeMonitorLocked(server)
        }
    }

    @Synchronized
    private fun ensureLanUpgradeMonitorLocked(server: LocalTunnelServer) {
        val existing = lanUpgradeMonitor
        if (existing != null && !existing.isStopped()) return
        val monitor = LanUpgradeMonitor(
            routeSelector = routeSelector,
            tunnelServer = server,
            networkTypeProvider = { currentNetworkType() },
            initialForeground = isAppInForeground
        )
        lanUpgradeMonitor = monitor
        if (server.hasActiveRelayConnections()) {
            monitor.onRelayConnectionsChanged()
        }
    }

    @Synchronized
    fun stopLanUpgradeMonitor() {
        lanUpgradeMonitor?.stop()
        lanUpgradeMonitor = null
    }

    fun currentTunnelPort(): Int {
        val srv = tunnelServer
        if (srv != null && srv.isRunning() && srv.boundPort > 0) {
            return srv.boundPort
        }
        return peerRepository.getRememberedTunnelPort()
    }

    fun currentOrigin(): String = "https://127.0.0.1:${currentTunnelPort()}"

    fun clearLastTunnelError() {
        lastTunnelError = null
    }

    fun probeStatus(forceRefresh: Boolean = true): RouteInfo {
        lastTunnelError = null
        return try {
            routeSelector.probeConnectionStatus(forceRefresh = forceRefresh)
        } catch (e: TunnelException) {
            lastTunnelError = e
            throw e
        }
    }

    fun writeSessionCookie(cookieNameValue: String, port: Int = currentTunnelPort()) {
        val origin = "https://127.0.0.1:$port/"
        val trimmed = cookieNameValue.trim()
        val header = if (trimmed.contains(';')) {
            trimmed
        } else {
            "$trimmed; Path=/; Max-Age=34560000; Secure; HttpOnly; SameSite=Lax"
        }
        try {
            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            cm.setCookie(origin, header)
            cm.flush()
        } catch (_: Exception) {
        }
    }

    fun setPairedPeer(peer: PeerProfile, sessionCookie: String) {
        pageCache.clearAll()
        peerRepository.saveSinglePeer(peer)
        resumeConnection()
        val port = ensureTunnelStarted()
        writeSessionCookie(sessionCookie, port)
        routeSelector.onNetworkChanged()
        clearLastTunnelError()
    }

    fun currentTunnelCookie(port: Int = currentTunnelPort()): String? {
        return try {
            CookieManager.getInstance().getCookie("https://127.0.0.1:$port/")
        } catch (_: Exception) {
            null
        }
    }

    fun isCurrentlyOnLan(): Boolean {
        val cached = routeSelector.currentCachedRoute()
        if (cached != null) return cached.kind == RouteKind.LAN
        return runCatching { routeSelector.selectRoute(forceRefresh = false).kind == RouteKind.LAN }
            .getOrDefault(false)
    }

    /**
     * Per PROTOCOL.md §3.6: after connecting to Mac, fetch updated relay config via
     * `GET /api/app/relay` over the mTLS App port. Fails silently if unsupported or offline.
     */
    fun refreshRelayConfigQuietly() {
        val peer = peerRepository.getActivePeer() ?: return
        val keyManagers = DeviceIdentityStore.buildKeyManagers(peer) ?: return
        val port = currentTunnelPort()
        val cookie = currentTunnelCookie(port) ?: return
        if (cookie.isBlank()) return

        when (
            val res = PairingClient.fetchUpdatedRelay(
                tunnelPort = port,
                appFingerprint = peer.appFingerprint,
                keyManagers = keyManagers,
                cookieHeader = cookie,
                currentToken = peer.relay?.token
            )
        ) {
            is PairingClient.RelayFetchResult.Updated -> {
                peerRepository.updateRelayConfig(peer.id, res.relay)
                routeSelector.invalidateCache()
            }
            PairingClient.RelayFetchResult.Failed -> {}
        }
    }

    private val connectionPrefs by lazy { getSharedPreferences("connection_state", MODE_PRIVATE) }
    val connectionPaused: Boolean get() = connectionPrefs.getBoolean("paused", false)

    @Synchronized
    fun pauseConnection() {
        connectionPrefs.edit().putBoolean("paused", true).apply()
        stopLanUpgradeMonitor()
        tunnelServer?.stop()
        tunnelServer = null
        routeSelector.onNetworkChanged()
        clearLastTunnelError()
    }

    fun resumeConnection() {
        connectionPrefs.edit().remove("paused").apply()
    }

    @Synchronized
    fun forgetCurrentPeer() {
        resumeConnection()
        stopLanUpgradeMonitor()
        peerRepository.clearAllPeers()
        pageCache.clearAll()
        routeSelector.onNetworkChanged()
        clearLastTunnelError()
        tunnelServer?.stop()
        tunnelServer = null
        try {
            val cm = CookieManager.getInstance()
            cm.removeAllCookies(null)
            cm.flush()
        } catch (_: Exception) {
        }
        try {
            WebStorage.getInstance().deleteAllData()
        } catch (_: Exception) {
        }
        try {
            WebView.clearClientCertPreferences(null)
        } catch (_: Exception) {
        }
    }

    fun deviceDisplayName(): String {
        val rawModel = (Build.MODEL ?: "Android").trim()
        return rawModel
            .replace(Regex("[\\x00-\\x1f\\x7f]"), " ")
            .replace(Regex("\\s+"), " ")
            .trim()
            .take(40)
            .ifEmpty { "Android" }
    }

    fun buildUserAgentSuffix(): String = " CCDeskApp/${BuildConfig.VERSION_NAME}"

    private fun registerNetworkObserver() {
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        val cb = object : ConnectivityManager.NetworkCallback() {
            // Signal strength also lands here every few seconds; only a different link matters.
            private var lastLink: String? = null
            private var lastWifiNetwork: Network? = null

            override fun onAvailable(network: Network) {
                routeSelector.onNetworkChanged()
                tunnelServer?.onNetworkChanged()
                onNetworkAvailable?.invoke()
                val type = classifyNetworkCapabilities(cm.getNetworkCapabilities(network))
                if (type == NetworkType.WIFI) {
                    if (lastWifiNetwork != network) {
                        lastWifiNetwork = network
                        lanUpgradeMonitor?.onNetworkChanged(NetworkType.WIFI)
                    }
                } else if (type != NetworkType.NONE) {
                    lastWifiNetwork = null
                    lanUpgradeMonitor?.onNetworkChanged(type)
                }
            }

            override fun onLost(network: Network) {
                routeSelector.onNetworkChanged()
                tunnelServer?.onNetworkChanged()
                if (lastWifiNetwork == network) {
                    lastWifiNetwork = null
                }
                val active = cm.activeNetwork
                val type = if (active != null && active != network) {
                    classifyNetworkCapabilities(cm.getNetworkCapabilities(active))
                } else {
                    NetworkType.NONE
                }
                lanUpgradeMonitor?.onNetworkChanged(type)
            }

            override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
                val link = "$network/" + (0..8).filter { runCatching { caps.hasTransport(it) }.getOrDefault(false) }
                val linkChanged = link != lastLink
                if (linkChanged) {
                    lastLink = link
                    routeSelector.onNetworkChanged()
                    tunnelServer?.onNetworkChanged()
                }
                val type = classifyNetworkCapabilities(caps)
                if (type == NetworkType.WIFI) {
                    if (lastWifiNetwork != network) {
                        lastWifiNetwork = network
                        lanUpgradeMonitor?.onNetworkChanged(NetworkType.WIFI)
                    }
                } else if (linkChanged) {
                    lastWifiNetwork = null
                    lanUpgradeMonitor?.onNetworkChanged(type)
                }
            }
        }
        try {
            cm.registerDefaultNetworkCallback(cb)
            networkCallback = cb
        } catch (_: Exception) {
        }
    }

    private fun registerAppLockLifecycleObserver() {
        registerActivityLifecycleCallbacks(object : ActivityLifecycleCallbacks {
            override fun onActivityStarted(activity: Activity) {
                if (startedActivities == 0) {
                    isAppInForeground = true
                    appLockManager.markForegrounded()
                    ensureLanUpgradeMonitorIfTunnelRunning()
                    lanUpgradeMonitor?.onForegroundChanged(true)
                }
                startedActivities++
            }

            override fun onActivityStopped(activity: Activity) {
                startedActivities = (startedActivities - 1).coerceAtLeast(0)
                if (startedActivities == 0 && !activity.isChangingConfigurations) {
                    isAppInForeground = false
                    appLockManager.markBackgrounded()
                    lanUpgradeMonitor?.onForegroundChanged(false)
                }
            }

            override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) {}
            override fun onActivityResumed(activity: Activity) {}
            override fun onActivityPaused(activity: Activity) {}
            override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) {}
            override fun onActivityDestroyed(activity: Activity) {}
        })
    }

    override fun onTerminate() {
        stopLanUpgradeMonitor()
        tunnelServer?.stop()
        tunnelServer = null
        networkCallback?.let { cb ->
            try {
                (getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager)
                    ?.unregisterNetworkCallback(cb)
            } catch (_: Exception) {
            }
            networkCallback = null
        }
        routeSelector.shutdown()
        super.onTerminate()
    }
}
