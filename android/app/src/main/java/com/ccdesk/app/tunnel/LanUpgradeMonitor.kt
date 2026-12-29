package com.ccdesk.app.tunnel

import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit

enum class NetworkType {
    WIFI,
    ETHERNET,
    VPN,
    CELLULAR,
    NONE;

    val allowsLanProbe: Boolean
        get() = this == WIFI || this == ETHERNET || this == VPN
}

fun interface TaskHandle {
    fun cancel()
}

interface MonitorScheduler {
    fun schedule(delayMs: Long, task: Runnable): TaskHandle
    fun shutdown()
}

class ExecutorMonitorScheduler(
    threadName: String = "ccdesk-lan-monitor"
) : MonitorScheduler {
    private val executor: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, threadName).apply { isDaemon = true }
    }

    override fun schedule(delayMs: Long, task: Runnable): TaskHandle {
        val future = try {
            executor.schedule(task, delayMs.coerceAtLeast(0L), TimeUnit.MILLISECONDS)
        } catch (_: Exception) {
            return TaskHandle {}
        }
        return TaskHandle { future.cancel(false) }
    }

    override fun shutdown() {
        executor.shutdownNow()
    }
}

/**
 * Periodically probes LAN candidates while active relay connections exist on a non-cellular
 * network (Wi-Fi/Ethernet/VPN) and the app is in the foreground.
 *
 * - On Wi-Fi switch: probes immediately (0ms), then retries after 2s, 5s, and every 15s thereafter.
 * - On LAN match: updates RouteSelector cache to LAN and retires idle relay connections (>= 1.5s
 *   without send/recv), waiting for busy connections to go idle before closing them.
 * - On probe failure: leaves existing connections and relay cache untouched, never reports errors.
 * - Single-flight: at most one probe runs at any time.
 * - Stopped cleanly on unpair / tunnel stop / Activity onDestroy without leaking threads.
 */
class LanUpgradeMonitor(
    private val probeLan: () -> Boolean,
    private val hasActiveRelay: () -> Boolean,
    private val hasUnretiredRelay: () -> Boolean,
    private val hasRetiringRelay: () -> Boolean,
    private val retireRelayConnections: (idleThresholdMs: Long) -> Long?,
    private val closeIdleRetiringRelay: (idleThresholdMs: Long) -> Long?,
    private val cancelRelayRetirement: () -> Unit,
    private val networkTypeProvider: () -> NetworkType,
    private val clockMs: () -> Long = { System.currentTimeMillis() },
    private val scheduler: MonitorScheduler = ExecutorMonitorScheduler(),
    private val periodicIntervalMs: Long = PERIODIC_INTERVAL_MS,
    private val wifiRetryDelaysMs: LongArray = WIFI_RETRY_DELAYS_MS,
    private val idleThresholdMs: Long = IDLE_THRESHOLD_MS,
    initialForeground: Boolean = true
) {
    companion object {
        const val PERIODIC_INTERVAL_MS = 15_000L
        const val IDLE_THRESHOLD_MS = LocalTunnelServer.DEFAULT_IDLE_RETIRE_MS
        const val WIFI_BURST_WINDOW_MS = 10_000L
        val WIFI_RETRY_DELAYS_MS = longArrayOf(0L, 2_000L, 5_000L)
    }

    constructor(
        routeSelector: RouteSelector,
        tunnelServer: LocalTunnelServer,
        networkTypeProvider: () -> NetworkType,
        clockMs: () -> Long = { System.currentTimeMillis() },
        scheduler: MonitorScheduler = ExecutorMonitorScheduler(),
        initialForeground: Boolean = true
    ) : this(
        probeLan = { routeSelector.probeLanForUpgrade() != null },
        hasActiveRelay = { tunnelServer.hasActiveRelayConnections() },
        hasUnretiredRelay = { tunnelServer.hasUnretiredRelayConnections() },
        hasRetiringRelay = { tunnelServer.hasRetiringRelayConnections() },
        retireRelayConnections = { threshold -> tunnelServer.retireRelayConnections(threshold) },
        closeIdleRetiringRelay = { threshold -> tunnelServer.closeIdleRetiringRelayConnections(threshold) },
        cancelRelayRetirement = { tunnelServer.cancelRelayRetirement() },
        networkTypeProvider = networkTypeProvider,
        clockMs = clockMs,
        scheduler = scheduler,
        initialForeground = initialForeground
    )

    private val lock = Any()
    private var stopped = false
    private var foreground = initialForeground
    private var probeInFlight = false
    private var probeTask: TaskHandle? = null
    private var retireTask: TaskHandle? = null
    private var probeGen = 0
    private var wifiRetryIndex = -1
    private var wifiSwitchedAtMs = Long.MIN_VALUE
    private var pendingRescheduleOnProbeFinish = false

    fun isStopped(): Boolean = synchronized(lock) { stopped }

    fun onNetworkChanged(newType: NetworkType = networkTypeProvider()) {
        synchronized(lock) {
            if (stopped) return
            probeGen++
            cancelTasksLocked()
            pendingRescheduleOnProbeFinish = false
            cancelRelayRetirement()

            if (!newType.allowsLanProbe) {
                wifiRetryIndex = -1
                wifiSwitchedAtMs = Long.MIN_VALUE
            } else if (newType == NetworkType.WIFI) {
                wifiSwitchedAtMs = clockMs()
                if (foreground && hasUnretiredRelay()) {
                    wifiRetryIndex = 0
                    scheduleOrDeferProbeLocked()
                } else {
                    // If a new relay connection opens shortly after switching to Wi-Fi (meaning
                    // the initial RouteSelector LAN probe failed), retry after 2s, 5s, then 15s.
                    wifiRetryIndex = if (wifiRetryDelaysMs.size > 1) 1 else -1
                }
            } else {
                wifiRetryIndex = -1
                wifiSwitchedAtMs = Long.MIN_VALUE
                if (foreground && hasUnretiredRelay()) {
                    scheduleOrDeferProbeLocked()
                }
            }
        }
    }

    fun onForegroundChanged(isForeground: Boolean) {
        synchronized(lock) {
            if (stopped || foreground == isForeground) return
            foreground = isForeground
            if (!isForeground) {
                probeGen++
                cancelTasksLocked()
                pendingRescheduleOnProbeFinish = false
                return
            }
            val net = networkTypeProvider()
            if (!net.allowsLanProbe) return
            if (hasRetiringRelay()) {
                scheduleRetireCheckLocked(0L, probeGen)
            }
            if (hasUnretiredRelay()) {
                scheduleOrDeferProbeLocked()
            }
        }
    }

    fun onRelayConnectionsChanged() {
        synchronized(lock) {
            if (stopped) return
            if (!hasActiveRelay()) {
                cancelTasksLocked()
                pendingRescheduleOnProbeFinish = false
                return
            }
            if (!foreground) return
            val net = networkTypeProvider()
            if (!net.allowsLanProbe) return
            if (!hasUnretiredRelay()) return
            if (probeInFlight || probeTask != null) return
            if (net != NetworkType.WIFI || clockMs() - wifiSwitchedAtMs > WIFI_BURST_WINDOW_MS) {
                wifiRetryIndex = -1
            }
            scheduleNextProbeLocked()
        }
    }

    fun stop() {
        synchronized(lock) {
            if (stopped) return
            stopped = true
            probeGen++
            cancelTasksLocked()
            pendingRescheduleOnProbeFinish = false
            cancelRelayRetirement()
        }
        scheduler.shutdown()
    }

    private fun runProbe(expectedGen: Int) {
        synchronized(lock) {
            probeTask = null
            if (stopped || !foreground || expectedGen != probeGen) return
            if (!networkTypeProvider().allowsLanProbe) return
            if (!hasUnretiredRelay()) return
            if (probeInFlight) return
            probeInFlight = true
        }

        val matched = try {
            probeLan()
        } catch (_: Exception) {
            false
        }

        synchronized(lock) {
            probeInFlight = false
            if (stopped) return

            if (pendingRescheduleOnProbeFinish) {
                pendingRescheduleOnProbeFinish = false
                if (foreground && networkTypeProvider().allowsLanProbe && hasUnretiredRelay()) {
                    scheduleNextProbeLocked()
                }
                return
            }

            if (expectedGen != probeGen || !foreground || !networkTypeProvider().allowsLanProbe) {
                return
            }

            if (matched) {
                wifiRetryIndex = -1
                val nextDelayMs = retireRelayConnections(idleThresholdMs)
                if (nextDelayMs != null) {
                    scheduleRetireCheckLocked(nextDelayMs, expectedGen)
                }
            } else {
                advanceRetryStepLocked()
                if (hasUnretiredRelay()) {
                    scheduleNextProbeLocked()
                }
            }
        }
    }

    private fun runRetireCheck(expectedGen: Int) {
        synchronized(lock) {
            retireTask = null
            if (stopped || !foreground || expectedGen != probeGen) return
            if (!networkTypeProvider().allowsLanProbe) return
            val nextDelayMs = closeIdleRetiringRelay(idleThresholdMs)
            if (nextDelayMs != null) {
                scheduleRetireCheckLocked(nextDelayMs, expectedGen)
            }
        }
    }

    private fun scheduleOrDeferProbeLocked() {
        if (probeInFlight) {
            pendingRescheduleOnProbeFinish = true
        } else if (probeTask == null) {
            scheduleNextProbeLocked()
        }
    }

    private fun scheduleNextProbeLocked() {
        val delayMs = if (wifiRetryIndex in wifiRetryDelaysMs.indices) {
            wifiRetryDelaysMs[wifiRetryIndex]
        } else {
            periodicIntervalMs
        }
        val gen = probeGen
        probeTask?.cancel()
        probeTask = scheduler.schedule(delayMs) {
            runProbe(gen)
        }
    }

    private fun advanceRetryStepLocked() {
        if (wifiRetryIndex in wifiRetryDelaysMs.indices) {
            wifiRetryIndex++
            if (wifiRetryIndex >= wifiRetryDelaysMs.size) {
                wifiRetryIndex = -1
            }
        }
    }

    private fun scheduleRetireCheckLocked(delayMs: Long, gen: Int) {
        retireTask?.cancel()
        retireTask = scheduler.schedule(delayMs.coerceAtLeast(0L)) {
            runRetireCheck(gen)
        }
    }

    private fun cancelTasksLocked() {
        probeTask?.cancel()
        probeTask = null
        retireTask?.cancel()
        retireTask = null
    }
}
