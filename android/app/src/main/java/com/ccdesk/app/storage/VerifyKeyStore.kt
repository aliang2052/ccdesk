package com.ccdesk.app.storage

import android.content.Context
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.security.keystore.UserNotAuthenticatedException
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import com.ccdesk.app.tunnel.PeerProfile
import com.ccdesk.app.tunnel.ProtocolCrypto
import com.ccdesk.app.tunnel.VerifyClient
import java.security.InvalidKeyException
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.KeyStoreException
import java.security.PrivateKey
import java.security.Signature
import java.security.UnrecoverableKeyException
import java.security.spec.ECGenParameterSpec

/**
 * Manages the dedicated user-authentication-bound EC P-256 verification key in AndroidKeyStore
 * (separate from the mTLS device certificate key in [DeviceIdentityStore]).
 *
 * - Valid for ~15 seconds after biometric / device credential authentication.
 * - Uses API 30+ `setUserAuthenticationParameters` + `BIOMETRIC_STRONG | DEVICE_CREDENTIAL`
 *   on Android 11+, and API 29 `setUserAuthenticationValidityDurationSeconds` +
 *   `BIOMETRIC_WEAK | DEVICE_CREDENTIAL` on Android 10.
 * - Invalidated when new biometrics are enrolled or screen lock is removed.
 */
class VerifyKeyStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    enum class KeyState {
        READY,
        LOCKED,
        MISSING,
        INVALIDATED
    }

    sealed class SignResult {
        data class Signed(val signatureDer: ByteArray, val spkiDer: ByteArray) : SignResult()
        data object AuthRequired : SignResult()
        data object KeyInvalidated : SignResult()
        data class Failed(val cause: Throwable) : SignResult()
    }

    fun checkKeyState(alias: String): KeyState {
        if (alias.isBlank()) return KeyState.MISSING
        val privateKey: PrivateKey
        try {
            val ks = KeyStore.getInstance(ANDROID_KEYSTORE)
            ks.load(null)
            if (!ks.containsAlias(alias)) return KeyState.MISSING
            val key = ks.getKey(alias, null) as? PrivateKey ?: return KeyState.MISSING
            if (ks.getCertificate(alias)?.publicKey?.encoded == null) return KeyState.MISSING
            privateKey = key
        } catch (_: UnrecoverableKeyException) {
            return KeyState.INVALIDATED
        } catch (_: KeyStoreException) {
            return KeyState.INVALIDATED
        } catch (_: Exception) {
            return KeyState.MISSING
        }

        return try {
            Signature.getInstance("SHA256withECDSA").initSign(privateKey)
            KeyState.READY
        } catch (_: KeyPermanentlyInvalidatedException) {
            KeyState.INVALIDATED
        } catch (_: UserNotAuthenticatedException) {
            KeyState.LOCKED
        } catch (e: InvalidKeyException) {
            classifyKeyException(e)
        } catch (e: Exception) {
            classifyKeyException(e)
        }
    }

    fun generateKeyPair(alias: String): KeyPair {
        deleteKey(alias)
        val kpg = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, ANDROID_KEYSTORE)
        val builder = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setUserAuthenticationRequired(true)
            .setInvalidatedByBiometricEnrollment(true)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            builder.setUserAuthenticationParameters(
                AUTH_VALIDITY_SECONDS,
                KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL
            )
        } else {
            @Suppress("DEPRECATION")
            builder.setUserAuthenticationValidityDurationSeconds(AUTH_VALIDITY_SECONDS)
        }

        kpg.initialize(builder.build())
        return kpg.generateKeyPair()
    }

    fun sign(alias: String, message: String): SignResult {
        if (alias.isBlank()) return SignResult.KeyInvalidated
        val privateKey: PrivateKey
        val spkiDer: ByteArray
        try {
            val ks = KeyStore.getInstance(ANDROID_KEYSTORE)
            ks.load(null)
            privateKey = ks.getKey(alias, null) as? PrivateKey ?: return SignResult.KeyInvalidated
            spkiDer = ks.getCertificate(alias)?.publicKey?.encoded ?: return SignResult.KeyInvalidated
        } catch (_: UnrecoverableKeyException) {
            return SignResult.KeyInvalidated
        } catch (_: KeyStoreException) {
            return SignResult.KeyInvalidated
        } catch (e: Exception) {
            return SignResult.Failed(e)
        }

        return try {
            val sig = VerifyClient.signUtf8(privateKey, message)
            SignResult.Signed(sig, spkiDer)
        } catch (e: Throwable) {
            when {
                hasCause<KeyPermanentlyInvalidatedException>(e) -> SignResult.KeyInvalidated
                hasCause<UserNotAuthenticatedException>(e) -> SignResult.AuthRequired
                hasCause<UnrecoverableKeyException>(e) || hasCause<InvalidKeyException>(e) ->
                    SignResult.KeyInvalidated
                else -> SignResult.Failed(e)
            }
        }
    }

    fun getPublicKeySpkiDer(alias: String): ByteArray? {
        if (alias.isBlank()) return null
        return try {
            val ks = KeyStore.getInstance(ANDROID_KEYSTORE)
            ks.load(null)
            ks.getCertificate(alias)?.publicKey?.encoded
        } catch (_: Exception) {
            null
        }
    }

    fun isSyncedForPeer(peer: PeerProfile): Boolean {
        val savedFp = prefs.getString(syncedPrefKey(peer.id), null) ?: return false
        val spkiDer = getPublicKeySpkiDer(aliasForPeer(peer)) ?: return false
        return ProtocolCrypto.constantTimeEquals(savedFp, ProtocolCrypto.spkiFingerprintFromSpkiDer(spkiDer))
    }

    fun markSyncedForPeer(peer: PeerProfile, spkiDer: ByteArray) {
        val fp = ProtocolCrypto.spkiFingerprintFromSpkiDer(spkiDer)
        prefs.edit().putString(syncedPrefKey(peer.id), fp).apply()
    }

    fun clearSyncedForPeer(peerId: String) {
        if (peerId.isBlank()) return
        prefs.edit().remove(syncedPrefKey(peerId)).apply()
    }

    fun deleteKeyForPeer(peer: PeerProfile) {
        deleteKey(aliasForPeer(peer))
        clearSyncedForPeer(peer.id)
    }

    fun clearAllSyncedState() {
        prefs.edit().clear().apply()
    }

    fun buildVerifyPromptInfo(
        title: String = "验证后才能操作电脑",
        subtitle: String = "验证指纹或锁屏密码后即可继续操作"
    ): BiometricPrompt.PromptInfo {
        val authenticators = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            BiometricManager.Authenticators.BIOMETRIC_STRONG or
                BiometricManager.Authenticators.DEVICE_CREDENTIAL
        } else {
            BiometricManager.Authenticators.BIOMETRIC_WEAK or
                BiometricManager.Authenticators.DEVICE_CREDENTIAL
        }
        return BiometricPrompt.PromptInfo.Builder()
            .setTitle(title)
            .setSubtitle(subtitle)
            .setAllowedAuthenticators(authenticators)
            .build()
    }

    private fun classifyKeyException(e: Throwable): KeyState {
        return when {
            hasCause<KeyPermanentlyInvalidatedException>(e) -> KeyState.INVALIDATED
            hasCause<UserNotAuthenticatedException>(e) -> KeyState.LOCKED
            else -> KeyState.INVALIDATED
        }
    }

    private inline fun <reified T : Throwable> hasCause(t: Throwable): Boolean {
        var cur: Throwable? = t
        while (cur != null) {
            if (cur is T) return true
            cur = cur.cause
        }
        return false
    }

    private fun syncedPrefKey(peerId: String): String = "synced_fp_$peerId"

    companion object {
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val PREFS_NAME = "ccdesk_verify_prefs"
        const val AUTH_VALIDITY_SECONDS = 15

        fun aliasForPeer(peer: PeerProfile): String = "${peer.keyAlias}_verify"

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
    }
}
