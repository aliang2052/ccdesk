package com.ccdesk.app.storage

import android.app.KeyguardManager
import android.content.Context
import android.os.SystemClock
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt

/**
 * Manages CCDesk's App Lock policy:
 * - Enabled by default whenever the phone has a screen lock configured (KeyguardManager.isDeviceSecure).
 * - Requires biometric or device credential authentication on cold open or after the background timeout.
 * - Uses monotonic elapsedRealtime() so changing wall clock time cannot bypass the timeout.
 * - Can be disabled in ConnectionInfoActivity, but disabling itself requires passing verification first.
 */
class AppLockManager(context: Context) {
    private val appContext = context.applicationContext
    private val prefs = appContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    private val lock = Any()

    private var unlocked = false
    private var backgroundedAtElapsedMs = 0L
    private var suppressNextBackground = false

    fun isDeviceScreenLockSet(): Boolean {
        val km = appContext.getSystemService(Context.KEYGUARD_SERVICE) as? KeyguardManager
        return km?.isDeviceSecure == true
    }

    fun isUserLockEnabled(): Boolean = prefs.getBoolean(KEY_APP_LOCK_ENABLED, true)

    fun isLockEffective(): Boolean = isDeviceScreenLockSet() && isUserLockEnabled()

    fun setUserLockEnabled(enabled: Boolean) {
        synchronized(lock) {
            prefs.edit().putBoolean(KEY_APP_LOCK_ENABLED, enabled).apply()
            if (enabled) {
                // Keep current verified session active until next background return or cold launch
                unlocked = true
                backgroundedAtElapsedMs = 0L
            }
        }
    }

    /** Suppresses re-locking for one background hop (e.g. system file picker or camera capture). */
    fun suppressNextBackgroundLock() {
        synchronized(lock) {
            suppressNextBackground = true
        }
    }

    fun needsUnlock(): Boolean {
        synchronized(lock) {
            if (!isLockEffective()) return false
            if (!unlocked) return true
            if (backgroundedAtElapsedMs > 0L) {
                val awayMs = SystemClock.elapsedRealtime() - backgroundedAtElapsedMs
                if (awayMs >= LOCK_TIMEOUT_MS) {
                    unlocked = false
                    return true
                }
            }
            return false
        }
    }

    fun markUnlocked() {
        synchronized(lock) {
            unlocked = true
            backgroundedAtElapsedMs = 0L
            suppressNextBackground = false
        }
    }

    fun markForegrounded() {
        synchronized(lock) {
            if (suppressNextBackground) {
                suppressNextBackground = false
                backgroundedAtElapsedMs = 0L
                return
            }
            if (unlocked && backgroundedAtElapsedMs > 0L) {
                val awayMs = SystemClock.elapsedRealtime() - backgroundedAtElapsedMs
                if (awayMs >= LOCK_TIMEOUT_MS) {
                    unlocked = false
                }
            }
            backgroundedAtElapsedMs = 0L
        }
    }

    fun markBackgrounded() {
        synchronized(lock) {
            if (suppressNextBackground) {
                return
            }
            if (backgroundedAtElapsedMs == 0L) {
                backgroundedAtElapsedMs = SystemClock.elapsedRealtime()
            }
        }
    }

    fun buildPromptInfo(
        title: String = "解锁 CCDesk",
        subtitle: String = "验证身份后才能访问你的电脑"
    ): BiometricPrompt.PromptInfo {
        val authenticators = unlockAuthenticators(android.os.Build.VERSION.SDK_INT)
        return BiometricPrompt.PromptInfo.Builder()
            .setTitle(title)
            .setSubtitle(subtitle)
            .setAllowedAuthenticators(authenticators)
            .build()
    }

    companion object {
        // Android 10 does not support BIOMETRIC_STRONG combined with DEVICE_CREDENTIAL.
        internal fun unlockAuthenticators(sdk: Int): Int {
            val biometric = if (sdk < 30) {
                BiometricManager.Authenticators.BIOMETRIC_WEAK
            } else {
                BiometricManager.Authenticators.BIOMETRIC_STRONG
            }
            return biometric or BiometricManager.Authenticators.DEVICE_CREDENTIAL
        }

        private const val PREFS_NAME = "ccdesk_lock_prefs"
        private const val KEY_APP_LOCK_ENABLED = "app_lock_enabled"
        /** Lock promptly after returning from Home/desktop, while ignoring sub-second transient transitions. */
        const val LOCK_TIMEOUT_MS = 1_500L
    }
}
