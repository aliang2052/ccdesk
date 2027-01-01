package com.ccdesk.app.security

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory

/**
 * Static security checks enforced as unit tests:
 * - No empty TrustManager / ALLOW_ALL / unconditional handler.proceed() / addJavascriptInterface / plaintext http:// URLs
 * - Manifest exported components (only MainActivity) and minimal permissions
 * - Release build configuration (debuggable=false, allowBackup=false, minSdk=29, R8 enabled)
 */
class StaticSecurityAuditTest {

    private fun appDir(): File {
        val cwd = File(System.getProperty("user.dir") ?: ".")
        return when {
            File(cwd, "src/main/AndroidManifest.xml").exists() -> cwd
            File(cwd, "app/src/main/AndroidManifest.xml").exists() -> File(cwd, "app")
            File(cwd, "android/app/src/main/AndroidManifest.xml").exists() -> File(cwd, "android/app")
            else -> error("Could not locate android/app directory from $cwd")
        }
    }

    private fun mainSourceFiles(): List<File> {
        val root = File(appDir(), "src/main/java")
        return root.walkTopDown().filter { it.isFile && (it.extension == "kt" || it.extension == "java") }.toList()
    }

    @Test
    fun sourceCode_hasNoInsecureTlsOrWebViewOrCleartextPatterns() {
        val files = mainSourceFiles()
        assertTrue("Expected Kotlin source files under src/main/java", files.isNotEmpty())

        val emptyTrustMgrRegex = Regex(
            """fun\s+checkServerTrusted\s*\([^)]*\)\s*\{\s*\}""",
            setOf(RegexOption.MULTILINE)
        )
        val allowAllRegex = Regex("""ALLOW_ALL|AllowAllHostnameVerifier|TrustAllCerts""", RegexOption.IGNORE_CASE)
        val jsInterfaceRegex = Regex("""addJavascriptInterface\s*\(""")
        val cleartextUrlRegex = Regex("""["']http://[^"']*["']""")

        for (f in files) {
            val content = f.readText()
            assertFalse("Empty checkServerTrusted in ${f.name}", emptyTrustMgrRegex.containsMatchIn(content))
            assertFalse("ALLOW_ALL pattern in ${f.name}", allowAllRegex.containsMatchIn(content))
            assertFalse("addJavascriptInterface found in ${f.name}", jsInterfaceRegex.containsMatchIn(content))
            assertFalse("Plaintext http:// literal found in ${f.name}", cleartextUrlRegex.containsMatchIn(content))

            // Every SslErrorHandler.proceed() must be guarded by WebViewSecurity.verifySslError(...)
            val lines = content.lines()
            lines.forEachIndexed { idx, line ->
                if (line.contains("handler.proceed(")) {
                    val windowStart = (idx - 3).coerceAtLeast(0)
                    val contextWindow = lines.subList(windowStart, idx + 1).joinToString("\n")
                    assertTrue(
                        "Unconditional handler.proceed() in ${f.name}:${idx + 1}",
                        contextWindow.contains("WebViewSecurity.verifySslError(")
                    )
                }
            }
        }
    }

    @Test
    fun sourceAndMergedManifests_haveStrictExportsPermissionsAndBackupFlags() {
        val app = appDir()
        val manifestsToCheck = ArrayList<File>()
        manifestsToCheck.add(File(app, "src/main/AndroidManifest.xml"))

        val mergedDebug = File(app, "build/intermediates/merged_manifests/debug/processDebugManifest/AndroidManifest.xml")
        if (mergedDebug.exists()) manifestsToCheck.add(mergedDebug)

        val mergedRelease = File(app, "build/intermediates/merged_manifests/release/processReleaseManifest/AndroidManifest.xml")
        if (mergedRelease.exists()) manifestsToCheck.add(mergedRelease)

        val allowedPermissions = setOf(
            "android.permission.INTERNET",
            "android.permission.ACCESS_NETWORK_STATE",
            "android.permission.CAMERA",
            "android.permission.REQUEST_INSTALL_PACKAGES",
            // Required on Android 13+ for status-bar file download progress notifications
            "android.permission.POST_NOTIFICATIONS",
            // Normal permissions merged by androidx.biometric for App Lock
            "android.permission.USE_BIOMETRIC",
            "android.permission.USE_FINGERPRINT",
            // App-scoped dynamic receiver permission auto-added by AndroidX on API 33+
            "com.ccdesk.app.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION"
        )

        val forbiddenPermissions = setOf(
            "android.permission.READ_EXTERNAL_STORAGE",
            "android.permission.WRITE_EXTERNAL_STORAGE",
            "android.permission.READ_MEDIA_IMAGES",
            "android.permission.READ_MEDIA_VIDEO",
            "android.permission.ACCESS_FINE_LOCATION",
            "android.permission.ACCESS_COARSE_LOCATION",
            "android.permission.READ_PHONE_STATE",
            "android.permission.RECORD_AUDIO",
            "android.permission.READ_CONTACTS"
        )

        val dbf = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }
        val androidNs = "http://schemas.android.com/apk/res/android"

        for (manifestFile in manifestsToCheck) {
            val doc = dbf.newDocumentBuilder().parse(manifestFile)

            // Check permissions
            val permNodes = doc.getElementsByTagName("uses-permission")
            for (i in 0 until permNodes.length) {
                val el = permNodes.item(i) as org.w3c.dom.Element
                val name = el.getAttributeNS(androidNs, "name")
                assertFalse("Forbidden permission $name in ${manifestFile.path}", name in forbiddenPermissions)
                assertTrue("Unexpected permission $name in ${manifestFile.path}", name in allowedPermissions)
            }

            // Check application attributes
            val appEl = doc.getElementsByTagName("application").item(0) as org.w3c.dom.Element
            assertEquals("allowBackup must be false in ${manifestFile.path}", "false", appEl.getAttributeNS(androidNs, "allowBackup"))
            assertEquals(
                "usesCleartextTraffic must be false in ${manifestFile.path}",
                "false",
                appEl.getAttributeNS(androidNs, "usesCleartextTraffic")
            )
            assertTrue(
                "networkSecurityConfig must be set in ${manifestFile.path}",
                appEl.getAttributeNS(androidNs, "networkSecurityConfig").isNotEmpty()
            )
            if (manifestFile == mergedRelease) {
                val debuggable = appEl.getAttributeNS(androidNs, "debuggable")
                assertTrue(
                    "Release manifest must not be debuggable (was '$debuggable')",
                    debuggable.isEmpty() || debuggable == "false"
                )
            }

            // Check exported components: ONLY MainActivity may be exported="true"
            val componentTags = listOf("activity", "activity-alias", "service", "receiver", "provider")
            val exportedNames = ArrayList<String>()
            for (tag in componentTags) {
                val nodes = doc.getElementsByTagName(tag)
                for (i in 0 until nodes.length) {
                    val el = nodes.item(i) as org.w3c.dom.Element
                    val exported = el.getAttributeNS(androidNs, "exported")
                    val name = el.getAttributeNS(androidNs, "name")
                    if (exported == "true") {
                        exportedNames.add(name)
                    }
                }
            }
            assertEquals(
                "Only MainActivity may be exported in ${manifestFile.path}, found $exportedNames",
                1,
                exportedNames.size
            )
            assertTrue(
                "Exported component must be MainActivity, was ${exportedNames[0]}",
                exportedNames[0].endsWith(".ui.MainActivity")
            )

            // Verify ccdesk:// scheme is NEVER registered in Manifest intent-filters
            val dataNodes = doc.getElementsByTagName("data")
            for (i in 0 until dataNodes.length) {
                val el = dataNodes.item(i) as org.w3c.dom.Element
                val scheme = el.getAttributeNS(androidNs, "scheme")
                assertFalse(
                    "ccdesk scheme must not be registered in ${manifestFile.path}",
                    "ccdesk".equals(scheme, ignoreCase = true)
                )
            }
        }
    }

    @Test
    fun gradleBuildConfig_enforcesMinSdk29AndReleaseHardening() {
        val buildGradle = File(appDir(), "build.gradle.kts").readText()
        assertTrue("minSdk must be 29", Regex("""minSdk\s*=\s*29\b""").containsMatchIn(buildGradle))
        assertTrue("targetSdk must be 36", Regex("""targetSdk\s*=\s*36\b""").containsMatchIn(buildGradle))
        assertTrue("Release must enable R8 minify", Regex("""isMinifyEnabled\s*=\s*true""").containsMatchIn(buildGradle))
        assertFalse("Release must not enable debuggable", Regex("""isDebuggable\s*=\s*true""").containsMatchIn(buildGradle))

        val nsc = File(appDir(), "src/main/res/xml/network_security_config.xml").readText()
        assertTrue("network_security_config must disallow cleartext", nsc.contains("""cleartextTrafficPermitted="false""""))
    }
}
