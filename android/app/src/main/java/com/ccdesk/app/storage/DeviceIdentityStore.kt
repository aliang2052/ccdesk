package com.ccdesk.app.storage

import android.content.Context
import android.content.pm.PackageManager
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import com.ccdesk.app.tunnel.PeerProfile
import com.ccdesk.app.tunnel.ProtocolCrypto
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.cert.X509Certificate
import java.security.spec.ECGenParameterSpec
import javax.net.ssl.KeyManager

/**
 * Manages non-exportable EC P-256 client authentication keys in Android Keystore
 * (preferring StrongBox when supported by hardware, falling back to TEE Keystore).
 *
 * Digests explicitly permit NONE and SHA-256 so both:
 * - PKCS#10 CSR signing + TLS 1.3 CertificateVerify (SHA256withECDSA)
 * - Chromium/WebView ClientCertRequest signing (NONEwithECDSA)
 * work seamlessly across StrongBox and TEE implementations.
 */
object DeviceIdentityStore {
    private const val ANDROID_KEYSTORE = "AndroidKeyStore"

    data class ClientIdentity(
        val privateKey: PrivateKey,
        val certChain: Array<X509Certificate>
    )

    fun generateKeyPair(context: Context, alias: String): KeyPair {
        deleteKey(alias)
        val hasStrongBox = context.packageManager.hasSystemFeature(
            PackageManager.FEATURE_STRONGBOX_KEYSTORE
        )
        if (hasStrongBox) {
            try {
                return generateWithSpec(alias, useStrongBox = true)
            } catch (_: Exception) {
                // StrongBox unavailable or busy; fall back to TEE-backed AndroidKeyStore
                deleteKey(alias)
            }
        }
        return generateWithSpec(alias, useStrongBox = false)
    }

    private fun generateWithSpec(alias: String, useStrongBox: Boolean): KeyPair {
        val kpg = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, ANDROID_KEYSTORE)
        val builder = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_NONE, KeyProperties.DIGEST_SHA256)
        if (useStrongBox) {
            builder.setIsStrongBoxBacked(true)
        }
        kpg.initialize(builder.build())
        return kpg.generateKeyPair()
    }

    fun getPrivateKey(alias: String): PrivateKey? {
        return try {
            val ks = KeyStore.getInstance(ANDROID_KEYSTORE)
            ks.load(null)
            ks.getKey(alias, null) as? PrivateKey
        } catch (_: Exception) {
            null
        }
    }

    fun deleteKey(alias: String) {
        if (alias.isBlank()) return
        try {
            val ks = KeyStore.getInstance(ANDROID_KEYSTORE)
            ks.load(null)
            if (ks.containsAlias(alias)) {
                ks.deleteEntry(alias)
            }
        } catch (_: Exception) {
        }
    }

    fun buildClientIdentity(peer: PeerProfile): ClientIdentity? {
        val privateKey = getPrivateKey(peer.keyAlias) ?: return null
        val chain = try {
            ProtocolCrypto.parseCertChainPem(peer.clientCertPem)
        } catch (_: Exception) {
            return null
        }
        return ClientIdentity(privateKey, chain)
    }

    fun buildKeyManagers(peer: PeerProfile): Array<KeyManager>? {
        val id = buildClientIdentity(peer) ?: return null
        return arrayOf(ProtocolCrypto.createSingleIdentityKeyManager(id.privateKey, id.certChain))
    }
}
