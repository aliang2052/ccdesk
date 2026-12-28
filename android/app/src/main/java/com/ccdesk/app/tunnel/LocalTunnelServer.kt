package com.ccdesk.app.tunnel

import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.Collections
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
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
    private val onTunnelError: (TunnelException) -> Unit = {}
) {
    companion object {
        const val DEFAULT_PORT = 47833
        private const val BACKLOG = 128
        // Any app on the phone can reach this port; it gets no further, but must not pile up sockets.
        private const val MAX_CLIENTS = 64
    }

    private val running = AtomicBoolean(false)
    private val serverSocketRef = AtomicReference<ServerSocket?>(null)
    private val clients = AtomicInteger()
    private val activeSockets: MutableSet<Socket> = Collections.newSetFromMap(ConcurrentHashMap())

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
        val ss = serverSocketRef.getAndSet(null)
        try {
            ss?.close()
        } catch (_: Exception) {
        }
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
        try {
            client.tcpNoDelay = true
            client.keepAlive = true
            client.soTimeout = 0

            val (up, _) = routeSelector.openUpstream()
            upstream = up
            activeSockets.add(up)

            StreamBridge.bridge(client, up, pool)
        } catch (e: TunnelException) {
            onTunnelError(e)
        } catch (_: Exception) {
        } finally {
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
