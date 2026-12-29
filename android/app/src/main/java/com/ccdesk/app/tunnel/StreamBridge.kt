package com.ccdesk.app.tunnel

import java.io.IOException
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.ExecutorService
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicLong
import javax.net.ssl.SSLSocket

/**
 * Bidirectional raw stream bridge supporting both plain TCP [Socket] and outer-TLS [SSLSocket].
 *
 * Per PROTOCOL.md §4 ("任一边关闭：把已收到的发完，然后两边都关（不需要半关闭）"):
 * - Pumps both directions concurrently with 16 KiB buffers and immediate flush.
 * - Never calls `shutdownOutput()` on an [SSLSocket] (which throws UnsupportedOperationException).
 * - On EOF from either direction, flushes every received byte to the destination before closing.
 * - While the reverse direction is still actively delivering bytes, allows it to drain completely;
 *   once idle (or when both directions finish), closes both sockets cleanly.
 */
object StreamBridge {
    private const val BUFFER_SIZE = 16 * 1024
    private const val IDLE_DRAIN_MS = 80L
    private const val POLL_STEP_MS = 20L

    fun bridge(
        a: Socket,
        b: Socket,
        executor: ExecutorService,
        onActivity: ((fromA: Boolean) -> Unit)? = null
    ) {
        val aToBDone = CountDownLatch(1)
        val bToADone = CountDownLatch(1)
        val lastAtoBNs = AtomicLong(System.nanoTime())
        val lastBtoANs = AtomicLong(System.nanoTime())

        val pumpBtoA = Runnable {
            try {
                pump(b, a, lastBtoANs) { onActivity?.invoke(false) }
            } finally {
                bToADone.countDown()
            }
        }
        val pumpAtoB = Runnable {
            try {
                pump(a, b, lastAtoBNs) { onActivity?.invoke(true) }
            } finally {
                aToBDone.countDown()
            }
        }

        try {
            executor.execute(pumpBtoA)
            executor.execute(pumpAtoB)

            // Wait until at least one direction finishes
            while (aToBDone.count > 0 && bToADone.count > 0) {
                if (aToBDone.await(POLL_STEP_MS, TimeUnit.MILLISECONDS)) break
                if (bToADone.count == 0L) break
            }

            // Let the remaining direction finish draining any in-flight bytes; once it becomes idle
            // (which happens when a peer over SSLSocket waits for close_notify), close both cleanly.
            val remainingLatch = if (aToBDone.count == 0L) bToADone else aToBDone
            val remainingActivity = if (aToBDone.count == 0L) lastBtoANs else lastAtoBNs
            val usesSsl = (a is SSLSocket) || (b is SSLSocket)

            if (remainingLatch.count > 0) {
                if (!usesSsl) {
                    // Plain TCP propagated FIN via shutdownOutput(); wait for the other direction cleanly.
                    remainingLatch.await()
                } else {
                    while (remainingLatch.count > 0) {
                        if (remainingLatch.await(POLL_STEP_MS, TimeUnit.MILLISECONDS)) break
                        val idleMs = (System.nanoTime() - remainingActivity.get()) / 1_000_000L
                        if (idleMs >= IDLE_DRAIN_MS) {
                            closeBoth(a, b)
                            remainingLatch.await(1_000L, TimeUnit.MILLISECONDS)
                            break
                        }
                    }
                }
            }
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
            closeBoth(a, b)
        } catch (_: Exception) {
            closeBoth(a, b)
        } finally {
            closeBoth(a, b)
        }
    }

    private fun pump(src: Socket, dst: Socket, lastActivityNs: AtomicLong, onActivity: () -> Unit) {
        val buf = ByteArray(BUFFER_SIZE)
        try {
            val input = src.getInputStream()
            val output = dst.getOutputStream()
            while (true) {
                val n = input.read(buf)
                if (n < 0) {
                    try {
                        output.flush()
                    } catch (_: IOException) {
                    }
                    if (dst !is SSLSocket) {
                        try {
                            if (!dst.isClosed && !dst.isOutputShutdown) {
                                dst.shutdownOutput()
                            }
                        } catch (_: Exception) {
                        }
                    }
                    return
                }
                if (n > 0) {
                    lastActivityNs.set(System.nanoTime())
                    // Before the write: afterwards the reply may already have come back.
                    onActivity()
                    output.write(buf, 0, n)
                    output.flush()
                    lastActivityNs.set(System.nanoTime())
                }
            }
        } catch (_: IOException) {
            closeBoth(src, dst)
        }
    }

    private fun closeBoth(a: Socket, b: Socket) {
        closeQuietly(a)
        closeQuietly(b)
    }

    private fun closeQuietly(socket: Socket) {
        try {
            if (!socket.isClosed) socket.close()
        } catch (_: Exception) {
        }
    }
}
