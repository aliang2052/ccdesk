package com.ccdesk.app.storage

import androidx.biometric.BiometricManager.Authenticators
import org.junit.Assert.assertEquals
import org.junit.Test

class AppLockPolicyTest {
    private val strong = Authenticators.BIOMETRIC_STRONG or Authenticators.DEVICE_CREDENTIAL
    private val inclusive = Authenticators.BIOMETRIC_WEAK or Authenticators.DEVICE_CREDENTIAL

    @Test fun defaultKeepsStrongPolicy() = assertEquals(strong, AppLockManager.unlockAuthenticators(34))
    @Test fun latestAndroidKeepsStrongPolicy() = assertEquals(strong, AppLockManager.unlockAuthenticators(36))
    @Test fun androidTenKeepsSupportedCombination() = assertEquals(inclusive, AppLockManager.unlockAuthenticators(29))
}
