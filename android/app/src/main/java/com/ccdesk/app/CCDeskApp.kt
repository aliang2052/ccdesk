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
import com.ccdesk.app.tunnel.LocalTunnelServer
import com.ccdesk.app.tunnel.NetworkChecker
import com.ccdesk.app.tunnel.PairingClient
import com.ccdesk.app.tunnel.PeerProfile
import com.ccdesk.app.tunnel.RouteInfo
import com.ccdesk.app.tunnel.RouteSelector
import com.ccdesk.app.tunnel.TunnelException

/**
 * Holds app-wide tunnel coordinator, encrypted peer repository, App Lock manager,
 * and network change listener.
 */
class CCDeskApp : Application() {

    lateinit var peerRepository: PeerRepository
        private set

    lateinit var appLockManager: AppLockManager
        private set

    lateinit var routeSelector: RouteSelector
        private set

    @Volatile
    private var tunnelServer: LocalTunnelServer? = null

    @Volatile
    var lastTunnelError: TunnelException? = null
        private set

    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private var startedActivities = 0

    override fun onCreate() {
        super.onCreate()
        AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM)

        peerRepository = PeerRepository(this)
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

    fun isNetworkOnline(): Boolean {
        val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return true
        val active = cm.activeNetwork ?: return false
        val caps = cm.getNetworkCapabilities(active) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
            (caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) ||
                caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) ||
                caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) ||
                caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN))
    }

    @Synchronized
    fun ensureTunnelStarted(): Int {
        val existing = tunnelServer
        if (existing != null && existing.isRunning() && existing.boundPort > 0) {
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
            }
        )
        val port = server.start()
        tunnelServer = server
        return port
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
        peerRepository.saveSinglePeer(peer)
        val port = ensureTunnelStarted()
        writeSessionCookie(sessionCookie, port)
        routeSelector.onNetworkChanged()
        clearLastTunnelError()
    }

    /**
     * Per PROTOCOL.md §3.6: after connecting to Mac, fetch updated relay config via
     * `GET /api/app/relay` over the mTLS App port. Fails silently if unsupported or offline.
     */
    fun refreshRelayConfigQuietly() {
        val peer = peerRepository.getActivePeer() ?: return
        val keyManagers = DeviceIdentityStore.buildKeyManagers(peer) ?: return
        val port = currentTunnelPort()
        val cookie = try {
            CookieManager.getInstance().getCookie("https://127.0.0.1:$port/")
        } catch (_: Exception) {
            null
        } ?: return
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

    @Synchronized
    fun disconnectCurrentPeer() {
        peerRepository.clearAllPeers()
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
            override fun onAvailable(network: Network) {
                routeSelector.onNetworkChanged()
            }

            override fun onLost(network: Network) {
                routeSelector.onNetworkChanged()
            }

            // Signal strength also lands here every few seconds; only a different link matters.
            private var lastLink: String? = null

            override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
                val link = "$network/" + (0..8).filter { runCatching { caps.hasTransport(it) }.getOrDefault(false) }
                if (link != lastLink) {
                    lastLink = link
                    routeSelector.onNetworkChanged()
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
                    appLockManager.markForegrounded()
                }
                startedActivities++
            }

            override fun onActivityStopped(activity: Activity) {
                startedActivities = (startedActivities - 1).coerceAtLeast(0)
                if (startedActivities == 0 && !activity.isChangingConfigurations) {
                    appLockManager.markBackgrounded()
                }
            }

            override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) {}
            override fun onActivityResumed(activity: Activity) {}
            override fun onActivityPaused(activity: Activity) {}
            override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) {}
            override fun onActivityDestroyed(activity: Activity) {}
        })
    }
}
