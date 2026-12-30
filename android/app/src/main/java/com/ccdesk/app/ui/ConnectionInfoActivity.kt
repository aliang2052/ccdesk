package com.ccdesk.app.ui

import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.Button
import android.widget.ImageButton
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.widget.SwitchCompat
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.ccdesk.app.BuildConfig
import com.ccdesk.app.CCDeskApp
import com.ccdesk.app.R
import com.ccdesk.app.storage.DeviceIdentityStore
import com.ccdesk.app.tunnel.RouteKind
import com.ccdesk.app.tunnel.TunnelException
import com.ccdesk.app.tunnel.VerifyClient
import com.ccdesk.app.web.DownloadStatus
import java.util.concurrent.Executors

class ConnectionInfoActivity : AppCompatActivity() {

    private lateinit var app: CCDeskApp
    private lateinit var contentContainer: View
    private lateinit var lockContainer: View
    private lateinit var peerNameValue: TextView
    private lateinit var modeValue: TextView
    private lateinit var latencyValue: TextView
    private lateinit var versionValue: TextView
    private lateinit var serverVersionValue: TextView
    private lateinit var updateStatusText: TextView
    private lateinit var checkUpdateBtn: Button
    private lateinit var downloadsCount: TextView
    private lateinit var appLockCard: View
    private lateinit var appLockSwitch: SwitchCompat
    private lateinit var refreshBtn: Button
    private lateinit var disconnectBtn: Button

    private val probeExecutor = Executors.newSingleThreadExecutor()
    private var suppressSwitchListener = false
    private var biometricPromptShowing = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            setRecentsScreenshotEnabled(false)
        }
        WindowCompat.setDecorFitsSystemWindows(window, false)
        setContentView(R.layout.activity_connection_info)
        applySystemBarStyle()

        app = application as CCDeskApp

        val root: View = findViewById(R.id.info_root)
        root.filterTouchesWhenObscured = true
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        contentContainer = findViewById(R.id.info_content_container)
        lockContainer = findViewById(R.id.info_lock_container)
        lockContainer.filterTouchesWhenObscured = true

        peerNameValue = findViewById(R.id.info_peer_name)
        modeValue = findViewById(R.id.info_mode)
        latencyValue = findViewById(R.id.info_latency)
        versionValue = findViewById(R.id.info_version)
        serverVersionValue = findViewById(R.id.info_server_version)
        updateStatusText = findViewById(R.id.info_update_status)
        checkUpdateBtn = findViewById(R.id.info_check_update_btn)
        downloadsCount = findViewById(R.id.info_downloads_count)
        appLockCard = findViewById(R.id.info_applock_card)
        findViewById<View>(R.id.info_downloads_card).setOnClickListener {
            startActivity(Intent(this, DownloadsActivity::class.java))
        }
        appLockSwitch = findViewById(R.id.info_applock_switch)
        refreshBtn = findViewById(R.id.info_refresh_btn)
        disconnectBtn = findViewById(R.id.info_disconnect_btn)

        findViewById<ImageButton>(R.id.info_back_btn).setOnClickListener { finish() }
        findViewById<Button>(R.id.info_unlock_btn).setOnClickListener { triggerUnlockPrompt() }
        versionValue.text = "v${BuildConfig.VERSION_NAME} (Build ${BuildConfig.VERSION_CODE})"
        serverVersionValue.text = "—"

        checkUpdateBtn.setOnClickListener { checkForUpdates(userInitiated = true) }
        refreshBtn.setOnClickListener { runProbe() }
        disconnectBtn.setOnClickListener { confirmDisconnect() }

        appLockSwitch.setOnCheckedChangeListener { _, isChecked ->
            if (suppressSwitchListener) return@setOnCheckedChangeListener
            if (isChecked) {
                app.appLockManager.setUserLockEnabled(true)
                Toast.makeText(this, "已开启应用锁", Toast.LENGTH_SHORT).show()
            } else {
                // Turning OFF App Lock requires passing biometric/device credential verification first
                setSwitchSilently(true)
                confirmDisableAppLock()
            }
        }

        if (app.appLockManager.needsUnlock()) {
            showLockedState()
            triggerUnlockPrompt()
        } else {
            showUnlockedContent()
        }
    }

    override fun onResume() {
        super.onResume()
        if (app.appLockManager.needsUnlock()) {
            showLockedState()
            triggerUnlockPrompt()
        } else if (lockContainer.visibility == View.VISIBLE) {
            showUnlockedContent()
        } else {
            syncAppLockCard()
            syncDownloadsCount()
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        probeExecutor.shutdownNow()
    }

    private fun showLockedState() {
        lockContainer.visibility = View.VISIBLE
        contentContainer.visibility = View.GONE
    }

    private fun showUnlockedContent() {
        lockContainer.visibility = View.GONE
        contentContainer.visibility = View.VISIBLE
        syncAppLockCard()
        syncDownloadsCount()
        renderStaticInfo()
        runProbe()
        checkForUpdates(userInitiated = false)
    }

    private fun triggerUnlockPrompt() {
        if (biometricPromptShowing || isFinishing || isDestroyed) return
        if (!app.appLockManager.needsUnlock()) {
            showUnlockedContent()
            return
        }
        biometricPromptShowing = true
        val prompt = BiometricPrompt(
            this,
            ContextCompat.getMainExecutor(this),
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    biometricPromptShowing = false
                    app.appLockManager.markUnlocked()
                    showUnlockedContent()
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    biometricPromptShowing = false
                    if (!isFinishing && !isDestroyed && app.appLockManager.needsUnlock()) {
                        showLockedState()
                    }
                }
            }
        )
        try {
            prompt.authenticate(app.appLockManager.buildPromptInfo())
        } catch (_: Exception) {
            biometricPromptShowing = false
        }
    }

    private fun syncDownloadsCount() {
        val active = app.downloadManager.activeCount()
        val total = app.downloadManager.totalCount()
        downloadsCount.text = when {
            active > 0 -> "下载中 $active"
            total > 0 -> "$total 项"
            else -> "查看"
        }
    }

    private fun syncAppLockCard() {
        if (!app.appLockManager.isDeviceScreenLockSet()) {
            appLockCard.visibility = View.GONE
            return
        }
        appLockCard.visibility = View.VISIBLE
        setSwitchSilently(app.appLockManager.isUserLockEnabled())
    }

    private fun setSwitchSilently(checked: Boolean) {
        suppressSwitchListener = true
        appLockSwitch.isChecked = checked
        suppressSwitchListener = false
    }

    private fun confirmDisableAppLock() {
        val prompt = BiometricPrompt(
            this,
            ContextCompat.getMainExecutor(this),
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    app.appLockManager.setUserLockEnabled(false)
                    setSwitchSilently(false)
                    Toast.makeText(this@ConnectionInfoActivity, "已关闭应用锁", Toast.LENGTH_SHORT).show()
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    setSwitchSilently(true)
                }
            }
        )
        try {
            prompt.authenticate(
                app.appLockManager.buildPromptInfo(
                    title = "关闭应用锁",
                    subtitle = "验证身份后才能关闭应用锁"
                )
            )
        } catch (_: Exception) {
            setSwitchSilently(true)
        }
    }

    private fun renderStaticInfo() {
        val peer = app.peerRepository.getActivePeer()
        if (peer == null) {
            peerNameValue.text = "尚未连接电脑"
            modeValue.text = "未配对"
            latencyValue.text = "—"
            refreshBtn.isEnabled = false
            disconnectBtn.visibility = View.GONE
            return
        }
        peerNameValue.text = peer.name
        refreshBtn.isEnabled = true
        disconnectBtn.visibility = View.VISIBLE

        val cached = app.routeSelector.currentCachedRoute()
        if (cached != null) {
            modeValue.text = if (cached.kind == RouteKind.LAN) "Wi‑Fi 局域网" else "加密转发"
            latencyValue.text = if (cached.latencyMs >= 0) "${cached.latencyMs} ms" else "测速中…"
        } else {
            modeValue.text = "检测中…"
            latencyValue.text = "测速中…"
        }
    }

    private fun runProbe() {
        val peer = app.peerRepository.getActivePeer() ?: return
        peerNameValue.text = peer.name
        refreshBtn.isEnabled = false
        modeValue.text = "检测中…"
        latencyValue.text = "测速中…"

        probeExecutor.execute {
            try {
                val route = app.probeStatus(forceRefresh = true)
                runOnUiThread {
                    if (isFinishing || isDestroyed) return@runOnUiThread
                    modeValue.text = if (route.kind == RouteKind.LAN) "Wi‑Fi 局域网" else "加密转发"
                    latencyValue.text = if (route.latencyMs >= 0) "${route.latencyMs} ms" else "已连接"
                    refreshBtn.isEnabled = true
                }
            } catch (e: TunnelException) {
                val desc = ErrorUiMapper.describe(e.error)
                runOnUiThread {
                    if (isFinishing || isDestroyed) return@runOnUiThread
                    modeValue.text = "未连接（${desc.title}）"
                    latencyValue.text = "—"
                    refreshBtn.isEnabled = true
                }
            }
        }
    }

    private fun checkForUpdates(userInitiated: Boolean) {
        val peer = app.peerRepository.getActivePeer()
        if (peer == null) {
            serverVersionValue.text = "未连接"
            updateStatusText.text = if (userInitiated) "请先连接电脑后再检查更新" else ""
            updateStatusText.visibility = if (updateStatusText.text.isNotEmpty()) View.VISIBLE else View.GONE
            if (userInitiated) {
                Toast.makeText(this, "请先连接电脑后再检查更新", Toast.LENGTH_SHORT).show()
            }
            return
        }
        if (userInitiated) {
            checkUpdateBtn.isEnabled = false
            checkUpdateBtn.text = getString(R.string.info_checking_update)
            updateStatusText.text = getString(R.string.info_checking_update)
            updateStatusText.visibility = View.VISIBLE
        }
        probeExecutor.execute {
            val port = app.ensureTunnelStarted()
            val keyManagers = DeviceIdentityStore.buildKeyManagers(peer)
            val cookie = app.currentTunnelCookie(port).orEmpty()
            val result = if (keyManagers == null || cookie.isBlank()) {
                VerifyClient.UpdateResult.Error("尚未登录或连接已失效，请重新连接")
            } else {
                VerifyClient.fetchAppUpdate(
                    tunnelPort = port,
                    appFingerprint = peer.appFingerprint,
                    keyManagers = keyManagers,
                    cookieHeader = cookie
                )
            }
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                checkUpdateBtn.isEnabled = true
                checkUpdateBtn.text = getString(R.string.info_check_update_btn)
                when (result) {
                    is VerifyClient.UpdateResult.Ok -> {
                        val info = result.info
                        serverVersionValue.text = if (info.serverVersion.isNotBlank()) "v${info.serverVersion}" else "—"
                        val hasNew = info.latestVersionCode > BuildConfig.VERSION_CODE && info.latestVersionName.isNotBlank()
                        if (hasNew) {
                            updateStatusText.text = "发现新版本 v${info.latestVersionName}（当前 v${BuildConfig.VERSION_NAME}）"
                            updateStatusText.visibility = View.VISIBLE
                            if (userInitiated) {
                                showUpdateAvailableDialog(info)
                            }
                        } else {
                            updateStatusText.text = "已是最新版本（v${BuildConfig.VERSION_NAME}）"
                            updateStatusText.visibility = View.VISIBLE
                            if (userInitiated) {
                                Toast.makeText(this, "当前已是最新版本 v${BuildConfig.VERSION_NAME}", Toast.LENGTH_SHORT).show()
                            }
                        }
                    }
                    is VerifyClient.UpdateResult.Error -> {
                        if (userInitiated) {
                            updateStatusText.text = result.message
                            updateStatusText.visibility = View.VISIBLE
                            Toast.makeText(this, result.message, Toast.LENGTH_SHORT).show()
                        }
                    }
                }
            }
        }
    }

    private fun showUpdateAvailableDialog(info: VerifyClient.AppUpdateInfo) {
        val sizeText = if (info.apkSize > 0L) {
            String.format(java.util.Locale.US, "（%.1f MB）", info.apkSize / (1024.0 * 1024.0))
        } else {
            ""
        }
        val builder = AlertDialog.Builder(this)
            .setTitle("发现新版本 v${info.latestVersionName}")
            .setMessage(
                if (info.apkReady) {
                    "电脑上已有新版安装包$sizeText，下载完成后可在「下载管理」中点击安装。"
                } else {
                    "电脑上检测到新版本号 v${info.latestVersionName}，但暂未找到已打包的安装包。"
                }
            )
            .setNegativeButton("稍后", null)
        if (info.apkReady && info.downloadPath.startsWith("/")) {
            builder.setPositiveButton("下载更新") { _, _ ->
                startApkUpdateDownload(info)
            }
        }
        builder.show()
    }

    private fun startApkUpdateDownload(info: VerifyClient.AppUpdateInfo) {
        val peer = app.peerRepository.getActivePeer() ?: return
        val keyManagers = DeviceIdentityStore.buildKeyManagers(peer)
        if (keyManagers == null) {
            Toast.makeText(this, "设备安全证书缺失，请重新扫码配对", Toast.LENGTH_LONG).show()
            return
        }
        val port = app.currentTunnelPort()
        val url = "https://127.0.0.1:$port${info.downloadPath}"
        val fileName = "CCDesk-v${info.latestVersionName}.apk"
        Toast.makeText(this, "开始下载 $fileName，可在通知栏查看进度", Toast.LENGTH_SHORT).show()
        app.downloadManager.startTunnelDownload(
            url = url,
            allowedPort = port,
            expectedAppFingerprint = peer.appFingerprint,
            keyManagers = keyManagers,
            userAgent = "Mozilla/5.0" + app.buildUserAgentSuffix(),
            contentDisposition = "attachment; filename=\"$fileName\"",
            mimeType = "application/vnd.android.package-archive",
            onFinished = { task ->
                runOnUiThread {
                    if (!isFinishing && !isDestroyed) {
                        val msg = when (task.status) {
                            DownloadStatus.COMPLETED -> "已下载 ${task.fileName}，点击安装"
                            DownloadStatus.CANCELED -> "已取消下载"
                            else -> task.errorMessage ?: "下载失败"
                        }
                        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
                        syncDownloadsCount()
                    }
                }
            }
        )
        startActivity(Intent(this, DownloadsActivity::class.java))
    }

    private fun confirmDisconnect() {
        val peerName = app.peerRepository.getActivePeer()?.name ?: "这台电脑"
        AlertDialog.Builder(this)
            .setTitle("断开这台电脑？")
            .setMessage("将清除本地保存的「$peerName」安全证书、连接信息和登录状态，之后需要重新扫码连接。\n\n如果手机要转手或借人，请同时在电脑的「设置 → 手机访问」里移除这台手机。")
            .setNegativeButton("取消", null)
            .setPositiveButton("断开") { _, _ ->
                app.disconnectCurrentPeer()
                val intent = Intent(this, MainActivity::class.java).apply {
                    flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK
                }
                startActivity(intent)
                finish()
            }
            .show()
    }

    private fun applySystemBarStyle() {
        val nightMode = (resources.configuration.uiMode and android.content.res.Configuration.UI_MODE_NIGHT_MASK) ==
            android.content.res.Configuration.UI_MODE_NIGHT_YES
        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.isAppearanceLightStatusBars = !nightMode
        controller.isAppearanceLightNavigationBars = !nightMode
    }
}
