package com.ccdesk.app.tunnel

import java.io.IOException
import java.net.InetAddress
import java.net.NetworkInterface
import java.net.ServerSocket
import java.net.Socket
import java.util.Collections
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference

/**
 * Local loopback TCP forwarder (127.0.0.1:47833 per PROTOCOL.md §5) that accepts connections from
 * Android WebView (and in-app file downloader) and splices each raw stream to Mac's App port
 * over LAN or Relay.
 *
 * Security invariant:
 * - Carries ZERO inner TLS identity (no client certificate, no Cookie, no page token).
 * - Inner mTLS 1.3 happens end-to-end between WebView and Mac; any other app on the phone
 *   connecting to 127.0.0.1:47833 cannot complete the mTLS handshake with Mac.
 */
class LocalTunnelServer(
    private val routeSelector: RouteSelector,
    private val preferredPort: Int = DEFAULT_PORT,
    private val onPortBound: (Int) -> Unit = {},
    private val onTunnelError: (TunnelException) -> Unit = {},
    private val clockMs: () -> Long = { System.currentTimeMillis() },
    private val onRelayConnectionsChanged: () -> Unit = {},
    private val onStopped: () -> Unit = {}
) {
    companion object {
        const val DEFAULT_PORT = 47833
        const val DEFAULT_IDLE_RETIRE_MS = 1_500L
        // Cutting a request that the computer is still working on would make the page send it twice.
        const val REPLY_WAIT_MS = 60_000L
        // After the phone changed networks the old path may be dead, so don't let the page hang on it.
        const val STALE_REPLY_WAIT_MS = 8_000L
        private const val STALE_SWEEP_MS = 500L
        private const val BACKLOG = 128
        // Any app on the phone can reach this port; it gets no further, but must not pile up sockets.
        private const val MAX_CLIENTS = 64
    }

    private class ActiveConn(
        val client: Socket,
        val upstream: Socket,
        val routeKind: RouteKind,
        createdAtMs: Long
    ) {
        val lastActivityMs = AtomicLong(createdAtMs)
        val retireWhenIdle = AtomicBoolean(false)
        val closed = AtomicBoolean(false)
        val stale = AtomicBoolean(false)
        private val awaitingReply = AtomicBoolean(false)

        fun touch(nowMs: Long, fromClient: Boolean) {
            awaitingReply.set(fromClient)
            lastActivityMs.set(nowMs)
        }

        /** Ms until this connection may be closed; a request still waiting for its reply is not idle. */
        fun remainingMs(nowMs: Long, idleThresholdMs: Long): Long {
            val replyWait = if (stale.get()) STALE_REPLY_WAIT_MS else REPLY_WAIT_MS
            val quiet = if (awaitingReply.get()) maxOf(idleThresholdMs, replyWait) else idleThresholdMs
            return quiet - (nowMs - lastActivityMs.get()).coerceAtLeast(0L)
        }

        fun interfaceGone(): Boolean = try {
            NetworkInterface.getByInetAddress(upstream.localAddress) == null
        } catch (_: Exception) {
            false
        }
    }

    private val running = AtomicBoolean(false)
    private val sweeping = AtomicBoolean(false)
    private val serverSocketRef = AtomicReference<ServerSocket?>(null)
    private val clients = AtomicInteger()
    private val activeSockets: MutableSet<Socket> = Collections.newSetFromMap(ConcurrentHashMap())
    private val activeConnections: MutableSet<ActiveConn> = Collections.newSetFromMap(ConcurrentHashMap())

    @Volatile
    var boundPort: Int = -1
        private set

    @Volatile
    private var acceptThread: Thread? = null

    @Volatile
    private var workerPool: ExecutorService? = null

    fun isRunning(): Boolean = running.get()

    @Synchronized
    @Throws(IOException::class)
    fun start(): Int {
        if (running.get() && boundPort > 0) return boundPort

        val loopback = InetAddress.getByName("127.0.0.1")
        val ss = bindLoopback(loopback, preferredPort)
        serverSocketRef.set(ss)
        boundPort = ss.localPort
        running.set(true)

        val pool = Executors.newCachedThreadPool { r ->
            Thread(r, "ccdesk-tunnel-io").apply { isDaemon = true }
        }
        workerPool = pool

        onPortBound(boundPort)

        val accepter = Thread({ acceptLoop(ss, pool) }, "ccdesk-tunnel-accept").apply {
            isDaemon = true
        }
        acceptThread = accepter
        accepter.start()
        return boundPort
    }

    @Synchronized
    fun stop() {
        if (!running.getAndSet(false)) return
        onStopped()
        val ss = serverSocketRef.getAndSet(null)
        try {
            ss?.close()
        } catch (_: Exception) {
        }
        activeConnections.clear()
        for (sock in activeSockets.toList()) {
            try {
                sock.close()
            } catch (_: Exception) {
            }
        }
        activeSockets.clear()
        workerPool?.shutdownNow()
        workerPool = null
        acceptThread = null
    }

    fun hasActiveRelayConnections(): Boolean =
        activeConnections.any { it.routeKind == RouteKind.RELAY }

    fun hasUnretiredRelayConnections(): Boolean =
        activeConnections.any { it.routeKind == RouteKind.RELAY && !it.retireWhenIdle.get() }

    fun hasRetiringRelayConnections(): Boolean =
        activeConnections.any { it.routeKind == RouteKind.RELAY && it.retireWhenIdle.get() }

    /**
     * Marks active relay connections for LAN switch: closes any that have been idle for at least
     * [idleThresholdMs] immediately, and leaves busy ones open until they become idle.
     *
     * @return ms until the earliest busy relay connection could reach [idleThresholdMs], or null if none remain.
     */
    fun retireRelayConnections(idleThresholdMs: Long = DEFAULT_IDLE_RETIRE_MS): Long? {
        val now = clockMs()
        var minRemaining: Long? = null
        for (conn in activeConnections) {
            if (conn.routeKind != RouteKind.RELAY) continue
            conn.retireWhenIdle.set(true)
            val remaining = conn.remainingMs(now, idleThresholdMs)
            if (remaining <= 0L) {
                closeConn(conn)
            } else {
                // The reply may arrive any moment, so look again soon.
                val next = remaining.coerceAtMost(idleThresholdMs)
                minRemaining = minOf(minRemaining ?: next, next)
            }
        }
        return minRemaining
    }

    /**
     * Re-checks retiring relay connections and closes any that are now idle for at least [idleThresholdMs].
     *
     * @return ms until the earliest remaining retiring relay connection could become idle, or null if none remain.
     */
    fun closeIdleRetiringRelayConnections(idleThresholdMs: Long = DEFAULT_IDLE_RETIRE_MS): Long? {
        val now = clockMs()
        var minRemaining: Long? = null
        for (conn in activeConnections) {
            if (conn.routeKind != RouteKind.RELAY || !conn.retireWhenIdle.get()) continue
            val remaining = conn.remainingMs(now, idleThresholdMs)
            if (remaining <= 0L) {
                closeConn(conn)
            } else {
                // The reply may arrive any moment, so look again soon.
                val next = remaining.coerceAtMost(idleThresholdMs)
                minRemaining = minOf(minRemaining ?: next, next)
            }
        }
        return minRemaining
    }

    fun cancelRelayRetirement() {
        for (conn in activeConnections) {
            conn.retireWhenIdle.set(false)
        }
    }

    /** Moves connections opened on the previous network over to the new one. */
    fun onNetworkChanged() {
        for (conn in activeConnections) conn.stale.set(true)
        if (activeConnections.isEmpty() || !sweeping.compareAndSet(false, true)) return
        Thread({
            try {
                while (running.get() && closeStaleConnections()) Thread.sleep(STALE_SWEEP_MS)
            } catch (_: InterruptedException) {
            } finally {
                sweeping.set(false)
            }
        }, "ccdesk-tunnel-sweep").apply { isDaemon = true }.start()
    }

    /** @return whether connections from the previous network are still open. */
    internal fun closeStaleConnections(): Boolean {
        val now = clockMs()
        for (conn in activeConnections) {
            if (conn.stale.get() && (conn.interfaceGone() || conn.remainingMs(now, DEFAULT_IDLE_RETIRE_MS) <= 0L)) {
                closeConn(conn)
            }
        }
        return activeConnections.any { it.stale.get() }
    }

    private fun closeConn(conn: ActiveConn) {
        if (conn.closed.compareAndSet(false, true)) {
            activeConnections.remove(conn)
            closeQuietly(conn.client)
            closeQuietly(conn.upstream)
        }
    }

    private fun bindLoopback(loopback: InetAddress, preferred: Int): ServerSocket {
        if (preferred in 1..65535) {
            try {
                return ServerSocket(preferred, BACKLOG, loopback).apply {
                    reuseAddress = true
                }
            } catch (_: IOException) {
                // Preferred port occupied -> fall back to an available ephemeral port
            }
        }
        return ServerSocket(0, BACKLOG, loopback).apply {
            reuseAddress = true
        }
    }

    private fun acceptLoop(serverSocket: ServerSocket, pool: ExecutorService) {
        while (running.get()) {
            val client = try {
                serverSocket.accept()
            } catch (_: IOException) {
                if (!running.get() || serverSocket.isClosed) break
                try {
                    Thread.sleep(100)
                } catch (_: InterruptedException) {
                    break
                }
                continue
            }
            if (clients.incrementAndGet() > MAX_CLIENTS) {
                clients.decrementAndGet()
                closeQuietly(client)
                continue
            }
            try {
                pool.execute {
                    try {
                        handleClient(client, pool)
                    } finally {
                        clients.decrementAndGet()
                    }
                }
            } catch (_: Exception) {
                clients.decrementAndGet()
                closeQuietly(client)
            }
        }
    }

    private fun handleClient(client: Socket, pool: ExecutorService) {
        activeSockets.add(client)
        var upstream: Socket? = null
        var conn: ActiveConn? = null
        try {
            client.tcpNoDelay = true
            client.keepAlive = true
            client.soTimeout = 0

            val (up, route) = routeSelector.openUpstream()
            upstream = up
            if (!running.get()) return
            activeSockets.add(up)

            val active = ActiveConn(client, up, route.kind, clockMs())
            conn = active
            activeConnections.add(active)
            if (route.kind == RouteKind.RELAY) {
                onRelayConnectionsChanged()
            }

            StreamBridge.bridge(client, up, pool) { fromClient ->
                active.touch(clockMs(), fromClient)
            }
        } catch (e: TunnelException) {
            onTunnelError(e)
        } catch (_: Exception) {
        } finally {
            if (conn != null) {
                activeConnections.remove(conn)
                if (conn.routeKind == RouteKind.RELAY) {
                    onRelayConnectionsChanged()
                }
            }
            activeSockets.remove(client)
            closeQuietly(client)
            if (upstream != null) {
                activeSockets.remove(upstream)
                closeQuietly(upstream)
            }
        }
    }

    private fun closeQuietly(socket: Socket) {
        try {
            if (!socket.isClosed) socket.close()
        } catch (_: Exception) {
        }
    }
}
