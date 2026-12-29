package com.ccdesk.app.tunnel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.charset.StandardCharsets
import java.security.Signature
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.KeyManager

/**
 * Unit tests for VERIFY.md App verification protocol:
 * 1. Signing string format & SHA256withECDSA DER signature verification
 * 2. Strict `ccdesk://verify` source/origin/state checks
 * 3. JSON escaping for `window.ccVerified(...)` JS callbacks
 * 4. Single-flight deduplication (repeated triggers only open one prompt)
 * 5. End-to-end `/api/app/verify` enroll & verify over LocalTunnelServer + mTLS + SPKI pin + Cookie
 */
class VerifyProtocolAndClientTest {

    @Test
    fun signingStrings_matchExactProtocolFormat_andVerifyWithEcdsaDer() {
        val deviceId = "dev_abc123"
        val nonce = TestCertUtil.randomToken32()

        val enrollInput = VerifyProtocol.enrollSigningInput(deviceId, nonce)
        val verifyInput = VerifyProtocol.verifySigningInput(deviceId, nonce)

        assertEquals("ccdesk-enroll|$deviceId|$nonce", enrollInput)
        assertEquals("ccdesk-verify|$deviceId|$nonce", verifyInput)

        val kp = TestCertUtil.generateEcP256KeyPair()
        val enrollSig = VerifyClient.signUtf8(kp.private, enrollInput)
        val verifySig = VerifyClient.signUtf8(kp.private, verifyInput)

        // ASN.1 DER ECDSA signatures start with SEQUENCE tag 0x30
        assertEquals(0x30.toByte(), enrollSig[0])
        assertEquals(0x30.toByte(), verifySig[0])

        val verifier = Signature.getInstance("SHA256withECDSA")
        verifier.initVerify(kp.public)
        verifier.update("ccdesk-enroll|$deviceId|$nonce".toByteArray(StandardCharsets.UTF_8))
        assertTrue(verifier.verify(enrollSig))

        verifier.initVerify(kp.public)
        verifier.update("ccdesk-verify|$deviceId|$nonce".toByteArray(StandardCharsets.UTF_8))
        assertTrue(verifier.verify(verifySig))

        // Cross-purpose replay (enroll signature submitted as verify) must fail
        verifier.initVerify(kp.public)
        verifier.update("ccdesk-verify|$deviceId|$nonce".toByteArray(StandardCharsets.UTF_8))
        assertFalse(verifier.verify(enrollSig))
    }

    @Test
    fun triggerSourceValidation_enforcesMainWebViewMainFrameOriginForegroundAndUnlocked() {
        val tunnelPort = 47901
        val goodPage = "https://127.0.0.1:$tunnelPort/"

        // Valid triggers
        assertTrue(
            VerifyProtocol.shouldAcceptVerifyTrigger(
                targetUrl = "ccdesk://verify",
                isMainWebView = true,
                isForMainFrame = true,
                currentPageUrl = goodPage,
                allowedTunnelPort = tunnelPort,
                isForeground = true,
                isAppLocked = false
            )
        )
        assertTrue(
            VerifyProtocol.shouldAcceptVerifyTrigger(
                targetUrl = "CCDESK://VERIFY/",
                isMainWebView = true,
                isForMainFrame = true,
                currentPageUrl = "https://127.0.0.1:$tunnelPort/chat?tab=1",
                allowedTunnelPort = tunnelPort,
                isForeground = true,
                isAppLocked = false
            )
        )

        // Must reject preview window
        assertFalse(
            VerifyProtocol.shouldAcceptVerifyTrigger(
                targetUrl = "ccdesk://verify",
                isMainWebView = false,
                isForMainFrame = true,
                currentPageUrl = goodPage,
                allowedTunnelPort = tunnelPort,
                isForeground = true,
                isAppLocked = false
            )
        )

        // Must reject subframe / iframe
        assertFalse(
            VerifyProtocol.shouldAcceptVerifyTrigger(
                targetUrl = "ccdesk://verify",
                isMainWebView = true,
                isForMainFrame = false,
                currentPageUrl = goodPage,
                allowedTunnelPort = tunnelPort,
                isForeground = true,
                isAppLocked = false
            )
        )

        // Must reject background
        assertFalse(
            VerifyProtocol.shouldAcceptVerifyTrigger(
                targetUrl = "ccdesk://verify",
                isMainWebView = true,
                isForMainFrame = true,
                currentPageUrl = goodPage,
                allowedTunnelPort = tunnelPort,
                isForeground = false,
                isAppLocked = false
            )
        )

        // Must reject locked app
        assertFalse(
            VerifyProtocol.shouldAcceptVerifyTrigger(
                targetUrl = "ccdesk://verify",
                isMainWebView = true,
                isForMainFrame = true,
                currentPageUrl = goodPage,
                allowedTunnelPort = tunnelPort,
                isForeground = true,
                isAppLocked = true
            )
        )

        // Must reject wrong origins / ports / schemes / spoofed hosts
        val badPages = listOf(
            null,
            "",
            "about:blank",
            "file:///android_asset/index.html",
            "http://127.0.0.1:$tunnelPort/",
            "https://127.0.0.1:${tunnelPort + 1}/",
            "https://127.0.0.1/",
            "https://localhost:$tunnelPort/",
            "https://evil.example:$tunnelPort/",
            "https://127.0.0.1.evil.example:$tunnelPort/",
            "https://127.0.0.1@evil.example:$tunnelPort/"
        )
        for (page in badPages) {
            assertFalse(
                "Expected rejection for currentPageUrl=$page",
                VerifyProtocol.shouldAcceptVerifyTrigger(
                    targetUrl = "ccdesk://verify",
                    isMainWebView = true,
                    isForMainFrame = true,
                    currentPageUrl = page,
                    allowedTunnelPort = tunnelPort,
                    isForeground = true,
                    isAppLocked = false
                )
            )
        }

        // Must reject non-matching target URLs
        val badTargets = listOf(
            null,
            "",
            "ccdesk://other",
            "ccdesk://verify/extra",
            "ccdesk://verify?force=1",
            "ccdesk://verify#frag",
            "ccdesk://user@verify",
            "ccdesk://verify:443",
            "https://127.0.0.1:$tunnelPort/verify",
            "javascript:window.ccVerified(true)"
        )
        for (target in badTargets) {
            assertFalse(
                "Expected rejection for targetUrl=$target",
                VerifyProtocol.shouldAcceptVerifyTrigger(
                    targetUrl = target,
                    isMainWebView = true,
                    isForMainFrame = true,
                    currentPageUrl = goodPage,
                    allowedTunnelPort = tunnelPort,
                    isForeground = true,
                    isAppLocked = false
                )
            )
        }
    }

    @Test
    fun callbackJsAndJsonEscaping_handlesChineseAndDangerousCharactersSafely() {
        assertEquals(
            "window.ccVerified&&window.ccVerified(true)",
            VerifyProtocol.buildVerifiedCallbackJs(true)
        )

        val plainReason = "请在家里的 Wi‑Fi 重新打开一次 App"
        assertEquals(
            "window.ccVerified&&window.ccVerified(false,\"$plainReason\")",
            VerifyProtocol.buildVerifiedCallbackJs(false, plainReason)
        )

        // Blank/null reason falls back to a non-empty Chinese message
        assertEquals(
            "window.ccVerified&&window.ccVerified(false,\"验证失败\")",
            VerifyProtocol.buildVerifiedCallbackJs(false, "   ")
        )

        val dangerous = "原因：\"引号\" \\ 反斜杠\n换行\r回车\t制表\u0000\u001F</script>\u2028\u2029\");alert(1);//"
        val js = VerifyProtocol.buildVerifiedCallbackJs(false, dangerous)
        val prefix = "window.ccVerified&&window.ccVerified(false,"
        assertTrue(js.startsWith(prefix))
        assertTrue(js.endsWith(")"))

        val jsonLiteral = js.substring(prefix.length, js.length - 1)
        assertFalse("Must not contain raw newline", jsonLiteral.contains('\n'))
        assertFalse("Must not contain raw CR", jsonLiteral.contains('\r'))
        assertFalse("Must not contain raw <", jsonLiteral.contains('<'))
        assertFalse("Must not contain raw >", jsonLiteral.contains('>'))
        assertFalse("Must not contain raw U+2028", jsonLiteral.contains('\u2028'))
        assertFalse("Must not contain raw U+2029", jsonLiteral.contains('\u2029'))
        assertTrue(jsonLiteral.contains("\\u003c/script\\u003e"))
        assertTrue(jsonLiteral.contains("\\u2028"))
        assertTrue(jsonLiteral.contains("\\u2029"))
        assertTrue(jsonLiteral.contains("\\u0000"))

        // Round-trip via strict RFC 8259 JSON parser must recover exact original string
        val parsed = MiniJson.parseObject("{\"msg\":$jsonLiteral}")
        assertEquals(dangerous, parsed["msg"])
    }

    @Test
    fun triggerController_deduplicatesRepeatedAndConcurrentTriggers() {
        val controller = VerifyTriggerController()
        val port = 47901
        val page = "https://127.0.0.1:$port/"

        // Invalid trigger must NOT acquire the gate
        assertFalse(
            controller.tryStart("ccdesk://verify", false, true, page, port, true, false)
        )
        assertFalse(controller.isInFlight())

        // Sequential duplicate triggers: only the first succeeds while in flight
        assertTrue(controller.tryStart("ccdesk://verify", true, true, page, port, true, false))
        assertTrue(controller.isInFlight())
        assertFalse(controller.tryStart("ccdesk://verify", true, true, page, port, true, false))
        assertFalse(controller.tryStart("ccdesk://verify", true, true, page, port, true, false))

        // After finishing, a new trigger is allowed again
        controller.finish()
        assertFalse(controller.isInFlight())

        // Concurrent burst of 8 threads: exactly ONE must win
        val threads = 8
        val pool = Executors.newFixedThreadPool(threads)
        val ready = CountDownLatch(threads)
        val start = CountDownLatch(1)
        val done = CountDownLatch(threads)
        val winners = AtomicInteger(0)

        try {
            repeat(threads) {
                pool.execute {
                    ready.countDown()
                    start.await(3, TimeUnit.SECONDS)
                    if (controller.tryStart("ccdesk://verify", true, true, page, port, true, false)) {
                        winners.incrementAndGet()
                    }
                    done.countDown()
                }
            }
            assertTrue(ready.await(3, TimeUnit.SECONDS))
            start.countDown()
            assertTrue(done.await(3, TimeUnit.SECONDS))
            assertEquals("Only one concurrent verify trigger may proceed", 1, winners.get())
        } finally {
            controller.finish()
            pool.shutdownNow()
        }
    }

    @Test
    fun verifyClient_endToEndOverLocalTunnel_enrollsAndVerifiesAndEnforcesLanRule() {
        FakeMacServer("Sniper-Mac").use { mac ->
            mac.start()
            val devKp = TestCertUtil.generateEcP256KeyPair()
            val (certPem, _, cookie) = mac.provisionDevice(devKp.public)
            val chain = ProtocolCrypto.parseCertChainPem(certPem)
            val keyManagers = arrayOf<KeyManager>(
                ProtocolCrypto.createSingleIdentityKeyManager(devKp.private, chain)
            )
            val peer = PeerProfile(
                id = "peer-1",
                name = mac.computerName,
                keyAlias = "alias-1",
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
            try {
                // Dedicated verification key (separate from device mTLS key)
                val verifyKp = TestCertUtil.generateEcP256KeyPair()

                // 1. Initial GET /api/app/verify -> not enrolled
                val st0 = VerifyClient.fetchStatus(tunnelPort, mac.appFingerprintAk, keyManagers, cookie)
                assertTrue("Expected Ok, got $st0", st0 is VerifyClient.StatusResult.Ok)
                val s0 = (st0 as VerifyClient.StatusResult.Ok).status
                assertEquals(mac.verifyDeviceId, s0.deviceId)
                assertFalse(s0.enrolled)
                assertFalse(s0.ok)

                // 2. Enroll over non-LAN must be rejected with 403
                mac.verifyTreatRequestAsLan = false
                val enrollSigBlocked = VerifyClient.signUtf8(
                    verifyKp.private,
                    VerifyProtocol.enrollSigningInput(s0.deviceId, s0.nonce)
                )
                val blocked = VerifyClient.submitEnroll(
                    tunnelPort, mac.appFingerprintAk, keyManagers, cookie,
                    verifyKp.public.encoded, enrollSigBlocked, s0.nonce
                )
                assertTrue(blocked is VerifyClient.SubmitResult.HttpError)
                assertEquals(403, (blocked as VerifyClient.SubmitResult.HttpError).statusCode)

                // 3. Enroll over LAN with fresh nonce succeeds
                mac.verifyTreatRequestAsLan = true
                val s1 = (VerifyClient.fetchStatus(tunnelPort, mac.appFingerprintAk, keyManagers, cookie)
                    as VerifyClient.StatusResult.Ok).status
                val enrollSig = VerifyClient.signUtf8(
                    verifyKp.private,
                    VerifyProtocol.enrollSigningInput(s1.deviceId, s1.nonce)
                )
                val enrollRes = VerifyClient.submitEnroll(
                    tunnelPort, mac.appFingerprintAk, keyManagers, cookie,
                    verifyKp.public.encoded, enrollSig, s1.nonce
                )
                assertTrue("Expected enroll Ok, got $enrollRes", enrollRes is VerifyClient.SubmitResult.Ok)
                assertNotNull(mac.verifyEnrolledPubKey)

                // 4. Verify with fresh nonce succeeds and returns until seconds
                val s2 = (VerifyClient.fetchStatus(tunnelPort, mac.appFingerprintAk, keyManagers, cookie)
                    as VerifyClient.StatusResult.Ok).status
                assertTrue(s2.enrolled)
                assertFalse(s2.ok)

                val verifySig = VerifyClient.signUtf8(
                    verifyKp.private,
                    VerifyProtocol.verifySigningInput(s2.deviceId, s2.nonce)
                )
                val verifyRes = VerifyClient.submitVerify(
                    tunnelPort, mac.appFingerprintAk, keyManagers, cookie,
                    verifySig, s2.nonce
                )
                assertTrue("Expected verify Ok, got $verifyRes", verifyRes is VerifyClient.SubmitResult.Ok)
                assertEquals(1800L, (verifyRes as VerifyClient.SubmitResult.Ok).untilSeconds)

                // 5. Reusing the same nonce fails
                val replayRes = VerifyClient.submitVerify(
                    tunnelPort, mac.appFingerprintAk, keyManagers, cookie,
                    verifySig, s2.nonce
                )
                assertTrue(replayRes is VerifyClient.SubmitResult.HttpError)

                // 6. Status now reports ok=true
                val s3 = (VerifyClient.fetchStatus(tunnelPort, mac.appFingerprintAk, keyManagers, cookie)
                    as VerifyClient.StatusResult.Ok).status
                assertTrue(s3.enrolled)
                assertTrue(s3.ok)
            } finally {
                tunnel.stop()
                selector.shutdown()
            }
        }
    }
}
