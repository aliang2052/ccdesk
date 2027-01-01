package com.ccdesk.app.ui

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Color
import android.net.Uri
import android.net.http.SslError
import android.os.Build
import android.os.Bundle
import android.os.Looper
import android.os.SystemClock
import android.os.Message
import android.util.Base64
import android.view.View
import android.view.ViewGroup
import android.webkit.ClientCertRequest
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.core.graphics.ColorUtils
import androidx.core.graphics.Insets
import androidx.core.content.FileProvider
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.Lifecycle
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import com.ccdesk.app.CCDeskApp
import com.ccdesk.app.R
import com.ccdesk.app.storage.DeviceIdentityStore
import com.ccdesk.app.storage.VerifyKeyStore
import com.ccdesk.app.tunnel.HostPort
import com.ccdesk.app.tunnel.MiniJson
import com.ccdesk.app.tunnel.PairingClient
import com.ccdesk.app.tunnel.PairingLinkParser
import com.ccdesk.app.tunnel.PairingParseResult
import com.ccdesk.app.tunnel.PairingPayload
import com.ccdesk.app.tunnel.PeerProfile
import com.ccdesk.app.tunnel.ProtocolCrypto
import com.ccdesk.app.tunnel.TunnelError
import com.ccdesk.app.tunnel.TunnelException
import com.ccdesk.app.tunnel.VerifyClient
import com.ccdesk.app.tunnel.VerifyProtocol
import com.ccdesk.app.tunnel.VerifyTriggerController
import com.ccdesk.app.web.DownloadStatus
import com.ccdesk.app.web.DownloadTask
import com.ccdesk.app.web.TunnelDownloader
import com.ccdesk.app.web.WebViewSecurity
import java.io.File
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

class MainActivity : AppCompatActivity() {

    private lateinit var app: CCDeskApp

    private lateinit var rootContainer: View
    private lateinit var welcomeView: View
    private lateinit var pairingView: View
    private lateinit var pairingPeerName: TextView
    private lateinit var pairingSasBox: View
    private lateinit var pairingSasCode: TextView
    private lateinit var pairingStatusText: TextView
    private lateinit var connectingView: View
    private lateinit var connectingText: TextView
    private lateinit var errorView: View
    private var shownError: TunnelError? = null
    private lateinit var errorTitle: TextView
    private lateinit var errorDetail: TextView
    private lateinit var errorRetryBtn: Button
    private lateinit var lockView: View
    private lateinit var webHost: FrameLayout
    private var pageBarColor: Int? = null
    private lateinit var previewContainer: View
    private lateinit var previewTitle: TextView
    private lateinit var previewWebHost: FrameLayout
    private lateinit var fullscreenContainer: FrameLayout

    private var mainWebView: WebView? = null
    private var previewWebView: WebView? = null
    private var customFullscreenView: View? = null
    private var customFullscreenCallback: WebChromeClient.CustomViewCallback? = null

    private var pendingFileCallback: ValueCallback<Array<Uri>>? = null
    private var pendingCameraUri: Uri? = null

    private var hasLoadedMainContent = false
    private var mainFrameFailed = false
    private var lastLoadedUrl: String? = null
    private var renderCrashCount = 0
    private var connectAttemptId = 0
    private var relayRefreshedThisSession = false
    private var relayAskedAt = -10_000L
    private var biometricPromptShowing = false
    private var pendingOpenConnectionInfo = false
    private var pendingOpenDownloads = false
    private var askedNotificationPermission = false

    private val verifyTriggerController = VerifyTriggerController()
    private val enrollInFlight = AtomicBoolean(false)
    private var enrollPromptShowing = false
    private var enrollPromptDismissedThisSession = false
    private var lastLanEnrollCheckAt = -10_000L

    private var pairingCancelFlag: AtomicBoolean? = null
    private var pairingInProgress = false

    private val ioExecutor = Executors.newCachedThreadPool { r ->
        Thread(r, "ccdesk-main-io").apply { isDaemon = true }
    }

    private val scanLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        if (result.resultCode == RESULT_OK) {
            val data = result.data ?: return@registerForActivityResult
            if (data.getBooleanExtra(ScanActivity.EXTRA_FALLBACK_PASTE, false)) {
                showPasteLinkDialog()
                return@registerForActivityResult
            }
            val rawLink = data.getStringExtra(ScanActivity.EXTRA_RAW_LINK)
            if (!rawLink.isNullOrBlank()) {
                handlePairingLink(rawLink)
            }
        }
    }

    private val openFilesLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val callback = pendingFileCallback
        pendingFileCallback = null
        if (callback == null) return@registerForActivityResult

        if (result.resultCode != RESULT_OK || result.data == null) {
            callback.onReceiveValue(null)
            return@registerForActivityResult
        }
        val intent = result.data!!
        val uris = ArrayList<Uri>()
        val clip = intent.clipData
        if (clip != null) {
            for (i in 0 until clip.itemCount) {
                clip.getItemAt(i).uri?.let { uris.add(it) }
            }
        } else {
            intent.data?.let { uris.add(it) }
        }
        callback.onReceiveValue(if (uris.isEmpty()) null else uris.toTypedArray())
    }

    private val takePictureLauncher = registerForActivityResult(
        ActivityResultContracts.TakePicture()
    ) { success ->
        val callback = pendingFileCallback
        val uri = pendingCameraUri
        pendingFileCallback = null
        pendingCameraUri = null
        if (callback == null) return@registerForActivityResult
        if (success && uri != null) {
            callback.onReceiveValue(arrayOf(uri))
        } else {
            callback.onReceiveValue(null)
        }
    }

    private val requestUploadCameraPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            launchCameraCapture()
        } else {
            Toast.makeText(this, "未获得相机权限，改为从相册选择", Toast.LENGTH_SHORT).show()
            launchDocumentPicker(arrayOf("image/*"), allowMultiple = true)
        }
    }

    private val requestNotificationPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { _ ->
        // Download proceeds regardless; granting enables status-bar progress notifications.
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            setRecentsScreenshotEnabled(false)
        }
        WindowCompat.setDecorFitsSystemWindows(window, false)
        setContentView(R.layout.activity_main)

        app = application as CCDeskApp

        rootContainer = findViewById(R.id.main_root)
        welcomeView = findViewById(R.id.welcome_container)
        pairingView = findViewById(R.id.pairing_container)
        pairingPeerName = findViewById(R.id.pairing_peer_name)
        pairingSasBox = findViewById(R.id.pairing_sas_box)
        pairingSasCode = findViewById(R.id.pairing_sas_code)
        pairingStatusText = findViewById(R.id.pairing_status_text)
        connectingView = findViewById(R.id.connecting_container)
        connectingText = findViewById(R.id.connecting_text)
        errorView = findViewById(R.id.error_container)
        errorTitle = findViewById(R.id.error_title)
        errorDetail = findViewById(R.id.error_detail)
        errorRetryBtn = findViewById(R.id.error_retry_btn)
        lockView = findViewById(R.id.lock_container)
        webHost = findViewById(R.id.web_host)
        previewContainer = findViewById(R.id.preview_container)
        previewTitle = findViewById(R.id.preview_title)
        previewWebHost = findViewById(R.id.preview_web_host)
        fullscreenContainer = findViewById(R.id.fullscreen_container)
        applySystemBarStyle()

        // Tapjacking protection on security-sensitive views
        pairingView.filterTouchesWhenObscured = true
        lockView.filterTouchesWhenObscured = true

        ViewCompat.setOnApplyWindowInsetsListener(rootContainer) { view, insets ->
            val mask = WindowInsetsCompat.Type.systemBars() or
                WindowInsetsCompat.Type.displayCutout() or
                WindowInsetsCompat.Type.ime()
            val pad = insets.getInsets(mask)
            view.setPadding(pad.left, pad.top, pad.right, pad.bottom)
            // 已经留好的部分清零再往下传：新版 WebView（M144 起）会把它报给网页，网页按 safe-area 再留一次就多出一条空白
            WindowInsetsCompat.Builder(insets).setInsets(mask, Insets.NONE).build()
        }

        findViewById<Button>(R.id.welcome_scan_btn).setOnClickListener { openScanner() }
        findViewById<Button>(R.id.welcome_paste_btn).setOnClickListener { showPasteLinkDialog() }
        findViewById<Button>(R.id.pairing_cancel_btn).setOnClickListener { cancelActivePairing() }
        findViewById<Button>(R.id.lock_unlock_btn).setOnClickListener { triggerUnlockPrompt() }

        errorRetryBtn.setOnClickListener {
            if (keepLocked()) return@setOnClickListener
            app.resumeConnection()
            app.routeSelector.invalidateCache()
            destroyMainWebView()
            connectAndLoad()
        }
        findViewById<Button>(R.id.error_rescan_btn).setOnClickListener { openScanner() }
        findViewById<Button>(R.id.error_info_btn).setOnClickListener {
            startActivity(Intent(this, ConnectionInfoActivity::class.java))
        }

        findViewById<ImageButton>(R.id.preview_back_btn).setOnClickListener {
            val child = previewWebView
            if (child != null && child.canGoBack()) {
                child.goBack()
            } else {
                closePreviewOverlay()
            }
        }
        findViewById<ImageButton>(R.id.preview_close_btn).setOnClickListener {
            closePreviewOverlay()
        }

        setupBackHandler()
        inspectUntrustedIntent(intent)

        if (app.appLockManager.needsUnlock()) {
            showLockedUi()
            triggerUnlockPrompt()
        } else {
            proceedAfterUnlock()
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        inspectUntrustedIntent(intent)
        if (pendingOpenConnectionInfo && !app.appLockManager.needsUnlock()) {
            pendingOpenConnectionInfo = false
            startActivity(Intent(this, ConnectionInfoActivity::class.java))
        }
        if (pendingOpenDownloads && !app.appLockManager.needsUnlock()) {
            pendingOpenDownloads = false
            startActivity(Intent(this, DownloadsActivity::class.java))
        }
    }

    override fun onResume() {
        super.onResume()
        if (app.appLockManager.needsUnlock()) {
            showLockedUi()
            triggerUnlockPrompt()
        } else if (lockView.visibility == View.VISIBLE) {
            proceedAfterUnlock()
        } else {
            retryIfOffline()
        }
        app.onNetworkAvailable = { runOnUiThread { retryIfOffline() } }
        fetchMissingRelay()
        if (!app.appLockManager.needsUnlock()) {
            maybeSilentEnrollOnLan(forceCheck = false)
        }
    }

    /** Paired before remote access was set up: pick up the relay token as soon as the App is reopened. */
    private fun fetchMissingRelay() {
        val peer = app.peerRepository.getActivePeer() ?: return
        val now = SystemClock.elapsedRealtime()
        if (peer.relay != null || !hasLoadedMainContent || now - relayAskedAt < 10_000L) return
        relayAskedAt = now
        ioExecutor.execute { app.refreshRelayConfigQuietly() }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        applySystemBarStyle()
    }

    override fun onPause() {
        app.onNetworkAvailable = null
        super.onPause()
    }

    override fun onDestroy() {
        super.onDestroy()
        pairingCancelFlag?.set(true)
        cancelPendingFileChooser()
        closePreviewOverlay()
        destroyMainWebView()
        ioExecutor.shutdownNow()
        if (!isChangingConfigurations) {
            app.stopLanUpgradeMonitor()
        }
    }

    /**
     * Treat all incoming Intent parameters as untrusted: only recognize the fixed shortcut action
     * to open ConnectionInfoActivity after App Lock verification; ignore all other extras/data.
     */
    private fun inspectUntrustedIntent(incoming: Intent?) {
        when (incoming?.action) {
            ACTION_CONNECTION_INFO -> pendingOpenConnectionInfo = true
            ACTION_DOWNLOADS -> pendingOpenDownloads = true
        }
    }

    private fun triggerUnlockPrompt() {
        if (biometricPromptShowing || isFinishing || isDestroyed) return
        if (!app.appLockManager.needsUnlock()) {
            proceedAfterUnlock()
            return
        }
        biometricPromptShowing = true
        val executor = ContextCompat.getMainExecutor(this)
        val prompt = BiometricPrompt(
            this,
            executor,
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    biometricPromptShowing = false
                    app.appLockManager.markUnlocked()
                    proceedAfterUnlock()
                    silentSyncAuthAfterUnlock()
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    biometricPromptShowing = false
                    if (!isFinishing && !isDestroyed && app.appLockManager.needsUnlock()) {
                        showLockedUi()
                    }
                }

                override fun onAuthenticationFailed() {
                    // System prompt remains visible for retry
                }
            }
        )
        try {
            prompt.authenticate(app.appLockManager.buildPromptInfo())
        } catch (_: Exception) {
            biometricPromptShowing = false
            showLockedUi()
        }
    }

    private fun proceedAfterUnlock() {
        lockView.visibility = View.GONE
        if (pendingOpenConnectionInfo) {
            pendingOpenConnectionInfo = false
            startActivity(Intent(this, ConnectionInfoActivity::class.java))
        }
        if (pendingOpenDownloads) {
            pendingOpenDownloads = false
            startActivity(Intent(this, DownloadsActivity::class.java))
        }
        when {
            app.connectionPaused && app.peerRepository.getActivePeer() != null -> showPaused()
            pairingInProgress -> {
                showPairingUiOnly()
            }
            hasLoadedMainContent && mainWebView != null -> {
                showWebViewUi()
                maybeSilentEnrollOnLan(forceCheck = false)
            }
            app.peerRepository.getActivePeer() != null -> {
                connectAndLoad()
            }
            else -> {
                showWelcomeUi()
            }
        }
    }

    private fun setupBackHandler() {
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (lockView.visibility == View.VISIBLE) {
                    moveTaskToBack(true)
                    return
                }
                if (pairingInProgress) {
                    cancelActivePairing()
                    return
                }
                if (customFullscreenView != null) {
                    hideCustomFullscreenView()
                    return
                }
                val child = previewWebView
                if (child != null && previewContainer.visibility == View.VISIBLE) {
                    if (child.canGoBack()) {
                        child.goBack()
                    } else {
                        closePreviewOverlay()
                    }
                    return
                }
                val wv = mainWebView
                if (wv != null && webHost.visibility == View.VISIBLE && wv.canGoBack()) {
                    wv.goBack()
                    return
                }
                moveTaskToBack(true)
            }
        })
    }

    private fun openScanner() {
        scanLauncher.launch(Intent(this, ScanActivity::class.java))
    }

    private fun showPasteLinkDialog() {
        val input = EditText(this).apply {
            hint = "粘贴 https://.../pair#... 链接"
            minLines = 2
            maxLines = 4
            setTextSize(15f)
        }
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val pad = dp(20)
            setPadding(pad, dp(12), pad, 0)
            addView(input)
        }

        val clipText = readClipboardText()
        if (clipText != null && clipText.contains("/pair#")) {
            input.setText(clipText)
            input.setSelection(clipText.length)
        }

        AlertDialog.Builder(this)
            .setTitle("粘贴连接链接")
            .setMessage("在电脑端 CCDesk 的「设置 → 手机访问」里复制连接链接，粘贴到下方。")
            .setView(box)
            .setNegativeButton("取消", null)
            .setPositiveButton("连接") { _, _ ->
                handlePairingLink(input.text?.toString().orEmpty())
            }
            .show()
    }

    private fun readClipboardText(): String? {
        return try {
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            cm?.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(this)?.toString()?.trim()
        } catch (_: Exception) {
            null
        }
    }

    private fun handlePairingLink(rawLink: String) {
        when (val result = PairingLinkParser.parse(rawLink)) {
            is PairingParseResult.Failure -> {
                Toast.makeText(this, result.reason, Toast.LENGTH_LONG).show()
            }
            is PairingParseResult.Success -> {
                startNativePairing(result.payload)
            }
        }
    }

    /**
     * Executes PROTOCOL.md §3 native LAN pairing (never via WebView):
     * Keystore EC P-256 keypair + CSR -> POST /pair/app -> display 6-digit SAS -> poll /pair/app/wait.
     */
    private fun startNativePairing(payload: PairingPayload) {
        pairingCancelFlag?.set(true)
        val cancelFlag = AtomicBoolean(false)
        pairingCancelFlag = cancelFlag
        pairingInProgress = true

        pairingPeerName.text = payload.name
        pairingSasBox.visibility = View.GONE
        pairingSasCode.text = ""
        pairingStatusText.text = "正在生成本机安全密钥并连接电脑…"
        showPairingUiOnly()

        ioExecutor.execute {
            val keyAlias = "ccdesk_dev_${UUID.randomUUID()}"
            val keyPair = try {
                DeviceIdentityStore.generateKeyPair(this, keyAlias)
            } catch (_: Exception) {
                runOnUiThread {
                    if (cancelFlag.get() || isFinishing || isDestroyed) return@runOnUiThread
                    finishPairingWithError("无法在系统安全芯片中生成密钥，请重试")
                }
                return@execute
            }

            val csrPem = try {
                ProtocolCrypto.buildEcP256CsrPem(keyPair.public, keyPair.private)
            } catch (_: Exception) {
                DeviceIdentityStore.deleteKey(keyAlias)
                runOnUiThread {
                    if (cancelFlag.get() || isFinishing || isDestroyed) return@runOnUiThread
                    finishPairingWithError("生成证书申请失败，请重试")
                }
                return@execute
            }

            val outcome = PairingClient.pairOverLan(
                payload = payload,
                csrPem = csrPem,
                devicePublicKey = keyPair.public,
                deviceName = app.deviceDisplayName(),
                onSasReady = { sasCode, _ ->
                    runOnUiThread {
                        if (cancelFlag.get() || isFinishing || isDestroyed) return@runOnUiThread
                        val formatted = if (sasCode.length == 6) {
                            "${sasCode.substring(0, 3)} ${sasCode.substring(3, 6)}"
                        } else {
                            sasCode
                        }
                        pairingSasCode.text = formatted
                        pairingSasBox.visibility = View.VISIBLE
                        pairingStatusText.text = "等待在电脑上点击「允许」（2 分钟内有效）…"
                    }
                },
                isCancelled = { cancelFlag.get() }
            )

            when (outcome) {
                is PairingClient.PairOutcome.Approved -> {
                    if (cancelFlag.get()) {
                        DeviceIdentityStore.deleteKey(keyAlias)
                        return@execute
                    }
                    val appLanAddresses = ArrayList<HostPort>()
                    val matchedAppAddr = HostPort(outcome.pairedLanHost, outcome.appPort)
                    appLanAddresses.add(matchedAppAddr)
                    for (addr in payload.lanAddresses) {
                        val candidate = HostPort(addr.host, outcome.appPort)
                        if (candidate !in appLanAddresses) {
                            appLanAddresses.add(candidate)
                        }
                    }

                    val profile = PeerProfile(
                        id = UUID.randomUUID().toString(),
                        name = payload.name,
                        keyAlias = keyAlias,
                        clientCertPem = outcome.clientCertPem,
                        appPort = outcome.appPort,
                        appFingerprint = outcome.appFingerprint,
                        lanAddresses = appLanAddresses,
                        lastGoodLan = matchedAppAddr,
                        relay = outcome.relay,
                        addedAt = System.currentTimeMillis()
                    )

                    app.setPairedPeer(profile, outcome.cookie)
                    runOnUiThread {
                        if (isFinishing || isDestroyed) return@runOnUiThread
                        pairingInProgress = false
                        pairingCancelFlag = null
                        hasLoadedMainContent = false
                        renderCrashCount = 0
                        relayRefreshedThisSession = false
                        enrollPromptDismissedThisSession = false
                        lastLanEnrollCheckAt = -10_000L
                        destroyMainWebView()
                        // WebView remembers the previous certificate choice per host:port.
                        WebView.clearClientCertPreferences { connectAndLoad() }
                    }
                }
                is PairingClient.PairOutcome.Denied -> {
                    DeviceIdentityStore.deleteKey(keyAlias)
                    runOnUiThread {
                        if (isFinishing || isDestroyed) return@runOnUiThread
                        finishPairingWithError(outcome.message)
                    }
                }
                is PairingClient.PairOutcome.Expired -> {
                    DeviceIdentityStore.deleteKey(keyAlias)
                    runOnUiThread {
                        if (isFinishing || isDestroyed) return@runOnUiThread
                        finishPairingWithError(outcome.message)
                    }
                }
                is PairingClient.PairOutcome.WrongComputer -> {
                    DeviceIdentityStore.deleteKey(keyAlias)
                    runOnUiThread {
                        if (isFinishing || isDestroyed) return@runOnUiThread
                        pairingInProgress = false
                        pairingCancelFlag = null
                        showErrorUi(TunnelError.WRONG_COMPUTER)
                    }
                }
                is PairingClient.PairOutcome.Failed -> {
                    DeviceIdentityStore.deleteKey(keyAlias)
                    runOnUiThread {
                        if (isFinishing || isDestroyed) return@runOnUiThread
                        finishPairingWithError(outcome.message)
                    }
                }
                PairingClient.PairOutcome.Cancelled -> {
                    DeviceIdentityStore.deleteKey(keyAlias)
                }
            }
        }
    }

    private fun cancelActivePairing() {
        pairingCancelFlag?.set(true)
        pairingCancelFlag = null
        pairingInProgress = false
        if (app.peerRepository.getActivePeer() != null) {
            connectAndLoad()
        } else {
            showWelcomeUi()
        }
    }

    private fun finishPairingWithError(message: String) {
        pairingInProgress = false
        pairingCancelFlag = null
        Toast.makeText(this, message, Toast.LENGTH_LONG).show()
        if (app.peerRepository.getActivePeer() != null) {
            showErrorUi(TunnelError.MAC_OFFLINE)
        } else {
            showWelcomeUi()
        }
    }

    private fun connectAndLoad() {
        if (app.appLockManager.needsUnlock()) {
            showLockedUi()
            return
        }
        val peer = app.peerRepository.getActivePeer()
        if (peer == null) {
            showWelcomeUi()
            return
        }
        if (app.connectionPaused) return showPaused()
        val attempt = ++connectAttemptId
        showConnectingUi(peer)

        ioExecutor.execute {
            try {
                app.probeStatus(forceRefresh = true)
                val port = app.ensureTunnelStarted()
                val targetUrl = "https://127.0.0.1:$port/"
                runOnUiThread {
                    if (isFinishing || isDestroyed || attempt != connectAttemptId) return@runOnUiThread
                    if (app.appLockManager.needsUnlock()) {
                        showLockedUi()
                        return@runOnUiThread
                    }
                    loadInMainWebView(targetUrl)
                }
            } catch (e: TunnelException) {
                runOnUiThread {
                    if (isFinishing || isDestroyed || attempt != connectAttemptId) return@runOnUiThread
                    showErrorUi(e.error)
                }
            } catch (_: Exception) {
                runOnUiThread {
                    if (isFinishing || isDestroyed || attempt != connectAttemptId) return@runOnUiThread
                    showErrorUi(TunnelError.MAC_OFFLINE)
                }
            }
        }
    }

    private fun loadInMainWebView(url: String) {
        val wv = ensureMainWebView()
        lastLoadedUrl = url
        // Cleared only here: WebView also reports "started" for its own error page.
        mainFrameFailed = false
        wv.loadUrl(url)
    }

    private fun ensureMainWebView(): WebView {
        mainWebView?.let { return it }
        val wv = createConfiguredWebView(isChildPreview = false)
        mainWebView = wv
        webHost.removeAllViews()
        webHost.addView(
            wv,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        )
        return wv
    }

    private fun destroyMainWebView() {
        val wv = mainWebView ?: return
        mainWebView = null
        try {
            webHost.removeView(wv)
            wv.stopLoading()
            wv.webChromeClient = null
            wv.destroy()
        } catch (_: Exception) {
        }
    }

    private fun createConfiguredWebView(isChildPreview: Boolean): WebView {
        val wv = WebView(this)
        WebViewSecurity.configureSecureWebView(wv, app.buildUserAgentSuffix())

        if (!isChildPreview && WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            val allowedOrigin = app.currentOrigin()
            WebViewCompat.addWebMessageListener(
                wv,
                BLOB_BRIDGE_NAME,
                setOf(allowedOrigin)
            ) { _, message, sourceOrigin, isMainFrame, _ ->
                if (!isMainFrame || sourceOrigin.toString() != allowedOrigin) return@addWebMessageListener
                handleBlobBridgeMessage(message.data)
            }
            WebViewCompat.addWebMessageListener(
                wv,
                BAR_BRIDGE_NAME,
                setOf(allowedOrigin)
            ) { _, message, sourceOrigin, isMainFrame, _ ->
                if (!isMainFrame || sourceOrigin.toString() != allowedOrigin) return@addWebMessageListener
                val hex = message.data?.takeIf { BAR_COLOR.matches(it) } ?: return@addWebMessageListener
                pageBarColor = Color.parseColor(hex)
                applySystemBarStyle()
            }
        }

        wv.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val uri = request.url
                if (VerifyProtocol.isVerifyUrl(uri?.toString())) {
                    handleVerifyUrlTrigger(view, request, isChildPreview)
                    return true
                }
                if (uri?.toString() == "ccdesk://downloads") {
                    if (!isChildPreview && request.isForMainFrame &&
                        VerifyProtocol.isAllowedTunnelPageOrigin(view.url, app.currentTunnelPort()) &&
                        !app.appLockManager.needsUnlock()
                    ) {
                        startActivity(Intent(this@MainActivity, DownloadsActivity::class.java))
                    }
                    return true
                }
                if (uri?.toString() == "ccdesk://settings") {
                    if (!isChildPreview && request.isForMainFrame &&
                        VerifyProtocol.isAllowedTunnelPageOrigin(view.url, app.currentTunnelPort()) &&
                        !app.appLockManager.needsUnlock()
                    ) {
                        startActivity(Intent(this@MainActivity, ConnectionInfoActivity::class.java))
                    }
                    return true
                }
                if (WebViewSecurity.isAllowedInAppOrigin(uri, app.currentTunnelPort())) {
                    return false
                }
                if (WebViewSecurity.isExternalHttpUrl(uri)) {
                    openInSystemBrowser(uri)
                    if (isChildPreview) {
                        closePreviewOverlay()
                    }
                    return true
                }
                return true
            }

            @SuppressLint("WebViewClientOnReceivedSslError")
            override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
                val expectedAk = app.peerRepository.getActivePeer()?.appFingerprint
                // Strictly verify SPKI SHA-256 fingerprint == ak before proceeding; never blindly proceed.
                if (WebViewSecurity.verifySslError(error, expectedAk, app.currentTunnelPort())) {
                    handler.proceed()
                } else {
                    handler.cancel()
                    if (isChildPreview) {
                        closePreviewOverlay()
                    }
                    mainFrameFailed = true
                    hasLoadedMainContent = false
                    showErrorUi(TunnelError.WRONG_COMPUTER)
                }
            }

            override fun onReceivedClientCertRequest(view: WebView, request: ClientCertRequest) {
                if (!WebViewSecurity.isAllowedClientCertTarget(request.host, request.port, app.currentTunnelPort())) {
                    request.ignore()
                    return
                }
                val peer = app.peerRepository.getActivePeer()
                val identity = peer?.let { DeviceIdentityStore.buildClientIdentity(it) }
                if (identity == null) {
                    request.ignore()
                    runOnUiThread {
                        if (!isFinishing && !isDestroyed) {
                            showErrorUi(TunnelError.PAIRING_REVOKED)
                        }
                    }
                    return
                }
                request.proceed(identity.privateKey, identity.certChain)
            }

            override fun shouldInterceptRequest(
                view: WebView,
                request: WebResourceRequest
            ): WebResourceResponse? {
                if (isChildPreview) return null
                if (app.appLockManager.needsUnlock()) return null
                val peer = app.peerRepository.getActivePeer() ?: return null
                val port = app.currentTunnelPort()
                if (!app.pageCache.canIntercept(request, port)) return null
                val keyManagers = DeviceIdentityStore.buildKeyManagers(peer) ?: return null
                return app.pageCache.intercept(
                    request = request,
                    peerId = peer.id,
                    tunnelPort = port,
                    appFingerprint = peer.appFingerprint,
                    keyManagers = keyManagers,
                    cookieHeader = app.currentTunnelCookie(port),
                    onSetCookie = { cookie -> app.writeSessionCookie(cookie, port) }
                )
            }

            override fun onReceivedHttpError(
                view: WebView,
                request: WebResourceRequest,
                errorResponse: WebResourceResponse
            ) {
                if (isChildPreview || !request.isForMainFrame) return
                mainFrameFailed = true
                hasLoadedMainContent = false
                val revoked = errorResponse.statusCode == 401 || errorResponse.statusCode == 403
                if (revoked) {
                    app.peerRepository.getActivePeer()?.let { app.pageCache.clearPeer(it.id) }
                }
                showErrorUi(if (revoked) TunnelError.PAIRING_REVOKED else TunnelError.MAC_OFFLINE)
            }

            override fun onPageFinished(view: WebView, url: String?) {
                if (isChildPreview) {
                    previewTitle.text = view.title?.takeIf { it.isNotBlank() } ?: "文件预览"
                    return
                }
                // WebView also reports "finished" for a failed load; keep the error screen then.
                if (mainFrameFailed) return
                val uri = url?.let { Uri.parse(it) }
                if (uri != null && WebViewSecurity.isAllowedInAppOrigin(uri, app.currentTunnelPort())) {
                    lastLoadedUrl = url
                    if (uri.path == "/" && view.title == "请先扫码连接") {
                        hasLoadedMainContent = false
                        showErrorUi(TunnelError.PAIRING_REVOKED)
                        return
                    }
                    if (uri.path == "/") {
                        view.evaluateJavascript(BAR_COLOR_JS, null)
                        CookieManager.getInstance().flush()
                        if (!relayRefreshedThisSession) {
                            relayRefreshedThisSession = true
                            ioExecutor.execute { app.refreshRelayConfigQuietly() }
                        }
                        maybeSilentEnrollOnLan(forceCheck = true)
                    }
                    hasLoadedMainContent = true
                    renderCrashCount = 0
                    if (!app.appLockManager.needsUnlock()) {
                        showWebViewUi()
                    }
                }
            }

            override fun onReceivedError(
                view: WebView,
                request: WebResourceRequest,
                error: WebResourceError
            ) {
                if (!request.isForMainFrame) return
                if (isChildPreview) {
                    Toast.makeText(this@MainActivity, "预览加载失败", Toast.LENGTH_SHORT).show()
                    closePreviewOverlay()
                    return
                }
                // An empty 403 is reported twice: as HTTP error first, then as a load error.
                if (mainFrameFailed) return
                // A main-frame failure replaces the page, so the page's own banner is gone too.
                mainFrameFailed = true
                hasLoadedMainContent = false
                val err = app.lastTunnelError?.error ?: when {
                    !app.isNetworkOnline() -> TunnelError.NO_NETWORK
                    // A broken transport during TLS negotiation does not prove revocation.
                    error.errorCode == ERROR_FAILED_SSL_HANDSHAKE -> TunnelError.MAC_OFFLINE
                    else -> TunnelError.MAC_OFFLINE
                }
                showErrorUi(err)
            }

            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                if (isChildPreview) {
                    closePreviewOverlay()
                    return true
                }
                destroyMainWebView()
                renderCrashCount++
                if (renderCrashCount <= 3) {
                    val reloadUrl = lastLoadedUrl ?: "${app.currentOrigin()}/"
                    loadInMainWebView(reloadUrl)
                } else {
                    hasLoadedMainContent = false
                    showErrorUi(TunnelError.MAC_OFFLINE)
                }
                return true
            }
        }

        wv.webChromeClient = object : WebChromeClient() {
            override fun onCreateWindow(
                view: WebView,
                isDialog: Boolean,
                isUserGesture: Boolean,
                resultMsg: Message?
            ): Boolean {
                val transport = resultMsg?.obj as? WebView.WebViewTransport ?: return false
                val child = openPreviewWebView()
                transport.webView = child
                resultMsg.sendToTarget()
                return true
            }

            override fun onCloseWindow(window: WebView?) {
                if (isChildPreview || window == previewWebView) {
                    closePreviewOverlay()
                }
            }

            override fun onReceivedTitle(view: WebView?, title: String?) {
                if (isChildPreview && !title.isNullOrBlank()) {
                    previewTitle.text = title
                }
            }

            override fun onShowFileChooser(
                webView: WebView,
                filePathCallback: ValueCallback<Array<Uri>>,
                fileChooserParams: FileChooserParams
            ): Boolean {
                cancelPendingFileChooser()
                pendingFileCallback = filePathCallback

                val acceptTypes = fileChooserParams.acceptTypes
                    .filter { it.isNotBlank() }
                    .toTypedArray()
                val allowMultiple = fileChooserParams.mode == FileChooserParams.MODE_OPEN_MULTIPLE
                val wantsImage = acceptTypes.any { it.startsWith("image/") }

                if (wantsImage) {
                    showImageUploadChooser(acceptTypes, allowMultiple)
                } else {
                    launchDocumentPicker(acceptTypes, allowMultiple)
                }
                return true
            }

            override fun onShowCustomView(view: View?, callback: CustomViewCallback?) {
                if (view == null || customFullscreenView != null) {
                    callback?.onCustomViewHidden()
                    return
                }
                customFullscreenView = view
                customFullscreenCallback = callback
                fullscreenContainer.removeAllViews()
                fullscreenContainer.addView(
                    view,
                    FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT
                    )
                )
                fullscreenContainer.visibility = View.VISIBLE
            }

            override fun onHideCustomView() {
                hideCustomFullscreenView()
            }
        }

        wv.setDownloadListener { url, userAgent, contentDisposition, mimeType, _ ->
            handleDownload(wv, url, userAgent, contentDisposition, mimeType)
        }

        return wv
    }

    private fun openPreviewWebView(): WebView {
        closePreviewOverlay()
        val child = createConfiguredWebView(isChildPreview = true)
        previewWebView = child
        previewTitle.text = "预览"
        previewWebHost.removeAllViews()
        previewWebHost.addView(
            child,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        )
        previewContainer.visibility = View.VISIBLE
        return child
    }

    private fun closePreviewOverlay() {
        previewContainer.visibility = View.GONE
        val child = previewWebView ?: return
        previewWebView = null
        try {
            previewWebHost.removeView(child)
            child.stopLoading()
            child.webChromeClient = null
            child.destroy()
        } catch (_: Exception) {
        }
    }

    private fun hideCustomFullscreenView() {
        val v = customFullscreenView ?: return
        customFullscreenView = null
        fullscreenContainer.removeView(v)
        fullscreenContainer.visibility = View.GONE
        customFullscreenCallback?.onCustomViewHidden()
        customFullscreenCallback = null
    }

    private fun showImageUploadChooser(acceptTypes: Array<String>, allowMultiple: Boolean) {
        val options = arrayOf("拍照", "从相册选择")
        AlertDialog.Builder(this)
            .setTitle("选择图片")
            .setItems(options) { _, which ->
                if (which == 0) {
                    if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) ==
                        PackageManager.PERMISSION_GRANTED
                    ) {
                        launchCameraCapture()
                    } else {
                        requestUploadCameraPermission.launch(Manifest.permission.CAMERA)
                    }
                } else {
                    launchDocumentPicker(acceptTypes, allowMultiple)
                }
            }
            .setOnCancelListener { cancelPendingFileChooser() }
            .show()
    }

    private fun launchCameraCapture() {
        val dir = File(cacheDir, "camera").apply { mkdirs() }
        val photoFile = File(dir, "photo_${System.currentTimeMillis()}.jpg")
        val uri = try {
            FileProvider.getUriForFile(this, "${packageName}.fileprovider", photoFile)
        } catch (_: Exception) {
            cancelPendingFileChooser()
            return
        }
        pendingCameraUri = uri
        app.appLockManager.suppressNextBackgroundLock()
        try {
            takePictureLauncher.launch(uri)
        } catch (_: Exception) {
            pendingCameraUri = null
            Toast.makeText(this, "无法启动相机，请从相册选择", Toast.LENGTH_SHORT).show()
            launchDocumentPicker(arrayOf("image/*"), allowMultiple = true)
        }
    }

    private fun launchDocumentPicker(acceptTypes: Array<String>, allowMultiple: Boolean) {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            putExtra(Intent.EXTRA_ALLOW_MULTIPLE, allowMultiple)
            if (acceptTypes.size == 1) {
                type = acceptTypes[0]
            } else {
                type = "*/*"
                if (acceptTypes.isNotEmpty()) {
                    putExtra(Intent.EXTRA_MIME_TYPES, acceptTypes)
                }
            }
        }
        app.appLockManager.suppressNextBackgroundLock()
        try {
            openFilesLauncher.launch(intent)
        } catch (_: Exception) {
            cancelPendingFileChooser()
            Toast.makeText(this, "无法打开文件选择器", Toast.LENGTH_SHORT).show()
        }
    }

    private fun cancelPendingFileChooser() {
        pendingFileCallback?.onReceiveValue(null)
        pendingFileCallback = null
        pendingCameraUri = null
    }

    private fun ensureNotificationPermissionForDownload() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU || askedNotificationPermission) return
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) ==
            PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        askedNotificationPermission = true
        try {
            requestNotificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        } catch (_: Exception) {
        }
    }

    private fun handleDownload(
        webView: WebView,
        url: String,
        userAgent: String,
        contentDisposition: String?,
        mimeType: String?
    ) {
        ensureNotificationPermissionForDownload()
        val allowedOrigin = app.currentOrigin()
        if (url.startsWith("blob:$allowedOrigin/")) {
            if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
                val suggestedName = TunnelDownloader.resolveFileName(url, contentDisposition, mimeType)
                val safeMime = mimeType ?: "application/octet-stream"
                val jsUrl = MiniJson.stringify(url)
                val jsName = MiniJson.stringify(suggestedName)
                val jsMime = MiniJson.stringify(safeMime)
                val script = """
                    (async () => {
                      try {
                        const r = await fetch($jsUrl);
                        const b = await r.blob();
                        const reader = new FileReader();
                        reader.onloadend = () => {
                          const dataUrl = String(reader.result || "");
                          const idx = dataUrl.indexOf(",");
                          const b64 = idx >= 0 ? dataUrl.slice(idx + 1) : "";
                          window.$BLOB_BRIDGE_NAME.postMessage(JSON.stringify({
                            name: $jsName,
                            mime: b.type || $jsMime,
                            b64: b64
                          }));
                        };
                        reader.readAsDataURL(b);
                      } catch (e) {}
                    })();
                """.trimIndent()
                webView.evaluateJavascript(script, null)
            } else {
                Toast.makeText(this, "当前系统 WebView 不支持导出此文件", Toast.LENGTH_SHORT).show()
            }
            return
        }

        val peer = app.peerRepository.getActivePeer() ?: return
        val keyManagers = DeviceIdentityStore.buildKeyManagers(peer)
        if (keyManagers == null) {
            Toast.makeText(this, "设备安全证书缺失，请重新扫码配对", Toast.LENGTH_LONG).show()
            return
        }
        val port = app.currentTunnelPort()
        Toast.makeText(this, "开始下载，可在通知栏查看进度", Toast.LENGTH_SHORT).show()
        app.downloadManager.startTunnelDownload(
            url = url,
            allowedPort = port,
            expectedAppFingerprint = peer.appFingerprint,
            keyManagers = keyManagers,
            userAgent = userAgent,
            contentDisposition = contentDisposition,
            mimeType = mimeType,
            onFinished = { task ->
                if (!isFinishing && !isDestroyed) {
                    handleDownloadTaskFinished(task)
                }
            }
        )
    }

    private fun handleBlobBridgeMessage(rawJson: String?) {
        if (rawJson.isNullOrBlank()) return
        ioExecutor.execute {
            try {
                val obj = MiniJson.parseObject(rawJson)
                val name = (obj["name"] as? String)?.takeIf { it.isNotBlank() } ?: "export.md"
                val mime = (obj["mime"] as? String)?.takeIf { it.isNotBlank() } ?: "text/markdown"
                val b64 = obj["b64"] as? String ?: return@execute
                val bytes = Base64.decode(b64, Base64.DEFAULT)
                app.downloadManager.saveBlobDownload(name, mime, bytes) { task ->
                    if (!isFinishing && !isDestroyed) {
                        handleDownloadTaskFinished(task)
                    }
                }
            } catch (_: Exception) {
                runOnUiThread {
                    Toast.makeText(this, "导出文件失败", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    private fun handleDownloadTaskFinished(task: DownloadTask) {
        when (task.status) {
            DownloadStatus.COMPLETED -> {
                Toast.makeText(this, "已保存到「下载」：${task.fileName}", Toast.LENGTH_LONG).show()
            }
            DownloadStatus.FAILED -> {
                Toast.makeText(this, task.errorMessage ?: "下载失败", Toast.LENGTH_LONG).show()
            }
            DownloadStatus.CANCELED -> {
                Toast.makeText(this, "已取消下载：${task.fileName}", Toast.LENGTH_SHORT).show()
            }
            DownloadStatus.RUNNING -> {}
        }
    }

    private fun handleVerifyUrlTrigger(
        view: WebView,
        request: WebResourceRequest,
        isChildPreview: Boolean
    ) {
        val accepted = verifyTriggerController.tryStart(
            targetUrl = request.url?.toString(),
            isMainWebView = !isChildPreview &&
                view === mainWebView &&
                hasLoadedMainContent &&
                webHost.visibility == View.VISIBLE &&
                previewContainer.visibility != View.VISIBLE,
            isForMainFrame = request.isForMainFrame,
            currentPageUrl = view.url,
            allowedTunnelPort = app.currentTunnelPort(),
            isForeground = lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED) &&
                !isFinishing && !isDestroyed,
            isAppLocked = app.appLockManager.needsUnlock() ||
                lockView.visibility == View.VISIBLE ||
                biometricPromptShowing ||
                enrollPromptShowing
        )
        if (!accepted) return
        startRemoteOperationVerify()
    }

    private fun startRemoteOperationVerify() {
        if (!app.appLockManager.isDeviceScreenLockSet()) {
            finishRemoteVerify(false, MSG_SET_SCREEN_LOCK)
            return
        }
        val peer = app.peerRepository.getActivePeer()
        if (peer == null) {
            finishRemoteVerify(false, "尚未连接电脑，请重新配对")
            return
        }
        val alias = VerifyKeyStore.aliasForPeer(peer)
        when (app.verifyKeyStore.checkKeyState(alias)) {
            VerifyKeyStore.KeyState.INVALIDATED -> {
                app.verifyKeyStore.deleteKeyForPeer(peer)
                finishRemoteVerify(false, MSG_REOPEN_ON_LAN)
                return
            }
            VerifyKeyStore.KeyState.MISSING -> {
                finishRemoteVerify(false, MSG_REOPEN_ON_LAN)
                return
            }
            VerifyKeyStore.KeyState.READY -> {
                if (!app.verifyKeyStore.isSyncedForPeer(peer)) {
                    finishRemoteVerify(false, MSG_REOPEN_ON_LAN)
                    return
                }
                // Key is already unlocked from recent entry authentication; verify silently without a second popup.
                submitRemoteVerifyAfterAuth(peer)
                return
            }
            VerifyKeyStore.KeyState.LOCKED -> {
                if (!app.verifyKeyStore.isSyncedForPeer(peer)) {
                    finishRemoteVerify(false, MSG_REOPEN_ON_LAN)
                    return
                }
            }
        }

        val prompt = BiometricPrompt(
            this,
            ContextCompat.getMainExecutor(this),
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    submitRemoteVerifyAfterAuth(peer)
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    val reason = when (errorCode) {
                        BiometricPrompt.ERROR_USER_CANCELED,
                        BiometricPrompt.ERROR_NEGATIVE_BUTTON,
                        BiometricPrompt.ERROR_CANCELED -> "已取消验证"
                        BiometricPrompt.ERROR_LOCKOUT,
                        BiometricPrompt.ERROR_LOCKOUT_PERMANENT -> "尝试次数过多，请稍后再试"
                        BiometricPrompt.ERROR_NO_BIOMETRICS,
                        BiometricPrompt.ERROR_NO_DEVICE_CREDENTIAL -> MSG_SET_SCREEN_LOCK
                        else -> "验证未通过，请重试"
                    }
                    finishRemoteVerify(false, reason)
                }

                override fun onAuthenticationFailed() {
                    // System prompt stays open for retry
                }
            }
        )
        try {
            prompt.authenticate(app.verifyKeyStore.buildVerifyPromptInfo())
        } catch (_: Exception) {
            finishRemoteVerify(false, "无法打开系统验证框，请检查手机锁屏设置")
        }
    }

    private fun submitRemoteVerifyAfterAuth(peer: PeerProfile) {
        try {
            ioExecutor.execute {
                try {
                    val port = app.currentTunnelPort()
                    val keyManagers = DeviceIdentityStore.buildKeyManagers(peer)
                    if (keyManagers == null) {
                        finishRemoteVerify(false, "设备安全证书缺失，请重新扫码配对")
                        return@execute
                    }
                    val cookie = app.currentTunnelCookie(port)
                    if (cookie.isNullOrBlank()) {
                        finishRemoteVerify(false, "登录状态已失效，请刷新页面重试")
                        return@execute
                    }

                    val status = when (
                        val res = VerifyClient.fetchStatus(
                            tunnelPort = port,
                            appFingerprint = peer.appFingerprint,
                            keyManagers = keyManagers,
                            cookieHeader = cookie
                        )
                    ) {
                        is VerifyClient.StatusResult.Ok -> res.status
                        is VerifyClient.StatusResult.HttpError -> {
                            val msg = when {
                                !res.message.isNullOrBlank() -> res.message
                                res.statusCode == 401 || res.statusCode == 403 -> "配对状态已失效，请重新连接电脑"
                                res.statusCode == 404 -> "电脑端版本过旧，请先更新电脑端"
                                else -> "获取验证信息失败，请重试"
                            }
                            finishRemoteVerify(false, msg)
                            return@execute
                        }
                        is VerifyClient.StatusResult.NetworkError -> {
                            finishRemoteVerify(false, res.message)
                            return@execute
                        }
                    }

                    if (!status.enrolled) {
                        app.verifyKeyStore.clearSyncedForPeer(peer.id)
                        finishRemoteVerify(false, MSG_REOPEN_ON_LAN)
                        return@execute
                    }

                    val alias = VerifyKeyStore.aliasForPeer(peer)
                    val signInput = VerifyProtocol.verifySigningInput(status.deviceId, status.nonce)
                    val sig = when (val signed = app.verifyKeyStore.sign(alias, signInput)) {
                        is VerifyKeyStore.SignResult.Signed -> signed.signatureDer
                        VerifyKeyStore.SignResult.KeyInvalidated -> {
                            app.verifyKeyStore.deleteKeyForPeer(peer)
                            finishRemoteVerify(false, MSG_REOPEN_ON_LAN)
                            return@execute
                        }
                        VerifyKeyStore.SignResult.AuthRequired -> {
                            finishRemoteVerify(false, "验证已超时或方式不支持，请用指纹或锁屏密码重试")
                            return@execute
                        }
                        is VerifyKeyStore.SignResult.Failed -> {
                            finishRemoteVerify(false, "本机签名失败，请重试")
                            return@execute
                        }
                    }

                    when (
                        val submit = VerifyClient.submitVerify(
                            tunnelPort = port,
                            appFingerprint = peer.appFingerprint,
                            keyManagers = keyManagers,
                            cookieHeader = cookie,
                            signatureDer = sig,
                            nonce = status.nonce
                        )
                    ) {
                        is VerifyClient.SubmitResult.Ok -> finishRemoteVerify(true)
                        is VerifyClient.SubmitResult.HttpError -> {
                            finishRemoteVerify(false, submit.message ?: "验证未通过，请重试")
                        }
                        is VerifyClient.SubmitResult.NetworkError -> {
                            finishRemoteVerify(false, submit.message)
                        }
                    }
                } catch (_: Exception) {
                    finishRemoteVerify(false, "验证失败，请重试")
                }
            }
        } catch (_: Exception) {
            finishRemoteVerify(false, "验证失败，请重试")
        }
    }

    private fun finishRemoteVerify(ok: Boolean, reason: String? = null) {
        val dispatch = {
            verifyTriggerController.finish()
            if (!isFinishing && !isDestroyed) {
                val wv = mainWebView
                if (wv != null && VerifyProtocol.isAllowedTunnelPageOrigin(wv.url, app.currentTunnelPort())) {
                    wv.evaluateJavascript(VerifyProtocol.buildVerifiedCallbackJs(ok, reason), null)
                }
            }
        }
        if (Looper.myLooper() == Looper.getMainLooper()) {
            dispatch()
        } else {
            runOnUiThread(dispatch)
        }
    }

    /**
     * Silently enrolls (or re-enrolls after key invalidation) the verification public key
     * when opening the home page over LAN. Never enrolls over Relay or when no screen lock is set.
     */
    private fun maybeSilentEnrollOnLan(forceCheck: Boolean) {
        if (app.appLockManager.needsUnlock()) return
        if (!app.appLockManager.isDeviceScreenLockSet()) return
        val peer = app.peerRepository.getActivePeer() ?: return
        val alias = VerifyKeyStore.aliasForPeer(peer)
        if (!forceCheck) {
            val now = SystemClock.elapsedRealtime()
            if (!hasLoadedMainContent || now - lastLanEnrollCheckAt < 10_000L) return
            val state = app.verifyKeyStore.checkKeyState(alias)
            if ((state == VerifyKeyStore.KeyState.READY || state == VerifyKeyStore.KeyState.LOCKED) &&
                app.verifyKeyStore.isSyncedForPeer(peer)
            ) {
                return
            }
            lastLanEnrollCheckAt = now
        }
        if (!enrollInFlight.compareAndSet(false, true)) return

        try {
            ioExecutor.execute {
                var handedOffToPrompt = false
                try {
                    if (!app.isCurrentlyOnLan()) return@execute
                    val port = app.currentTunnelPort()
                    val keyManagers = DeviceIdentityStore.buildKeyManagers(peer) ?: return@execute
                    val cookie = app.currentTunnelCookie(port)?.takeIf { it.isNotBlank() } ?: return@execute

                    val status = (VerifyClient.fetchStatus(
                        tunnelPort = port,
                        appFingerprint = peer.appFingerprint,
                        keyManagers = keyManagers,
                        cookieHeader = cookie
                    ) as? VerifyClient.StatusResult.Ok)?.status ?: return@execute

                    val keyState = app.verifyKeyStore.checkKeyState(alias)
                    val alreadySynced = status.enrolled &&
                        (keyState == VerifyKeyStore.KeyState.READY || keyState == VerifyKeyStore.KeyState.LOCKED) &&
                        app.verifyKeyStore.isSyncedForPeer(peer)
                    if (alreadySynced) return@execute

                    if (keyState == VerifyKeyStore.KeyState.INVALIDATED || keyState == VerifyKeyStore.KeyState.MISSING) {
                        app.verifyKeyStore.deleteKeyForPeer(peer)
                        try {
                            app.verifyKeyStore.generateKeyPair(alias)
                        } catch (_: Exception) {
                            return@execute
                        }
                    }

                    val signInput = VerifyProtocol.enrollSigningInput(status.deviceId, status.nonce)
                    when (val sig = app.verifyKeyStore.sign(alias, signInput)) {
                        is VerifyKeyStore.SignResult.Signed -> {
                            if (!app.isCurrentlyOnLan()) return@execute
                            val res = VerifyClient.submitEnroll(
                                tunnelPort = port,
                                appFingerprint = peer.appFingerprint,
                                keyManagers = keyManagers,
                                cookieHeader = cookie,
                                spkiDer = sig.spkiDer,
                                signatureDer = sig.signatureDer,
                                nonce = status.nonce
                            )
                            if (res is VerifyClient.SubmitResult.Ok) {
                                app.verifyKeyStore.markSyncedForPeer(peer, sig.spkiDer)
                            }
                        }
                        VerifyKeyStore.SignResult.AuthRequired -> {
                            // Never interrupt active usage with an unsolicited second biometric popup;
                            // silent enrollment will automatically succeed on next App Lock unlock.
                        }
                        VerifyKeyStore.SignResult.KeyInvalidated -> {
                            app.verifyKeyStore.deleteKeyForPeer(peer)
                        }
                        is VerifyKeyStore.SignResult.Failed -> {}
                    }
                } catch (_: Exception) {
                } finally {
                    if (!handedOffToPrompt) {
                        enrollInFlight.set(false)
                    }
                }
            }
        } catch (_: Exception) {
            enrollInFlight.set(false)
        }
    }

    /**
     * Reuses the freshly unlocked AndroidKeyStore window right after App Lock authentication succeeds
     * to silently enroll (on LAN) or pre-verify the remote session (on Relay) so active usage
     * never triggers a second biometric prompt.
     */
    private fun silentSyncAuthAfterUnlock() {
        if (!app.appLockManager.isDeviceScreenLockSet()) return
        val peer = app.peerRepository.getActivePeer() ?: return
        try {
            ioExecutor.execute {
                try {
                    val port = app.ensureTunnelStarted()
                    val keyManagers = DeviceIdentityStore.buildKeyManagers(peer) ?: return@execute
                    val cookie = app.currentTunnelCookie(port)?.takeIf { it.isNotBlank() } ?: return@execute
                    val status = (VerifyClient.fetchStatus(
                        tunnelPort = port,
                        appFingerprint = peer.appFingerprint,
                        keyManagers = keyManagers,
                        cookieHeader = cookie
                    ) as? VerifyClient.StatusResult.Ok)?.status ?: return@execute

                    val alias = VerifyKeyStore.aliasForPeer(peer)
                    val keyState = app.verifyKeyStore.checkKeyState(alias)
                    val needsEnroll = !status.enrolled ||
                        keyState == VerifyKeyStore.KeyState.MISSING ||
                        keyState == VerifyKeyStore.KeyState.INVALIDATED ||
                        !app.verifyKeyStore.isSyncedForPeer(peer)

                    if (needsEnroll && app.isCurrentlyOnLan()) {
                        if (keyState == VerifyKeyStore.KeyState.MISSING || keyState == VerifyKeyStore.KeyState.INVALIDATED) {
                            app.verifyKeyStore.deleteKeyForPeer(peer)
                            runCatching { app.verifyKeyStore.generateKeyPair(alias) }.onFailure { return@execute }
                        }
                        val enrollInput = VerifyProtocol.enrollSigningInput(status.deviceId, status.nonce)
                        val sig = app.verifyKeyStore.sign(alias, enrollInput)
                        if (sig is VerifyKeyStore.SignResult.Signed) {
                            val res = VerifyClient.submitEnroll(
                                tunnelPort = port,
                                appFingerprint = peer.appFingerprint,
                                keyManagers = keyManagers,
                                cookieHeader = cookie,
                                spkiDer = sig.spkiDer,
                                signatureDer = sig.signatureDer,
                                nonce = status.nonce
                            )
                            if (res is VerifyClient.SubmitResult.Ok) {
                                app.verifyKeyStore.markSyncedForPeer(peer, sig.spkiDer)
                            }
                        }
                        return@execute
                    }

                    if (status.enrolled && !status.ok && app.verifyKeyStore.isSyncedForPeer(peer)) {
                        val signInput = VerifyProtocol.verifySigningInput(status.deviceId, status.nonce)
                        val sig = app.verifyKeyStore.sign(alias, signInput)
                        if (sig is VerifyKeyStore.SignResult.Signed) {
                            VerifyClient.submitVerify(
                                tunnelPort = port,
                                appFingerprint = peer.appFingerprint,
                                keyManagers = keyManagers,
                                cookieHeader = cookie,
                                signatureDer = sig.signatureDer,
                                nonce = status.nonce
                            )
                        }
                    }
                } catch (_: Exception) {
                }
            }
        } catch (_: Exception) {
        }
    }

    private fun promptForLanEnroll(peer: PeerProfile) {
        val canShow = !isFinishing && !isDestroyed &&
            lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED) &&
            !app.appLockManager.needsUnlock() &&
            lockView.visibility != View.VISIBLE &&
            !biometricPromptShowing &&
            !verifyTriggerController.isInFlight() &&
            !enrollPromptDismissedThisSession &&
            hasLoadedMainContent &&
            webHost.visibility == View.VISIBLE &&
            previewContainer.visibility != View.VISIBLE
        if (!canShow) {
            enrollInFlight.set(false)
            return
        }
        enrollPromptShowing = true
        val prompt = BiometricPrompt(
            this,
            ContextCompat.getMainExecutor(this),
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    enrollPromptShowing = false
                    submitLanEnrollAfterAuth(peer)
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    enrollPromptShowing = false
                    enrollPromptDismissedThisSession = true
                    enrollInFlight.set(false)
                }
            }
        )
        try {
            prompt.authenticate(
                app.verifyKeyStore.buildVerifyPromptInfo(
                    title = "开启外网操作验证",
                    subtitle = "在家里验证一次，出门后即可验证操作电脑"
                )
            )
        } catch (_: Exception) {
            enrollPromptShowing = false
            enrollInFlight.set(false)
        }
    }

    private fun submitLanEnrollAfterAuth(peer: PeerProfile) {
        try {
            ioExecutor.execute {
                try {
                    if (!app.isCurrentlyOnLan()) return@execute
                    val port = app.currentTunnelPort()
                    val keyManagers = DeviceIdentityStore.buildKeyManagers(peer) ?: return@execute
                    val cookie = app.currentTunnelCookie(port)?.takeIf { it.isNotBlank() } ?: return@execute
                    val status = (VerifyClient.fetchStatus(
                        tunnelPort = port,
                        appFingerprint = peer.appFingerprint,
                        keyManagers = keyManagers,
                        cookieHeader = cookie
                    ) as? VerifyClient.StatusResult.Ok)?.status ?: return@execute

                    val alias = VerifyKeyStore.aliasForPeer(peer)
                    val signInput = VerifyProtocol.enrollSigningInput(status.deviceId, status.nonce)
                    val sig = app.verifyKeyStore.sign(alias, signInput)
                    if (sig is VerifyKeyStore.SignResult.Signed && app.isCurrentlyOnLan()) {
                        val res = VerifyClient.submitEnroll(
                            tunnelPort = port,
                            appFingerprint = peer.appFingerprint,
                            keyManagers = keyManagers,
                            cookieHeader = cookie,
                            spkiDer = sig.spkiDer,
                            signatureDer = sig.signatureDer,
                            nonce = status.nonce
                        )
                        if (res is VerifyClient.SubmitResult.Ok) {
                            app.verifyKeyStore.markSyncedForPeer(peer, sig.spkiDer)
                        }
                    } else if (sig is VerifyKeyStore.SignResult.KeyInvalidated) {
                        app.verifyKeyStore.deleteKeyForPeer(peer)
                    }
                } catch (_: Exception) {
                } finally {
                    enrollInFlight.set(false)
                }
            }
        } catch (_: Exception) {
            enrollInFlight.set(false)
        }
    }

    private fun openInSystemBrowser(uri: Uri) {
        val intent = Intent(Intent.ACTION_VIEW, uri).apply {
            addCategory(Intent.CATEGORY_BROWSABLE)
        }
        try {
            startActivity(intent)
        } catch (_: ActivityNotFoundException) {
            Toast.makeText(this, "没有找到可打开该链接的浏览器", Toast.LENGTH_SHORT).show()
        }
    }

    /** Every screen switch goes through this check, so no callback can uncover a locked app. */
    private fun keepLocked(): Boolean {
        if (!app.appLockManager.needsUnlock()) return false
        showLockedUi()
        return true
    }

    private fun showLockedUi() {
        hideCustomFullscreenView()
        lockView.visibility = View.VISIBLE
        welcomeView.visibility = View.GONE
        pairingView.visibility = View.GONE
        connectingView.visibility = View.GONE
        errorView.visibility = View.GONE
        webHost.visibility = View.GONE
        applySystemBarStyle()
        previewContainer.visibility = View.GONE
    }

    private fun showWelcomeUi() {
        if (keepLocked()) return
        lockView.visibility = View.GONE
        welcomeView.visibility = View.VISIBLE
        pairingView.visibility = View.GONE
        connectingView.visibility = View.GONE
        errorView.visibility = View.GONE
        webHost.visibility = View.GONE
        applySystemBarStyle()
        closePreviewOverlay()
    }

    private fun showPairingUiOnly() {
        if (keepLocked()) return
        lockView.visibility = View.GONE
        welcomeView.visibility = View.GONE
        pairingView.visibility = View.VISIBLE
        connectingView.visibility = View.GONE
        errorView.visibility = View.GONE
        webHost.visibility = View.GONE
        applySystemBarStyle()
        closePreviewOverlay()
    }

    private fun showConnectingUi(peer: PeerProfile) {
        if (keepLocked()) return
        lockView.visibility = View.GONE
        welcomeView.visibility = View.GONE
        pairingView.visibility = View.GONE
        connectingText.text = "正在连接 ${peer.name}…"
        connectingView.visibility = View.VISIBLE
        errorView.visibility = View.GONE
        webHost.visibility = View.GONE
        applySystemBarStyle()
    }

    private fun showPaused() {
        if (keepLocked()) return
        showErrorUi(TunnelError.MAC_OFFLINE)
        errorTitle.text = "连接已暂停"
        errorDetail.text = "已保留电脑配对，重新连接无需扫码。"
        errorRetryBtn.text = "重新连接"
        findViewById<View>(R.id.error_rescan_btn).visibility = View.GONE
    }

    private fun retryIfOffline() {
        if (app.connectionPaused) return
        if (isFinishing || isDestroyed || errorView.visibility != View.VISIBLE) return
        if (shownError == TunnelError.PAIRING_REVOKED || shownError == TunnelError.WRONG_COMPUTER) return
        connectAndLoad()
    }

    private fun showErrorUi(error: TunnelError) {
        if (keepLocked()) return
        errorRetryBtn.setText(R.string.error_retry_btn)
        findViewById<View>(R.id.error_rescan_btn).visibility = View.VISIBLE
        shownError = error
        closePreviewOverlay()
        hideCustomFullscreenView()
        val desc = ErrorUiMapper.describe(error)
        errorTitle.text = desc.title
        errorDetail.text = desc.detail
        errorRetryBtn.visibility = if (desc.showRetry) View.VISIBLE else View.GONE
        lockView.visibility = View.GONE
        welcomeView.visibility = View.GONE
        pairingView.visibility = View.GONE
        connectingView.visibility = View.GONE
        errorView.visibility = View.VISIBLE
        webHost.visibility = View.GONE
        applySystemBarStyle()
    }

    private fun showWebViewUi() {
        if (keepLocked()) return
        lockView.visibility = View.GONE
        welcomeView.visibility = View.GONE
        pairingView.visibility = View.GONE
        connectingView.visibility = View.GONE
        errorView.visibility = View.GONE
        webHost.visibility = View.VISIBLE
        applySystemBarStyle()
        if (previewWebView != null) previewContainer.visibility = View.VISIBLE
    }

    /** 状态栏和手势条的底色：网页在前台时跟着网页走，其他画面用 App 自己的底色。 */
    private fun applySystemBarStyle() {
        val color = pageBarColor?.takeIf { webHost.visibility == View.VISIBLE }
            ?: ContextCompat.getColor(this, R.color.bg_page)
        rootContainer.setBackgroundColor(color)
        val light = ColorUtils.calculateLuminance(color) > 0.5
        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.isAppearanceLightStatusBars = light
        controller.isAppearanceLightNavigationBars = light
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    companion object {
        const val ACTION_CONNECTION_INFO = "com.ccdesk.app.ACTION_CONNECTION_INFO"
        const val ACTION_DOWNLOADS = "com.ccdesk.app.ACTION_DOWNLOADS"
        private const val BLOB_BRIDGE_NAME = "__ccdeskBlobDownload"
        private const val BAR_BRIDGE_NAME = "__ccdeskBar"
        private val BAR_COLOR = Regex("#[0-9a-fA-F]{6}")

        /** 网页切换白天、夜间时会改 theme-color，跟着报给 App。 */
        private const val BAR_COLOR_JS =
            "(()=>{const m=document.querySelector('meta[name=\"theme-color\"]'),b=window.__ccdeskBar;" +
                "if(!m||!b||b.on)return;b.on=1;const f=()=>b.postMessage(m.content);" +
                "new MutationObserver(f).observe(m,{attributes:true});f()})()"
        private const val MSG_REOPEN_ON_LAN = "请在家里的 Wi‑Fi 重新打开一次 App"
        private const val MSG_SET_SCREEN_LOCK = "请先在手机系统设置里设置锁屏密码或指纹"
    }
}
