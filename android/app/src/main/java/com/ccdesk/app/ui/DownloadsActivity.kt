package com.ccdesk.app.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import android.content.pm.PackageManager
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.FileProvider
import java.io.File
import android.os.Build
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.widget.Button
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.ccdesk.app.CCDeskApp
import com.ccdesk.app.R
import com.ccdesk.app.storage.DeviceIdentityStore
import com.ccdesk.app.web.DownloadManagerStore
import com.ccdesk.app.web.DownloadStatus
import com.ccdesk.app.web.DownloadTask
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale

class DownloadsActivity : AppCompatActivity() {

    private lateinit var app: CCDeskApp
    private lateinit var contentContainer: View
    private lateinit var lockContainer: View
    private lateinit var clearBtn: Button
    private lateinit var summaryText: TextView
    private lateinit var emptyView: View
    private lateinit var listScroll: View
    private lateinit var listContainer: LinearLayout

    private var biometricPromptShowing = false
    private val listener: (List<DownloadTask>) -> Unit = { tasks ->
        if (!isFinishing && !isDestroyed && contentContainer.visibility == View.VISIBLE) {
            renderTasks(tasks)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            setRecentsScreenshotEnabled(false)
        }
        WindowCompat.setDecorFitsSystemWindows(window, false)
        setContentView(R.layout.activity_downloads)
        applySystemBarStyle()

        app = application as CCDeskApp
        pendingUpdateId = savedInstanceState?.getString("pending_update")
        settingsReturned = savedInstanceState?.getBoolean("settings_returned") == true

        val root: View = findViewById(R.id.downloads_root)
        root.filterTouchesWhenObscured = true
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            insets
        }

        contentContainer = findViewById(R.id.downloads_content_container)
        lockContainer = findViewById(R.id.downloads_lock_container)
        lockContainer.filterTouchesWhenObscured = true

        clearBtn = findViewById(R.id.downloads_clear_btn)
        summaryText = findViewById(R.id.downloads_summary)
        emptyView = findViewById(R.id.downloads_empty)
        listScroll = findViewById(R.id.downloads_scroll)
        listContainer = findViewById(R.id.downloads_list)

        findViewById<ImageButton>(R.id.downloads_back_btn).setOnClickListener { finish() }
        findViewById<Button>(R.id.downloads_unlock_btn).setOnClickListener { triggerUnlockPrompt() }
        clearBtn.setOnClickListener { confirmClearHistory() }

        if (app.appLockManager.needsUnlock()) {
            showLockedState()
            triggerUnlockPrompt()
        } else {
            showUnlockedContent()
        }
    }

    override fun onStart() {
        super.onStart()
        app.downloadManager.addListener(listener)
    }

    override fun onStop() {
        app.downloadManager.removeListener(listener)
        super.onStop()
    }

    override fun onResume() {
        super.onResume()
        if (app.appLockManager.needsUnlock()) {
            showLockedState()
            triggerUnlockPrompt()
        } else if (lockContainer.visibility == View.VISIBLE) {
            showUnlockedContent()
        } else {
            renderTasks(app.downloadManager.tasksSnapshot())
        }
        resumeUpdate()
    }

    private fun showLockedState() {
        lockContainer.visibility = View.VISIBLE
        contentContainer.visibility = View.GONE
    }

    private fun showUnlockedContent() {
        lockContainer.visibility = View.GONE
        contentContainer.visibility = View.VISIBLE
        renderTasks(app.downloadManager.tasksSnapshot())
        resumeUpdate()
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

    private fun renderTasks(tasks: List<DownloadTask>) {
        val active = tasks.count { it.status == DownloadStatus.RUNNING }
        val finished = tasks.size - active
        clearBtn.visibility = if (finished > 0) View.VISIBLE else View.GONE

        if (tasks.isEmpty()) {
            summaryText.visibility = View.GONE
            emptyView.visibility = View.VISIBLE
            listScroll.visibility = View.GONE
            listContainer.removeAllViews()
            return
        }

        summaryText.visibility = View.VISIBLE
        summaryText.text = buildString {
            if (active > 0) append("正在下载 $active 个 · ")
            append("共 ${tasks.size} 条记录 · 保存在系统「下载」目录")
        }
        emptyView.visibility = View.GONE
        listScroll.visibility = View.VISIBLE

        val inflater = LayoutInflater.from(this)
        listContainer.removeAllViews()
        for (task in tasks) {
            val row = inflater.inflate(R.layout.item_download, listContainer, false)
            bindTaskRow(row, task)
            listContainer.addView(row)
        }
    }

    private fun bindTaskRow(row: View, task: DownloadTask) {
        val nameView = row.findViewById<TextView>(R.id.dl_item_name)
        val badgeView = row.findViewById<TextView>(R.id.dl_item_badge)
        val metaView = row.findViewById<TextView>(R.id.dl_item_meta)
        val progressBar = row.findViewById<ProgressBar>(R.id.dl_item_progress)
        val btnPrimary = row.findViewById<Button>(R.id.dl_btn_primary)
        val btnSecondary = row.findViewById<Button>(R.id.dl_btn_secondary)
        val btnRemove = row.findViewById<Button>(R.id.dl_btn_remove)

        nameView.text = task.fileName
        val pct = task.progressPercent()
        val timeText = formatTime(task.updatedAt)

        when (task.status) {
            DownloadStatus.RUNNING -> {
                badgeView.text = if (pct >= 0) "$pct%" else "下载中"
                badgeView.setTextColor(ContextCompat.getColor(this, R.color.accent))
                progressBar.visibility = View.VISIBLE
                progressBar.isIndeterminate = pct < 0
                if (pct >= 0) progressBar.progress = pct
                metaView.text = if (task.totalBytes > 0L) {
                    "${DownloadManagerStore.formatBytes(task.bytesDownloaded)} / ${DownloadManagerStore.formatBytes(task.totalBytes)}"
                } else if (task.bytesDownloaded > 0L) {
                    "已下载 ${DownloadManagerStore.formatBytes(task.bytesDownloaded)}"
                } else {
                    "正在连接…"
                }
                btnPrimary.visibility = View.GONE
                btnSecondary.visibility = View.GONE
                btnRemove.visibility = View.VISIBLE
                btnRemove.text = "取消"
                btnRemove.setOnClickListener { app.downloadManager.cancel(task.id) }
            }
            DownloadStatus.COMPLETED -> {
                badgeView.text = "已完成"
                badgeView.setTextColor(ContextCompat.getColor(this, R.color.ink_secondary))
                progressBar.visibility = View.GONE
                val sizeStr = if (task.totalBytes >= 0L) DownloadManagerStore.formatBytes(task.totalBytes) else "—"
                metaView.text = "$sizeStr · $timeText"

                btnPrimary.visibility = View.VISIBLE
                btnPrimary.text = if (task.isApk()) "安装更新" else "打开"
                btnPrimary.setOnClickListener { openDownloadedFile(task) }

                btnSecondary.visibility = View.VISIBLE
                btnSecondary.text = "分享"
                btnSecondary.setOnClickListener { shareDownloadedFile(task) }

                btnRemove.visibility = View.VISIBLE
                btnRemove.text = "删除"
                btnRemove.setOnClickListener { confirmRemove(task) }
            }
            DownloadStatus.FAILED, DownloadStatus.CANCELED -> {
                val isFailed = task.status == DownloadStatus.FAILED
                badgeView.text = if (isFailed) "失败" else "已取消"
                badgeView.setTextColor(
                    ContextCompat.getColor(this, if (isFailed) R.color.danger else R.color.ink_secondary)
                )
                progressBar.visibility = View.GONE
                metaView.text = "${task.errorMessage ?: if (isFailed) "下载失败" else "已取消"} · $timeText"

                if (task.canRetry) {
                    btnPrimary.visibility = View.VISIBLE
                    btnPrimary.text = "重试"
                    btnPrimary.setOnClickListener { retryTask(task) }
                } else {
                    btnPrimary.visibility = View.GONE
                }
                btnSecondary.visibility = View.GONE
                btnRemove.visibility = View.VISIBLE
                btnRemove.text = "移除"
                btnRemove.setOnClickListener { app.downloadManager.removeRecord(task.id, deleteFile = false) }
            }
        }
    }

    private var pendingUpdateId: String? = null
    private var verifying = false
    private var settingsReturned = false
    private val installSettings = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) {
        settingsReturned = true
        resumeUpdate()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString("pending_update", pendingUpdateId)
        outState.putBoolean("settings_returned", settingsReturned)
        super.onSaveInstanceState(outState)
    }

    private fun DownloadTask.isApk() = fileName.endsWith(".apk", ignoreCase = true) ||
        mimeType == "application/vnd.android.package-archive"

    private fun notice(message: String) = Toast.makeText(this, message, Toast.LENGTH_LONG).show()

    private fun resumeUpdate() {
        if (!settingsReturned) return
        val id = pendingUpdateId ?: return
        if (!hasWindowFocus() || app.appLockManager.needsUnlock()) return
        settingsReturned = false
        pendingUpdateId = null
        if (!packageManager.canRequestPackageInstalls()) {
            notice("未授权安装，稍后可在下载管理中重试")
            return
        }
        app.downloadManager.tasksSnapshot().find { it.id == id && it.isApk() }?.let { installUpdate(it) }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) resumeUpdate()
    }

    private fun installUpdate(task: DownloadTask) {
        if (verifying || app.appLockManager.needsUnlock() || task.status != DownloadStatus.COMPLETED) return
        verifying = true
        Thread {
            val result = runCatching { verifiedUpdate(task) }
            runOnUiThread {
                verifying = false
                if (isDestroyed || isFinishing || !hasWindowFocus() || app.appLockManager.needsUnlock()) return@runOnUiThread
                val file = result.getOrNull()
                if (file == null) {
                    notice("仅支持安装同签名的 CCDesk 新版本，请检查版本或重新下载")
                } else if (!packageManager.canRequestPackageInstalls()) {
                    AlertDialog.Builder(this)
                        .setTitle("允许 CCDesk 安装更新")
                        .setMessage("请在系统设置中开启「允许来自此来源的应用」，然后返回此处确认安装。")
                        .setNegativeButton("取消", null)
                        .setPositiveButton("去授权") { _, _ ->
                            try {
                                settingsReturned = false
                                pendingUpdateId = task.id
                                installSettings.launch(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                                    Uri.fromParts("package", packageName, null)))
                            } catch (_: Exception) {
                                pendingUpdateId = null
                                notice("请在设置中搜索「安装未知应用」，允许 CCDesk 后再点安装更新")
                            }
                        }.show()
                } else {
                    try {
                        val uri = FileProvider.getUriForFile(this, "$packageName.fileprovider", file)
                        startActivity(Intent(Intent.ACTION_VIEW).apply {
                            setDataAndType(uri, "application/vnd.android.package-archive")
                            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                        })
                    } catch (_: Exception) {
                        notice("系统未能打开安装器，请检查 CCDesk 的安装权限")
                    }
                }
            }
        }.start()
    }

    // Only give the installer the private copy whose package, signer and version we inspected.
    @Suppress("DEPRECATION")
    private fun verifiedUpdate(task: DownloadTask): File {
        val uri = Uri.parse(requireNotNull(task.contentUri))
        require(uri.scheme == "content")
        val dir = File(cacheDir, "verified_updates").apply { mkdirs() }
        val file = File.createTempFile("update-", ".apk", dir)
        try {
            requireNotNull(contentResolver.openInputStream(uri)).use { input ->
                file.outputStream().use { output ->
                    val buf = ByteArray(65536)
                    var size = 0L
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        size += n
                        require(size <= 128L * 1024 * 1024)
                        output.write(buf, 0, n)
                    }
                }
            }
            val flags = PackageManager.GET_SIGNING_CERTIFICATES
            val apk = requireNotNull(packageManager.getPackageArchiveInfo(file.path, flags))
            val current = packageManager.getPackageInfo(packageName, flags)
            require(apk.packageName == packageName && apk.longVersionCode > current.longVersionCode)
            val signers = requireNotNull(apk.signingInfo).apkContentsSigners.toSet()
            require(signers.isNotEmpty() && signers == requireNotNull(current.signingInfo).apkContentsSigners.toSet())
            dir.listFiles()?.filter { it != file && it.lastModified() < System.currentTimeMillis() - 86400000L }
                ?.forEach { it.delete() }
            return file
        } catch (e: Exception) {
            file.delete()
            throw e
        }
    }

    private fun openDownloadedFile(task: DownloadTask) {
        if (task.isApk()) {
            installUpdate(task)
            return
        }
        val rawUri = task.contentUri
        if (rawUri.isNullOrBlank()) {
            Toast.makeText(this, "文件链接不可用，请在系统「文件」应用的「下载」中查看", Toast.LENGTH_LONG).show()
            return
        }
        val uri = Uri.parse(rawUri)
        val mime = task.mimeType.ifBlank { "*/*" }
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, mime)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        try {
            startActivity(intent)
        } catch (_: ActivityNotFoundException) {
            try {
                val fallback = Intent(Intent.ACTION_VIEW).apply {
                    setDataAndType(uri, "*/*")
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                startActivity(Intent.createChooser(fallback, "选择应用打开"))
            } catch (_: Exception) {
                Toast.makeText(this, "没有找到可打开此文件的应用", Toast.LENGTH_SHORT).show()
            }
        } catch (_: Exception) {
            Toast.makeText(this, "文件可能已被移动或删除", Toast.LENGTH_SHORT).show()
        }
    }

    private fun shareDownloadedFile(task: DownloadTask) {
        val rawUri = task.contentUri
        if (rawUri.isNullOrBlank()) {
            Toast.makeText(this, "无法分享此文件", Toast.LENGTH_SHORT).show()
            return
        }
        val uri = Uri.parse(rawUri)
        val intent = Intent(Intent.ACTION_SEND).apply {
            type = task.mimeType.ifBlank { "*/*" }
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        try {
            startActivity(Intent.createChooser(intent, "分享 ${task.fileName}"))
        } catch (_: Exception) {
            Toast.makeText(this, "无法分享此文件", Toast.LENGTH_SHORT).show()
        }
    }

    private fun retryTask(task: DownloadTask) {
        val peer = app.peerRepository.getActivePeer()
        val keyManagers = peer?.let { DeviceIdentityStore.buildKeyManagers(it) }
        if (peer == null || keyManagers == null) {
            Toast.makeText(this, "当前未连接电脑，请返回重试", Toast.LENGTH_SHORT).show()
            return
        }
        val ok = app.downloadManager.retry(
            taskId = task.id,
            allowedPort = app.currentTunnelPort(),
            expectedAppFingerprint = peer.appFingerprint,
            keyManagers = keyManagers
        )
        if (!ok) {
            Toast.makeText(this, "无法重试，请回到页面重新点下载", Toast.LENGTH_SHORT).show()
        }
    }

    private fun confirmRemove(task: DownloadTask) {
        if (task.contentUri.isNullOrBlank()) {
            app.downloadManager.removeRecord(task.id, deleteFile = false)
            return
        }
        AlertDialog.Builder(this)
            .setTitle("删除下载记录")
            .setMessage("「${task.fileName}」已保存在系统「下载」目录。要同时删除本地文件吗？")
            .setNegativeButton("取消", null)
            .setNeutralButton("仅移除记录") { _, _ ->
                app.downloadManager.removeRecord(task.id, deleteFile = false)
            }
            .setPositiveButton("同时删除文件") { _, _ ->
                app.downloadManager.removeRecord(task.id, deleteFile = true)
            }
            .show()
    }

    private fun confirmClearHistory() {
        AlertDialog.Builder(this)
            .setTitle("清空下载记录？")
            .setMessage("仅清除列表记录，不会删除已经保存到手机「下载」目录的文件。")
            .setNegativeButton("取消", null)
            .setPositiveButton("清空") { _, _ ->
                app.downloadManager.clearFinished()
            }
            .show()
    }

    private fun formatTime(ts: Long): String {
        val now = Calendar.getInstance()
        val target = Calendar.getInstance().apply { timeInMillis = ts }
        val sameDay = now.get(Calendar.YEAR) == target.get(Calendar.YEAR) &&
            now.get(Calendar.DAY_OF_YEAR) == target.get(Calendar.DAY_OF_YEAR)
        val pattern = if (sameDay) "HH:mm" else "MM-dd HH:mm"
        return SimpleDateFormat(pattern, Locale.CHINA).format(Date(ts))
    }

    private fun applySystemBarStyle() {
        val nightMode = (resources.configuration.uiMode and android.content.res.Configuration.UI_MODE_NIGHT_MASK) ==
            android.content.res.Configuration.UI_MODE_NIGHT_YES
        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.isAppearanceLightStatusBars = !nightMode
        controller.isAppearanceLightNavigationBars = !nightMode
    }
}
