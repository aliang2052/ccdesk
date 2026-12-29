package com.ccdesk.app.web

import com.ccdesk.app.tunnel.FakeMacServer
import com.ccdesk.app.tunnel.HostPort
import com.ccdesk.app.tunnel.LocalTunnelServer
import com.ccdesk.app.tunnel.PeerProfile
import com.ccdesk.app.tunnel.ProtocolCrypto
import com.ccdesk.app.tunnel.RouteSelector
import com.ccdesk.app.tunnel.TestCertUtil
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.InputStream
import java.io.OutputStream
import java.nio.charset.StandardCharsets
import java.util.Locale
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicInteger
import java.util.zip.GZIPOutputStream
import javax.net.ssl.KeyManager

class PageCacheTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    private data class CapturedReq(
        val method: String,
        val path: String,
        val headers: Map<String, String>
    )

    private data class MockReply(
        val status: Int,
        val reason: String = "OK",
        val headers: List<Pair<String, String>> = emptyList(),
        val body: ByteArray = ByteArray(0)
    )

    private class Harness(
        val mac: FakeMacServer,
        val selector: RouteSelector,
        val tunnel: LocalTunnelServer,
        val tunnelPort: Int,
        val peer: PeerProfile,
        val keyManagers: Array<KeyManager>,
        val cookie: String,
        val requests: CopyOnWriteArrayList<CapturedReq>,
        @Volatile var responder: (CapturedReq) -> MockReply
    ) : AutoCloseable {
        override fun close() {
            tunnel.stop()
            selector.shutdown()
            mac.close()
        }
    }

    private fun startHarness(
        peerId: String = "peer-1",
        initialResponder: (CapturedReq) -> MockReply = { MockReply(200) }
    ): Harness {
        val mac = FakeMacServer("TestMac-$peerId")
        val requests = CopyOnWriteArrayList<CapturedReq>()
        lateinit var harness: Harness

        mac.appStreamHandler = { sock ->
            val req = readHttpRequest(sock.inputStream)
            if (req != null) {
                requests.add(req)
                val reply = harness.responder(req)
                writeHttpReply(sock.outputStream, reply)
            }
        }
        mac.start()

        val devKp = TestCertUtil.generateEcP256KeyPair()
        val (certPem, _, cookie) = mac.provisionDevice(devKp.public)
        val chain = ProtocolCrypto.parseCertChainPem(certPem)
        val keyManagers = arrayOf<KeyManager>(
            ProtocolCrypto.createSingleIdentityKeyManager(devKp.private, chain)
        )
        val peer = PeerProfile(
            id = peerId,
            name = mac.computerName,
            keyAlias = "alias-$peerId",
            clientCertPem = certPem,
            appPort = mac.appPort,
            appFingerprint = mac.appFingerprintAk,
            lanAddresses = listOf(HostPort("127.0.0.1", mac.appPort)),
            lastGoodLan = HostPort("127.0.0.1", mac.appPort),
            relay = null,
            addedAt = System.currentTimeMillis()
        )
        val selector = RouteSelector(
            peerProvider = { peer },
            clientKeyManagersProvider = { keyManagers }
        )
        val tunnel = LocalTunnelServer(selector, preferredPort = 0)
        val tunnelPort = tunnel.start()

        harness = Harness(
            mac = mac,
            selector = selector,
            tunnel = tunnel,
            tunnelPort = tunnelPort,
            peer = peer,
            keyManagers = keyManagers,
            cookie = cookie,
            requests = requests,
            responder = initialResponder
        )
        return harness
    }

    private fun gzip(data: ByteArray): ByteArray {
        val out = ByteArrayOutputStream()
        GZIPOutputStream(out).use { it.write(data) }
        return out.toByteArray()
    }

    private fun readHttpRequest(input: InputStream): CapturedReq? {
        val headerBuf = ByteArrayOutputStream()
        var p3 = -1
        var p2 = -1
        var p1 = -1
        while (true) {
            val b = input.read()
            if (b == -1) return null
            headerBuf.write(b)
            if (p3 == '\r'.code && p2 == '\n'.code && p1 == '\r'.code && b == '\n'.code) break
            p3 = p2
            p2 = p1
            p1 = b
        }
        val lines = String(headerBuf.toByteArray(), StandardCharsets.ISO_8859_1).split("\r\n")
        val first = lines.firstOrNull()?.split(' ') ?: return null
        if (first.size < 2) return null
        val headers = LinkedHashMap<String, String>()
        for (i in 1 until lines.size) {
            val idx = lines[i].indexOf(':')
            if (idx > 0) {
                headers[lines[i].substring(0, idx).trim().lowercase(Locale.US)] =
                    lines[i].substring(idx + 1).trim()
            }
        }
        return CapturedReq(first[0], first[1], headers)
    }

    private fun writeHttpReply(out: OutputStream, reply: MockReply) {
        val sb = StringBuilder()
        sb.append("HTTP/1.1 ").append(reply.status).append(' ').append(reply.reason).append("\r\n")
        val hasContentLength = reply.headers.any { it.first.equals("Content-Length", ignoreCase = true) }
        val hasConnection = reply.headers.any { it.first.equals("Connection", ignoreCase = true) }
        for ((k, v) in reply.headers) {
            sb.append(k).append(": ").append(v).append("\r\n")
        }
        if (!hasContentLength && reply.status != 304) {
            sb.append("Content-Length: ").append(reply.body.size).append("\r\n")
        }
        if (!hasConnection) {
            sb.append("Connection: close\r\n")
        }
        sb.append("\r\n")
        out.write(sb.toString().toByteArray(StandardCharsets.US_ASCII))
        if (reply.status != 304 && reply.body.isNotEmpty()) {
            out.write(reply.body)
        }
        out.flush()
    }

    private fun allFilesUnder(dir: File): List<File> {
        if (!dir.exists()) return emptyList()
        return dir.walkTopDown().filter { it.isFile }.toList()
    }

    private fun assertNoStrippedHeaders(headers: Map<String, String>) {
        val lower = headers.keys.map { it.lowercase(Locale.US) }.toSet()
        for (forbidden in listOf(
            "content-encoding",
            "content-length",
            "transfer-encoding",
            "connection",
            "set-cookie",
            "etag"
        )) {
            assertFalse("Header '$forbidden' must be stripped", forbidden in lower)
        }
    }

    private fun headerIgnoreCase(headers: Map<String, String>, name: String): String? =
        headers.entries.firstOrNull { it.key.equals(name, ignoreCase = true) }?.value

    @Test
    fun first200GzipSavesToDisk_andSecond304UsesCacheWithMergedSecurityHeadersAndSetCookie() {
        val cacheDir = File(tempFolder.root, "page_cache")
        val cache = PageCache(cacheDir)
        val html = "<!doctype html><html><title>CCDesk</title><body>token=secret123</body></html>"
        val htmlBytes = html.toByteArray(StandardCharsets.UTF_8)
        val gzBytes = gzip(htmlBytes)

        startHarness().use { h ->
            h.responder = { req ->
                if (req.headers["if-none-match"] == "\"etag-v1\"") {
                    MockReply(
                        status = 304,
                        reason = "Not Modified",
                        headers = listOf(
                            "ETag" to "\"etag-v1\"",
                            "Cache-Control" to "private, no-cache",
                            "Set-Cookie" to "__Host-ccphone=renewed2; Path=/; Secure; HttpOnly"
                        )
                    )
                } else {
                    MockReply(
                        status = 200,
                        headers = listOf(
                            "Content-Type" to "text/html; charset=utf-8",
                            "Content-Encoding" to "gzip",
                            "ETag" to "\"etag-v1\"",
                            "Content-Security-Policy" to "frame-ancestors 'self'",
                            "X-Frame-Options" to "SAMEORIGIN",
                            "X-Content-Type-Options" to "nosniff",
                            "Referrer-Policy" to "no-referrer",
                            "Cache-Control" to "no-store",
                            "Set-Cookie" to "__Host-ccphone=renewed1; Path=/; Secure; HttpOnly"
                        ),
                        body = gzBytes
                    )
                }
            }

            val cookies1 = ArrayList<String>()
            val url = "https://127.0.0.1:${h.tunnelPort}/"
            val reqHeaders = mapOf(
                "User-Agent" to "Mozilla/5.0 CCDeskApp/0.2.0",
                "Accept" to "text/html,application/xhtml+xml"
            )

            // 1. First request -> 200 gzip, decompressed and saved to disk
            val r1 = cache.fetch(
                peerId = h.peer.id,
                method = "GET",
                rawUrl = url,
                isForMainFrame = true,
                requestHeaders = reqHeaders,
                tunnelPort = h.tunnelPort,
                appFingerprint = h.mac.appFingerprintAk,
                keyManagers = h.keyManagers,
                cookieHeader = h.cookie,
                onSetCookie = { cookies1.add(it) }
            )
            assertNotNull(r1)
            r1!!
            assertFalse(r1.fromCache)
            assertEquals("text/html", r1.mimeType)
            assertEquals("utf-8", r1.encoding)
            assertArrayEquals(htmlBytes, r1.body)
            assertEquals(listOf("__Host-ccphone=renewed1; Path=/; Secure; HttpOnly"), cookies1)
            assertNoStrippedHeaders(r1.headers)
            assertEquals("frame-ancestors 'self'", headerIgnoreCase(r1.headers, "Content-Security-Policy"))
            assertEquals("SAMEORIGIN", headerIgnoreCase(r1.headers, "X-Frame-Options"))
            assertEquals("nosniff", headerIgnoreCase(r1.headers, "X-Content-Type-Options"))
            assertEquals("no-referrer", headerIgnoreCase(r1.headers, "Referrer-Policy"))
            assertEquals("no-store", headerIgnoreCase(r1.headers, "Cache-Control"))

            // Verify forwarded headers on request 1
            assertEquals(1, h.requests.size)
            assertEquals(h.cookie, h.requests[0].headers["cookie"])
            assertEquals("Mozilla/5.0 CCDeskApp/0.2.0", h.requests[0].headers["user-agent"])
            assertEquals("text/html,application/xhtml+xml", h.requests[0].headers["accept"])
            assertEquals("gzip", h.requests[0].headers["accept-encoding"])
            assertNull(h.requests[0].headers["if-none-match"])

            // Verify atomic disk files (one .body, one .meta, zero .tmp)
            val savedFiles = allFilesUnder(cacheDir)
            assertEquals(2, savedFiles.size)
            assertTrue(savedFiles.any { it.name.endsWith(".body") })
            assertTrue(savedFiles.any { it.name.endsWith(".meta") })
            assertTrue(savedFiles.none { it.name.contains(".tmp") })

            // 2. Second request -> sends If-None-Match, gets 304, serves cached body + merged headers
            val cookies2 = ArrayList<String>()
            val r2 = cache.fetch(
                peerId = h.peer.id,
                method = "GET",
                rawUrl = url,
                isForMainFrame = true,
                requestHeaders = reqHeaders,
                tunnelPort = h.tunnelPort,
                appFingerprint = h.mac.appFingerprintAk,
                keyManagers = h.keyManagers,
                cookieHeader = h.cookie,
                onSetCookie = { cookies2.add(it) }
            )
            assertNotNull(r2)
            r2!!
            assertTrue(r2.fromCache)
            assertEquals("text/html", r2.mimeType)
            assertEquals("utf-8", r2.encoding)
            assertArrayEquals(htmlBytes, r2.body)
            assertEquals(listOf("__Host-ccphone=renewed2; Path=/; Secure; HttpOnly"), cookies2)
            assertNoStrippedHeaders(r2.headers)

            // Stored security headers preserved; Cache-Control overridden by 304 header
            assertEquals("frame-ancestors 'self'", headerIgnoreCase(r2.headers, "Content-Security-Policy"))
            assertEquals("SAMEORIGIN", headerIgnoreCase(r2.headers, "X-Frame-Options"))
            assertEquals("nosniff", headerIgnoreCase(r2.headers, "X-Content-Type-Options"))
            assertEquals("no-referrer", headerIgnoreCase(r2.headers, "Referrer-Policy"))
            assertEquals("private, no-cache", headerIgnoreCase(r2.headers, "Cache-Control"))
            assertEquals(1, r2.headers.keys.count { it.equals("Cache-Control", ignoreCase = true) })

            assertEquals(2, h.requests.size)
            assertEquals("\"etag-v1\"", h.requests[1].headers["if-none-match"])
        }
    }

    @Test
    fun contentChanged_updatesCacheAndSubsequent304ServesNewVersion() {
        val cacheDir = File(tempFolder.root, "page_cache")
        val cache = PageCache(cacheDir)
        var currentEtag = "\"v1\""
        var currentBody = "console.log('v1');".toByteArray(StandardCharsets.UTF_8)

        startHarness().use { h ->
            h.responder = { req ->
                if (req.headers["if-none-match"] == currentEtag) {
                    MockReply(304, "Not Modified", headers = listOf("ETag" to currentEtag))
                } else {
                    MockReply(
                        200,
                        headers = listOf(
                            "Content-Type" to "text/javascript",
                            "ETag" to currentEtag,
                            "X-Content-Type-Options" to "nosniff"
                        ),
                        body = currentBody
                    )
                }
            }

            val url = "https://127.0.0.1:${h.tunnelPort}/vendor/xterm.js"
            val r1 = cache.fetch(
                h.peer.id, "GET", url, false, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )!!
            assertFalse(r1.fromCache)
            assertEquals("console.log('v1');", String(r1.body, StandardCharsets.UTF_8))

            // Server updates file
            currentEtag = "\"v2\""
            currentBody = "console.log('v2-updated');".toByteArray(StandardCharsets.UTF_8)

            val r2 = cache.fetch(
                h.peer.id, "GET", url, false, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )!!
            assertFalse(r2.fromCache)
            assertEquals("console.log('v2-updated');", String(r2.body, StandardCharsets.UTF_8))
            assertEquals("\"v1\"", h.requests[1].headers["if-none-match"])

            // Next fetch sends new ETag and hits 304 cache
            val r3 = cache.fetch(
                h.peer.id, "GET", url, false, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )!!
            assertTrue(r3.fromCache)
            assertEquals("console.log('v2-updated');", String(r3.body, StandardCharsets.UTF_8))
            assertEquals("\"v2\"", h.requests[2].headers["if-none-match"])
        }
    }

    @Test
    fun corruptedOrMissingCachedBody_triggersRetryWithoutIfNoneMatchAndHealsCache() {
        val cacheDir = File(tempFolder.root, "page_cache")
        val cache = PageCache(cacheDir)
        val bodyBytes = "<html>healthy-body</html>".toByteArray(StandardCharsets.UTF_8)

        startHarness().use { h ->
            h.responder = { req ->
                if (req.headers["if-none-match"] == "\"etag-ok\"") {
                    MockReply(304, "Not Modified", headers = listOf("ETag" to "\"etag-ok\""))
                } else {
                    MockReply(
                        200,
                        headers = listOf(
                            "Content-Type" to "text/html; charset=utf-8",
                            "ETag" to "\"etag-ok\"",
                            "X-Frame-Options" to "SAMEORIGIN"
                        ),
                        body = bodyBytes
                    )
                }
            }

            val url = "https://127.0.0.1:${h.tunnelPort}/"
            val r1 = cache.fetch(
                h.peer.id, "GET", url, true, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )!!
            assertFalse(r1.fromCache)

            // 1. Corrupt the .body file on disk
            val bodyFile = allFilesUnder(cacheDir).single { it.name.endsWith(".body") }
            bodyFile.writeBytes("<html>TAMPERED!</html>".toByteArray(StandardCharsets.UTF_8))

            val r2 = cache.fetch(
                h.peer.id, "GET", url, true, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )!!
            assertFalse(r2.fromCache)
            assertArrayEquals(bodyBytes, r2.body)
            // Request 1: initial 200; Request 2: 304 (detected corrupt); Request 3: retry without If-None-Match -> 200
            assertEquals(3, h.requests.size)
            assertEquals("\"etag-ok\"", h.requests[1].headers["if-none-match"])
            assertNull(h.requests[2].headers["if-none-match"])

            // 2. Delete the .body file completely while keeping .meta
            val bodyFile2 = allFilesUnder(cacheDir).single { it.name.endsWith(".body") }
            assertTrue(bodyFile2.delete())

            val r3 = cache.fetch(
                h.peer.id, "GET", url, true, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )!!
            assertFalse(r3.fromCache)
            assertArrayEquals(bodyBytes, r3.body)
            assertEquals(5, h.requests.size)
            assertEquals("\"etag-ok\"", h.requests[3].headers["if-none-match"])
            assertNull(h.requests[4].headers["if-none-match"])

            // 3. Subsequent request hits repaired 304 cache cleanly
            val r4 = cache.fetch(
                h.peer.id, "GET", url, true, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )!!
            assertTrue(r4.fromCache)
            assertArrayEquals(bodyBytes, r4.body)
            assertEquals(6, h.requests.size)
        }
    }

    @Test
    fun status403And401_returnNullAndDeleteOnlyThatPeersCache() {
        val cacheDir = File(tempFolder.root, "page_cache")
        val cache = PageCache(cacheDir)
        val body = "<html>ok</html>".toByteArray(StandardCharsets.UTF_8)

        startHarness(peerId = "peer-A").use { hA ->
            startHarness(peerId = "peer-B").use { hB ->
                val reply200: (CapturedReq) -> MockReply = {
                    MockReply(200, headers = listOf("Content-Type" to "text/html", "ETag" to "\"e1\""), body = body)
                }
                hA.responder = reply200
                hB.responder = reply200

                val urlA = "https://127.0.0.1:${hA.tunnelPort}/"
                val urlB = "https://127.0.0.1:${hB.tunnelPort}/"

                assertNotNull(
                    cache.fetch(hA.peer.id, "GET", urlA, true, emptyMap(), hA.tunnelPort, hA.mac.appFingerprintAk, hA.keyManagers, hA.cookie)
                )
                assertNotNull(
                    cache.fetch(hB.peer.id, "GET", urlB, true, emptyMap(), hB.tunnelPort, hB.mac.appFingerprintAk, hB.keyManagers, hB.cookie)
                )
                assertEquals(4, allFilesUnder(cacheDir).size)

                // Peer A gets 403 -> returns null and deletes Peer A's cache, keeping Peer B's
                hA.responder = { MockReply(403, "Forbidden", body = "forbidden".toByteArray()) }
                val res403 = cache.fetch(
                    hA.peer.id, "GET", urlA, true, emptyMap(),
                    hA.tunnelPort, hA.mac.appFingerprintAk, hA.keyManagers, hA.cookie
                )
                assertNull(res403)
                assertEquals(2, allFilesUnder(cacheDir).size)

                // Peer B gets 401 -> returns null and deletes Peer B's cache
                hB.responder = { MockReply(401, "Unauthorized") }
                val res401 = cache.fetch(
                    hB.peer.id, "GET", urlB, true, emptyMap(),
                    hB.tunnelPort, hB.mac.appFingerprintAk, hB.keyManagers, hB.cookie
                )
                assertNull(res401)
                assertEquals(0, allFilesUnder(cacheDir).size)
            }
        }
    }

    @Test
    fun switchingPeer_isolatesCachePerPeerId_andClearAllRemovesEverything() {
        val cacheDir = File(tempFolder.root, "page_cache")
        val cache = PageCache(cacheDir)

        startHarness(peerId = "peer-mac-1").use { h1 ->
            startHarness(peerId = "peer-mac-2").use { h2 ->
                val body1 = "<html>MAC_1_TOKEN</html>".toByteArray(StandardCharsets.UTF_8)
                val body2 = "<html>MAC_2_TOKEN</html>".toByteArray(StandardCharsets.UTF_8)

                h1.responder = { req ->
                    if (req.headers["if-none-match"] == "\"shared-etag\"") {
                        MockReply(304, "Not Modified")
                    } else {
                        MockReply(200, headers = listOf("Content-Type" to "text/html", "ETag" to "\"shared-etag\""), body = body1)
                    }
                }
                h2.responder = { req ->
                    if (req.headers["if-none-match"] == "\"shared-etag\"") {
                        MockReply(304, "Not Modified")
                    } else {
                        MockReply(200, headers = listOf("Content-Type" to "text/html", "ETag" to "\"shared-etag\""), body = body2)
                    }
                }

                val url1 = "https://127.0.0.1:${h1.tunnelPort}/"
                val url2 = "https://127.0.0.1:${h2.tunnelPort}/"

                val r1 = cache.fetch(
                    h1.peer.id, "GET", url1, true, emptyMap(),
                    h1.tunnelPort, h1.mac.appFingerprintAk, h1.keyManagers, h1.cookie
                )!!
                assertEquals("<html>MAC_1_TOKEN</html>", String(r1.body, StandardCharsets.UTF_8))

                // Peer 2 must NOT send Peer 1's ETag and must NOT read Peer 1's body
                val r2 = cache.fetch(
                    h2.peer.id, "GET", url2, true, emptyMap(),
                    h2.tunnelPort, h2.mac.appFingerprintAk, h2.keyManagers, h2.cookie
                )!!
                assertFalse(r2.fromCache)
                assertNull(h2.requests[0].headers["if-none-match"])
                assertEquals("<html>MAC_2_TOKEN</html>", String(r2.body, StandardCharsets.UTF_8))

                // Re-fetching each peer hits its own 304 cache
                val r1Cached = cache.fetch(
                    h1.peer.id, "GET", url1, true, emptyMap(),
                    h1.tunnelPort, h1.mac.appFingerprintAk, h1.keyManagers, h1.cookie
                )!!
                assertTrue(r1Cached.fromCache)
                assertEquals("<html>MAC_1_TOKEN</html>", String(r1Cached.body, StandardCharsets.UTF_8))

                val r2Cached = cache.fetch(
                    h2.peer.id, "GET", url2, true, emptyMap(),
                    h2.tunnelPort, h2.mac.appFingerprintAk, h2.keyManagers, h2.cookie
                )!!
                assertTrue(r2Cached.fromCache)
                assertEquals("<html>MAC_2_TOKEN</html>", String(r2Cached.body, StandardCharsets.UTF_8))

                cache.clearAll()
                assertEquals(0, allFilesUnder(cacheDir).size)
                assertFalse(cacheDir.exists())
            }
        }
    }

    @Test
    fun ineligibleRequests_returnNullWithoutHittingNetwork_andAllVendorPathsAllowed() {
        val cacheDir = File(tempFolder.root, "page_cache")
        val cache = PageCache(cacheDir)

        startHarness().use { h ->
            h.responder = { req ->
                MockReply(
                    200,
                    headers = listOf("Content-Type" to "text/plain", "ETag" to "\"e-${req.path}\""),
                    body = req.path.toByteArray(StandardCharsets.UTF_8)
                )
            }
            val port = h.tunnelPort

            // Non-whitelisted paths
            val badUrls = listOf(
                "https://127.0.0.1:$port/api/list",
                "https://127.0.0.1:$port/vendor/other.js",
                "https://127.0.0.1:$port/vendor/xterm.js.map",
                "https://127.0.0.1:$port/vendor/..%2Fxterm.js",
                "https://127.0.0.1:$port/pair",
                "https://127.0.0.1:$port/file/abc",
                // Query parameters
                "https://127.0.0.1:$port/?a=1",
                "https://127.0.0.1:$port/?",
                "https://127.0.0.1:$port/vendor/xterm.js?v=1",
                // Wrong origin / scheme / port / host / userinfo
                "http://127.0.0.1:$port/",
                "https://127.0.0.1:${port + 1}/",
                "https://127.0.0.1/",
                "https://localhost:$port/",
                "https://evil.example:$port/",
                "https://127.0.0.1.evil.example:$port/",
                "https://user@127.0.0.1:$port/"
            )
            for (badUrl in badUrls) {
                assertNull(
                    "Expected null for url=$badUrl",
                    cache.fetch(
                        h.peer.id, "GET", badUrl, true, emptyMap(),
                        port, h.mac.appFingerprintAk, h.keyManagers, h.cookie
                    )
                )
            }

            // Non-GET methods
            for (method in listOf("POST", "HEAD", "PUT", "DELETE", "OPTIONS")) {
                assertNull(
                    "Expected null for method=$method",
                    cache.fetch(
                        h.peer.id, method, "https://127.0.0.1:$port/", true, emptyMap(),
                        port, h.mac.appFingerprintAk, h.keyManagers, h.cookie
                    )
                )
            }

            // Range requests (any casing)
            assertNull(
                cache.fetch(
                    h.peer.id, "GET", "https://127.0.0.1:$port/vendor/xterm.js", false,
                    mapOf("Range" to "bytes=0-100"),
                    port, h.mac.appFingerprintAk, h.keyManagers, h.cookie
                )
            )
            assertNull(
                cache.fetch(
                    h.peer.id, "GET", "https://127.0.0.1:$port/", true,
                    mapOf("range" to "bytes=0-10"),
                    port, h.mac.appFingerprintAk, h.keyManagers, h.cookie
                )
            )

            // "/" as subframe must return null
            assertNull(
                cache.fetch(
                    h.peer.id, "GET", "https://127.0.0.1:$port/", false, emptyMap(),
                    port, h.mac.appFingerprintAk, h.keyManagers, h.cookie
                )
            )

            // None of the rejected requests should have touched the network
            assertEquals(0, h.requests.size)

            // All four /vendor/* paths are allowed as subresources
            val vendorPaths = listOf(
                "/vendor/xterm.js",
                "/vendor/xterm.css",
                "/vendor/addon-fit.js",
                "/vendor/addon-unicode11.js"
            )
            for (vp in vendorPaths) {
                val res = cache.fetch(
                    h.peer.id, "GET", "https://127.0.0.1:$port$vp", false, emptyMap(),
                    port, h.mac.appFingerprintAk, h.keyManagers, h.cookie
                )
                assertNotNull("Expected cached response for $vp", res)
                assertEquals(vp, String(res!!.body, StandardCharsets.UTF_8))
            }
            assertEquals(4, h.requests.size)
        }
    }

    @Test
    fun responseWithoutEtag_isReturnedButNotSavedToDisk() {
        val cacheDir = File(tempFolder.root, "page_cache")
        val cache = PageCache(cacheDir)
        val body = "<html>no-etag</html>".toByteArray(StandardCharsets.UTF_8)

        startHarness().use { h ->
            h.responder = {
                MockReply(
                    200,
                    headers = listOf(
                        "Content-Type" to "text/html; charset=utf-8",
                        "X-Content-Type-Options" to "nosniff"
                    ),
                    body = body
                )
            }
            val url = "https://127.0.0.1:${h.tunnelPort}/"
            val r1 = cache.fetch(
                h.peer.id, "GET", url, true, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )
            assertNotNull(r1)
            assertFalse(r1!!.fromCache)
            assertArrayEquals(body, r1.body)
            assertEquals(0, allFilesUnder(cacheDir).size)

            val r2 = cache.fetch(
                h.peer.id, "GET", url, true, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )
            assertNotNull(r2)
            assertNull(h.requests[1].headers["if-none-match"])
            assertEquals(0, allFilesUnder(cacheDir).size)
        }
    }

    @Test
    fun bodyExceeding4MB_plainAndGzipped_isNotSavedAndReturnsNull() {
        val cacheDir = File(tempFolder.root, "page_cache")
        val cache = PageCache(cacheDir)
        val oversized = ByteArray(PageCache.MAX_BODY_BYTES + 1) { 'A'.code.toByte() }
        val oversizedGz = gzip(oversized) // highly compressible: tiny over wire, >4MB after gunzip

        startHarness().use { h ->
            val url = "https://127.0.0.1:${h.tunnelPort}/vendor/xterm.js"

            // 1. Plain body > 4MB
            h.responder = {
                MockReply(
                    200,
                    headers = listOf("Content-Type" to "text/javascript", "ETag" to "\"big-plain\""),
                    body = oversized
                )
            }
            val rPlain = cache.fetch(
                h.peer.id, "GET", url, false, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )
            assertNull(rPlain)
            assertEquals(0, allFilesUnder(cacheDir).size)

            // 2. Gzipped body expanding > 4MB
            h.responder = {
                MockReply(
                    200,
                    headers = listOf(
                        "Content-Type" to "text/javascript",
                        "Content-Encoding" to "gzip",
                        "ETag" to "\"big-gzip\""
                    ),
                    body = oversizedGz
                )
            }
            val rGzip = cache.fetch(
                h.peer.id, "GET", url, false, emptyMap(),
                h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
            )
            assertNull(rGzip)
            assertEquals(0, allFilesUnder(cacheDir).size)
        }
    }

    @Test
    fun redirects_serverErrors_andWrongFingerprint_returnNull() {
        val cacheDir = File(tempFolder.root, "page_cache")
        val cache = PageCache(cacheDir)

        startHarness().use { h ->
            val url = "https://127.0.0.1:${h.tunnelPort}/"
            val redirectHits = AtomicInteger(0)

            // 302 redirect must NOT be followed
            h.responder = {
                redirectHits.incrementAndGet()
                MockReply(
                    302,
                    "Found",
                    headers = listOf("Location" to "https://127.0.0.1:${h.tunnelPort}/vendor/xterm.js")
                )
            }
            assertNull(
                cache.fetch(
                    h.peer.id, "GET", url, true, emptyMap(),
                    h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
                )
            )
            assertEquals(1, redirectHits.get())

            // 500 server error returns null
            h.responder = { MockReply(500, "Internal Server Error", body = "boom".toByteArray()) }
            assertNull(
                cache.fetch(
                    h.peer.id, "GET", url, true, emptyMap(),
                    h.tunnelPort, h.mac.appFingerprintAk, h.keyManagers, h.cookie
                )
            )

            // Wrong SPKI fingerprint is rejected and returns null
            h.responder = {
                MockReply(
                    200,
                    headers = listOf("Content-Type" to "text/html", "ETag" to "\"e1\""),
                    body = "<html>secret</html>".toByteArray()
                )
            }
            val wrongAk = ProtocolCrypto.base64UrlEncode(ByteArray(32) { 0x42 })
            assertNull(
                cache.fetch(
                    h.peer.id, "GET", url, true, emptyMap(),
                    h.tunnelPort, wrongAk, h.keyManagers, h.cookie
                )
            )
            assertEquals(0, allFilesUnder(cacheDir).size)
        }
    }
}
