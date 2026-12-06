package com.jarvis.assistant.platform

import android.app.Activity
import android.app.KeyguardManager
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal

/**
 * "Prove it's you" before something that can't be undone from here (closing a window on the PC, v1.4): fingerprint / face, or the phone's PIN.
 * A phone without any screen lock can't prove anything, so [confirm] then answers false with a reason and nothing happens.
 */
object Biometric {
    fun confirm(activity: Activity, title: String, subtitle: String, done: (ok: Boolean, why: String) -> Unit) {
        val km = activity.getSystemService(KeyguardManager::class.java)
        if (km == null || !km.isDeviceSecure) { done(false, "Set a screen lock on this phone first - closing windows on the PC needs your fingerprint or PIN."); return }
        val b = BiometricPrompt.Builder(activity).setTitle(title).setSubtitle(subtitle)
        if (Build.VERSION.SDK_INT >= 30) b.setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_WEAK or BiometricManager.Authenticators.DEVICE_CREDENTIAL)
        else @Suppress("DEPRECATION") b.setDeviceCredentialAllowed(true)
        try {
            b.build().authenticate(CancellationSignal(), activity.mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult?) = done(true, "")
                override fun onAuthenticationError(errorCode: Int, errString: CharSequence?) = done(false, errString?.toString() ?: "Cancelled.")
            })
        } catch (e: Exception) {
            done(false, "This phone couldn't ask for your fingerprint (${e.javaClass.simpleName}).")
        }
    }
}
