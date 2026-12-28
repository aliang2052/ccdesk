# Preserve CameraX classes used via reflection
-keep class androidx.camera.camera2.Camera2Config$DefaultProvider { *; }
-keep class androidx.camera.core.impl.** { *; }

# Keep ZXing core decode classes intact
-keep class com.google.zxing.** { *; }

# Keep WebViewCompat reflection targets
-keep class org.chromium.support_lib_boundary.** { *; }

# Keep BiometricPrompt fragments and callbacks
-keep class androidx.biometric.** { *; }
