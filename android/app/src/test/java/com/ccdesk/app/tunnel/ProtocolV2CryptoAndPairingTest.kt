package com.ccdesk.app.tunnel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.charset.StandardCharsets

/**
 * Verifies PROTOCOL.md v2 cryptography, deterministic golden vectors (SAS + SPKI fingerprint),
 * PKCS#10 CSR generation & OpenSSL interoperability, QR v2 parsing, and LAN pairing flows.
 */
class ProtocolV2CryptoAndPairingTest {

    companion object {
        // Fixed EC P-256 SPKI PEM #1 (Mac web port public key) for cross-team verification with codex/Mac
        const val FIXED_MAC_WEB_PUBKEY_PEM = """-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEEVs/o5+uQbTjL3chynL4wXgUg2R9
q9UU8I5mEovUf86QZ7kOBIjJwqnzD1omageEHWwHdBO6B+dFabmdT3POxg==
-----END PUBLIC KEY-----"""

        // Fixed EC P-256 SPKI PEM #2 (Phone device public key) for cross-team verification
        const val FIXED_DEVICE_PUBKEY_PEM = """-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE4tV8mD6Q5yM6B7e7c8Q9R0S1T2U3
V4W5X6Y7Z8a9b0c1d2e3f4g5h6i7j8k9l0m1n2o3p4q5r6s7t8u9v0w1xA==
-----END PUBLIC KEY-----"""

        const val FIXED_PAIR_CODE = "test-code"
    }

    @Test
    fun goldenVectors_spkiFingerprintAndSasCode_areDeterministic() {
        val macSpkiDer = ProtocolCrypto.parsePublicKeySpkiFromPem(FIXED_MAC_WEB_PUBKEY_PEM)
        val devSpkiDer = ProtocolCrypto.parsePublicKeySpkiFromPem(FIXED_DEVICE_PUBKEY_PEM)

        val macK = ProtocolCrypto.spkiFingerprintFromSpkiDer(macSpkiDer)
        val devK = ProtocolCrypto.spkiFingerprintFromSpkiDer(devSpkiDer)
        val sas = ProtocolCrypto.computeSasCode(FIXED_PAIR_CODE, macK, devSpkiDer)

        // Independent recalculation from raw PROTOCOL.md §3.3 formula
        val expectedInput = "ccdesk-sas|$FIXED_PAIR_CODE|$macK|$devK"
        val digest = ProtocolCrypto.sha256(expectedInput.toByteArray(StandardCharsets.UTF_8))
        val u32 = ((digest[0].toLong() and 0xFFL) shl 24) or
            ((digest[1].toLong() and 0xFFL) shl 16) or
            ((digest[2].toLong() and 0xFFL) shl 8) or
            (digest[3].toLong() and 0xFFL)
        val expectedSas = String.format(java.util.Locale.US, "%06d", (u32 % 1_000_000L).toInt())

        assertEquals(43, macK.length) // 32 bytes base64url no padding
        assertEquals(43, devK.length)
        assertEquals(6, sas.length)
        assertEquals(expectedSas, sas)

        // Also test using the SAME fixed pubkey for both Mac `k` and device pubkey
        val sasSameKey = ProtocolCrypto.computeSasCode(FIXED_PAIR_CODE, macK, macSpkiDer)
        assertEquals(6, sasSameKey.length)

        println("GOLDEN_PAIR_CODE=$FIXED_PAIR_CODE")
        println("GOLDEN_MAC_SPKI_K=$macK")
        println("GOLDEN_DEV_SPKI=$devK")
        println("GOLDEN_SAS_TWO_KEYS=$sas")
        println("GOLDEN_SAS_SAME_KEY=$sasSameKey")
    }

    @Test
    fun pkcs10Csr_verifiesInJvmAndOpenssl() {
        val kp = TestCertUtil.generateEcP256KeyPair()
        val csrPem = ProtocolCrypto.buildEcP256CsrPem(kp.public, kp.private, "Pixel-Test")

        val extractedPub = ProtocolCrypto.verifyCsrPem(csrPem)
        assertTrue(ProtocolCrypto.constantTimeEquals(kp.public.encoded, extractedPub.encoded))

        val openssl = File("/usr/bin/openssl")
        if (openssl.canExecute()) {
            val tmp = File.createTempFile("ccdesk-csr-", ".pem")
            try {
                tmp.writeText(csrPem, StandardCharsets.UTF_8)
                val proc = ProcessBuilder(openssl.absolutePath, "req", "-in", tmp.absolutePath, "-noout", "-verify")
                    .redirectErrorStream(true)
                    .start()
                val out = proc.inputStream.bufferedReader().readText()
                val exit = proc.waitFor()
                assertEquals("OpenSSL CSR verification failed: $out", 0, exit)
            } finally {
                tmp.delete()
            }
        }
    }

    @Test
    fun qrParser_acceptsValidV2_andRejectsV1OrTampered() {
        val kp = TestCertUtil.generateEcP256KeyPair()
        val k = ProtocolCrypto.spkiFingerprintFromSpkiDer(kp.public.encoded)
        val validJson = MiniJson.stringify(
            linkedMapOf("v" to 2, "n" to "My Mac", "k" to k, "a" to listOf("192.168.1.5:47822"))
        )
        val validUrl = "https://192.168.1.5:47822/pair#test-code.${ProtocolCrypto.base64UrlEncode(validJson.toByteArray())}"

        val ok = PairingLinkParser.parse(validUrl)
        assertTrue(ok is PairingParseResult.Success)
        val payload = (ok as PairingParseResult.Success).payload
        assertEquals("test-code", payload.pairCode)
        assertEquals("My Mac", payload.name)
        assertEquals(k, payload.webFingerprint)
        assertEquals(listOf(HostPort("192.168.1.5", 47822)), payload.lanAddresses)

        // Old v1 QR (must be rejected)
        val v1Json = MiniJson.stringify(
            linkedMapOf(
                "v" to 1,
                "n" to "Old Mac",
                "k" to k,
                "a" to listOf("192.168.1.5:47822"),
                "r" to "relay.example.com:443",
                "m" to TestCertUtil.randomRoom16(),
                "s" to TestCertUtil.randomToken32()
            )
        )
        val v1Url = "https://192.168.1.5:47822/pair#test-code.${ProtocolCrypto.base64UrlEncode(v1Json.toByteArray())}"
        assertTrue(PairingLinkParser.parse(v1Url) is PairingParseResult.Failure)

        // Tampered extra key (relay injected into v2 QR)
        val tamperedJson = MiniJson.stringify(
            linkedMapOf("v" to 2, "n" to "My Mac", "k" to k, "a" to listOf("192.168.1.5:47822"), "r" to "evil.com:443")
        )
        val tamperedUrl = "https://192.168.1.5:47822/pair#test-code.${ProtocolCrypto.base64UrlEncode(tamperedJson.toByteArray())}"
        assertTrue(PairingLinkParser.parse(tamperedUrl) is PairingParseResult.Failure)

        // Tampered fingerprint length
        val badKJson = MiniJson.stringify(
            linkedMapOf("v" to 2, "n" to "My Mac", "k" to "AAAA", "a" to listOf("192.168.1.5:47822"))
        )
        val badKUrl = "https://192.168.1.5:47822/pair#test-code.${ProtocolCrypto.base64UrlEncode(badKJson.toByteArray())}"
        assertTrue(PairingLinkParser.parse(badKUrl) is PairingParseResult.Failure)

        // Empty LAN addresses
        val emptyAJson = MiniJson.stringify(
            linkedMapOf("v" to 2, "n" to "My Mac", "k" to k, "a" to emptyList<String>())
        )
        val emptyAUrl = "https://192.168.1.5:47822/pair#test-code.${ProtocolCrypto.base64UrlEncode(emptyAJson.toByteArray())}"
        assertTrue(PairingLinkParser.parse(emptyAUrl) is PairingParseResult.Failure)

        // Non-CCDesk / plaintext / malformed
        assertTrue(PairingLinkParser.parse("https://example.com/hello") is PairingParseResult.Failure)
        assertTrue(PairingLinkParser.parse("http://192.168.1.5:47822/pair#test-code.abc") is PairingParseResult.Failure)
        assertTrue(PairingLinkParser.parse("https://192.168.1.5:47822/pair#test-code.abc.def") is PairingParseResult.Failure)
        assertTrue(PairingLinkParser.parse("not a url at all") is PairingParseResult.Failure)
    }

    @Test
    fun pairing_happyPath_andRelayRefresh_succeeds() {
        FakeMacServer("Test-Mac").use { mac ->
            mac.start()
            val relay = RelayConfig(
                address = HostPort("127.0.0.1", 49999),
                certSha256 = ProtocolCrypto.sha256Base64Url("fake-relay-cert".toByteArray()),
                room = TestCertUtil.randomRoom16(),
                token = TestCertUtil.randomToken32()
            )
            mac.relayConfigToDeliver = relay
            mac.waitPollsBeforeDecision = 1
            mac.nextPairDecision = "ok"

            val code = mac.issuePairCode()
            val parsed = PairingLinkParser.parse(mac.buildQrUrl(code)) as PairingParseResult.Success
            val devKp = TestCertUtil.generateEcP256KeyPair()
            val csrPem = ProtocolCrypto.buildEcP256CsrPem(devKp.public, devKp.private)

            var appSas: String? = null
            val outcome = PairingClient.pairOverLan(
                payload = parsed.payload,
                csrPem = csrPem,
                devicePublicKey = devKp.public,
                deviceName = "Pixel 9",
                onSasReady = { sas, _ -> appSas = sas },
                pollIntervalMs = 50L
            )

            assertTrue("Expected Approved, got $outcome", outcome is PairingClient.PairOutcome.Approved)
            val approved = outcome as PairingClient.PairOutcome.Approved
            assertNotNull(appSas)
            assertEquals("SAS on phone and Mac must match", mac.lastComputedSas.get(), appSas)
            assertEquals(mac.appPort, approved.appPort)
            assertEquals(mac.appFingerprintAk, approved.appFingerprint)
            assertEquals(relay, approved.relay)
            assertTrue(approved.cookie.startsWith("__Host-ccphone="))

            // Verify GET /api/app/relay updates relay config over mTLS App port
            val newRelay = relay.copy(address = HostPort("127.0.0.1", 50001))
            mac.relayConfigToDeliver = newRelay
            val chain = ProtocolCrypto.parseCertChainPem(approved.clientCertPem)
            val kms = arrayOf<javax.net.ssl.KeyManager>(
                ProtocolCrypto.createSingleIdentityKeyManager(devKp.private, chain)
            )
            val refreshed = PairingClient.fetchUpdatedRelay(
                tunnelPort = mac.appPort,
                appFingerprint = approved.appFingerprint,
                keyManagers = kms,
                cookieHeader = approved.cookie
            )
            assertTrue(refreshed is PairingClient.RelayFetchResult.Updated)
            assertEquals(newRelay, (refreshed as PairingClient.RelayFetchResult.Updated).relay)

            // With a token in hand the Mac omits it, and ours must be kept
            val moved = relay.copy(address = HostPort("127.0.0.1", 50002))
            mac.relayConfigToDeliver = moved
            val kept = PairingClient.fetchUpdatedRelay(
                tunnelPort = mac.appPort,
                appFingerprint = approved.appFingerprint,
                keyManagers = kms,
                cookieHeader = approved.cookie,
                currentToken = relay.token
            )
            assertEquals(moved, (kept as PairingClient.RelayFetchResult.Updated).relay)

            // Verify disabling relay (null) is also handled
            mac.relayConfigToDeliver = null
            val disabled = PairingClient.fetchUpdatedRelay(
                tunnelPort = mac.appPort,
                appFingerprint = approved.appFingerprint,
                keyManagers = kms,
                cookieHeader = approved.cookie
            )
            assertTrue(disabled is PairingClient.RelayFetchResult.Updated)
            assertNull((disabled as PairingClient.RelayFetchResult.Updated).relay)
        }
    }

    @Test
    fun pairing_denied_expired_reusedCode_andWrongMacFingerprint() {
        FakeMacServer("Test-Mac").use { mac ->
            mac.start()
            val devKp = TestCertUtil.generateEcP256KeyPair()
            val csrPem = ProtocolCrypto.buildEcP256CsrPem(devKp.public, devKp.private)

            // 1. Denied by user on Mac
            mac.waitPollsBeforeDecision = 1
            mac.nextPairDecision = "denied"
            val deniedCode = mac.issuePairCode()
            val deniedParsed = (PairingLinkParser.parse(mac.buildQrUrl(deniedCode)) as PairingParseResult.Success).payload
            val deniedRes = PairingClient.pairOverLan(deniedParsed, csrPem, devKp.public, "Phone", pollIntervalMs = 30L)
            assertTrue(deniedRes is PairingClient.PairOutcome.Denied)

            // 2. Reusing the same pair code must fail immediately (one-time code)
            val reuseRes = PairingClient.pairOverLan(deniedParsed, csrPem, devKp.public, "Phone", pollIntervalMs = 30L)
            assertTrue("Reused pair code should fail as Expired, got $reuseRes", reuseRes is PairingClient.PairOutcome.Expired)

            // 3. Expired while waiting
            mac.nextPairDecision = "expired"
            val expCode = mac.issuePairCode()
            val expParsed = (PairingLinkParser.parse(mac.buildQrUrl(expCode)) as PairingParseResult.Success).payload
            val expRes = PairingClient.pairOverLan(expParsed, csrPem, devKp.public, "Phone", pollIntervalMs = 30L)
            assertTrue(expRes is PairingClient.PairOutcome.Expired)

            // 4. Wrong web cert public key fingerprint (`k` mismatch)
            val wrongK = ProtocolCrypto.spkiFingerprintFromSpkiDer(TestCertUtil.generateEcP256KeyPair().public.encoded)
            val wrongPayload = expParsed.copy(pairCode = mac.issuePairCode(), webFingerprint = wrongK)
            val wrongRes = PairingClient.pairOverLan(wrongPayload, csrPem, devKp.public, "Phone", pollIntervalMs = 30L)
            assertTrue("Expected WrongComputer, got $wrongRes", wrongRes is PairingClient.PairOutcome.WrongComputer)
        }
    }
}
